"""Verify root memory enumeration and kernel task construction on stock ARM code."""

import argparse
import hashlib
import json
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R10, UC_ARM_REG_SP,
                               UC_CPU_ARM_926)

from pjfs_board_memory import initialize_cache_geometry
from stock_tail import IMAGE_HASH
from verify_processor_query import load_kernel, make_service_machine


def check_root_boot(kernel: bytes, image: bytes | None = None, trace: Path | None = None) -> None:
    """Check the objects and task frames produced by the board startup slice."""
    cpu = make_service_machine(kernel, UC_CPU_ARM_926)
    milestones: list[dict[str, int | str]] = []

    def observe_phase(machine: Uc, pc: int, size: int, phase: str) -> None:
        """Capture registers at executed boot and loader call sites."""
        milestones.append(dict(phase=phase, pc=pc, sp=machine.reg_read(UC_ARM_REG_SP),
                               r0=machine.reg_read(UC_ARM_REG_R0), r1=machine.reg_read(UC_ARM_REG_R1)))

    if trace is not None:
        for pc, phase in ((0x20013888, "board enumeration"), (0x2009e028, "root construction"),
                          (0x2009e2bc, "root table growth result"), (0x2009e480, "root task construction"),
                          (0x2009d6e0, "Initial entry"), (0x2009d380, "board-region donation"),
                          (0x2009584c, "page source"), (0x2008b79c, "partition construction"),
                          (0x2009a3d4, "namespace construction"), (0x2008b3e4, "partition region")):
            cpu.hook_add(UC_HOOK_CODE, observe_phase, user_data=phase, begin=pc, end=pc)
    initialize_cache_geometry(cpu)
    cpu.mem_protect(0x200be000, 0x5000, 3)
    for address, length in ((0x203b6000, 4096), (0x200d4000, 4096), (0x200ee000, 4096), (0x20127000, 8192), (0x203b3000, 8192),
                            (0x206b6000, 0x6000), (0x221bd000, 0x24000000 - 0x221bd000)):
        cpu.mem_map(address, length, 3)
    cpu.mem_map(0xc0000000, 4096, 1)
    cpu.mem_write(0xc0000024, struct.pack("<I", 3))
    cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
    cpu.reg_write(UC_ARM_REG_R5, struct.unpack_from("<I", kernel, 0x9df60)[0])
    growth: list[int] = []

    def record_growth(machine: Uc, address: int, size: int, data: object) -> None:
        """Collect the real return statuses seen by the root allocation retry loop."""
        growth.append(machine.reg_read(UC_ARM_REG_R0))

    cpu.hook_add(UC_HOOK_CODE, record_growth, begin=0x2009e2bc, end=0x2009e2bc)
    cpu.emu_start(0x2009ec98, 0x2009ed6c, count=30000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009ed6c and growth == [207, 207, 207, 0]
    space, table, count = struct.unpack("<3I", cpu.mem_read(0x203b5670, 12))
    assert (space, table, count) == (0x221bd000, 0x20127f74, 126)
    assert cpu.mem_read(space + 0x14, 8) == bytes(8)
    slots, inline, inline_count, directory = struct.unpack("<4I", cpu.mem_read(space + 0x38, 16))
    assert (slots, inline, inline_count, directory) == (139, space + 448, 57, space + 3 * 4096)
    leaves = struct.unpack("<II", cpu.mem_read(directory, 8))
    assert leaves == (space + 4096, space + 8192)

    def record(slot: int) -> int:
        """Locate one record using the directory published during this boot."""
        if slot <= inline_count:
            return inline + (slot - 1) * 64
        leaf, index = divmod(slot - inline_count - 1, 64)
        return leaves[leaf] + index * 64

    rows = struct.iter_unpack("<5I", cpu.mem_read(table, count * 20))
    slot = 1
    for index, (flags, _group, lower, upper, name) in enumerate(rows):
        if flags & 0x10000:
            continue
        slot += 1
        if index == 3:
            assert lower == 0x221bc001
            lower = space + 6 * 4096  # Boot advances the bound after creating Initial and Idle.
        region = record(slot)
        assert cpu.mem_read(region, 4) == struct.pack("<I", slot << 6 | 4)
        assert cpu.mem_read(region + 20, 12) == struct.pack("<3I", space, lower, upper)
        if slot == 120:
            assert (lower, upper) == (0xd000a000, 0xd003ffff)
            assert bytes(cpu.mem_read(name, 11)) == b"MRSRAM_CFG\0"
    assert slot == 125

    for slot, name, entry, lower, upper, priority in (
        (126, b"Initial", 0x2009d6e0, 0x206b6b50, 0x206bab50, 255),
        (128, b"Idle", 0x200b72fc, 0x203b56ac, 0x203b5aac, 0),
    ):
        obj = record(slot)
        assert cpu.mem_read(obj, 4) == struct.pack("<I", slot << 6 | 6)
        task = int.from_bytes(cpu.mem_read(obj + 16, 4), "little")
        assert cpu.mem_read(task + 24, 8) == struct.pack("<II", upper - (4 if slot == 128 else 0), entry)
        assert cpu.mem_read(task + 0x78, 4) == struct.pack("<I", space)
        assert cpu.mem_read(task + 0x88, 4) == struct.pack("<I", obj)
        assert cpu.mem_read(task + 0x90, 4) == struct.pack("<I", priority)
        assert cpu.mem_read(task + 0x1ec, 8) == struct.pack("<II", lower, upper)
        pointer, length = struct.unpack("<II", cpu.mem_read(task + 0xc4, 8))
        assert length == len(name) and cpu.mem_read(pointer, length + 1) == name + b"\0"
    free_head = struct.pack("<I", record(130))
    assert cpu.mem_read(space + 0x34, 4) == free_head

    # Select the constructed Initial context explicitly. Scheduling is outside this test.
    initial = int.from_bytes(cpu.mem_read(record(126) + 16, 4), "little")
    sp, pc = struct.unpack("<II", cpu.mem_read(initial + 24, 8))
    cpu.mem_write(0x203b5b4c, struct.pack("<I", initial))
    cpu.mem_write(0x203b5b34, bytes(4))  # Model completion of the dispatch into Initial.
    cpu.reg_write(UC_ARM_REG_SP, sp)
    cpu.emu_start(pc, 0x2009d708, count=256)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009d708
    assert cpu.mem_read(0x200ee094, 4) == struct.pack("<I", record(1))
    initial_context = cpu.context_save()
    # Call the loader's real page source on exactly that root state.
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.emu_start(0x2009584c, 0x11000, count=512)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
    assert cpu.mem_read(space + 0x34, 4) == free_head

    # Resume enumeration on the same task and namespace, then select the page-donation loop.
    cpu.context_restore(initial_context)
    cpu.mem_write(0x203b5b50, struct.pack("<I", space))
    cpu.emu_start(0x2009d708, 0x2009d7b8, count=30000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009d7b8
    cpu.emu_start(0x2009d81c, 0x2009d888, count=30000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009d888
    head, count = struct.unpack("<II", cpu.mem_read(space + 0x14, 8))
    assert (head, count) == (0x23ff4000, 7550)
    assert cpu.mem_read(0x203b564c, 4) == struct.pack("<I", 12)
    if image is None:
        if trace is not None:
            trace.write_text("".join(json.dumps(row) + "\n" for row in milestones))
        return

    # Supply the archived descriptors at their linked address without their loader-created arrays.
    assert hashlib.sha256(image).hexdigest() == IMAGE_HASH
    metadata = 0x3d85000
    cpu.mem_map(metadata, 0x86000, 3)
    cpu.mem_write(metadata, image[0x16596fc:0x16596fc + 0x86000])
    partitions = int.from_bytes(cpu.mem_read(metadata + 4, 4), "little")
    partition = partitions + 12 * 64
    cpu.reg_write(UC_ARM_REG_R0, metadata)
    cpu.reg_write(UC_ARM_REG_R1, 12)
    cpu.reg_write(UC_ARM_REG_R2, 0)
    cpu.reg_write(UC_ARM_REG_R3, 1)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    # Stop before the first page-handle store to the absent descriptor array.
    cpu.emu_start(0x2008b79c, 0x200b6fb0, count=200000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b6fb0
    regions = int.from_bytes(cpu.mem_read(partition + 8, 4), "little")
    assert cpu.reg_read(UC_ARM_REG_R10) == regions + 32
    assert cpu.reg_read(UC_ARM_REG_R0) == 0 and cpu.mem_read(regions + 32 + 20, 4) == bytes(4)
    owner = int.from_bytes(cpu.mem_read(partition + 24, 4), "little")
    assert int.from_bytes(cpu.mem_read(owner, 4), "little") & 63 == 3
    assert cpu.mem_read(owner + 16, 4) == struct.pack("<I", head)
    assert cpu.mem_read(head, 4) == struct.pack("<I", owner)
    assert cpu.mem_read(head + 0x3c, 8) == struct.pack("<II", head + 704, 53)
    assert cpu.mem_read(head + 0x158, 8) == struct.pack("<II", 70, head + 424)
    assert cpu.mem_read(head + 0x170, 4) == struct.pack("<I", 4096)
    assert cpu.mem_read(space + 0x18, 4) == struct.pack("<I", count - 1)
    if trace is not None:
        trace.write_text("".join(json.dumps(row) + "\n" for row in milestones))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("elf", type=Path, nargs="?")
    parser.add_argument("--trace", type=Path)
    args = parser.parse_args()
    check_root_boot(load_kernel(args.firmware), args.elf.read_bytes() if args.elf else None, args.trace)
    print("Matched 124 root regions, both kernel task frames and the 7,550-page board reserve")
    if args.elf:
        print("Matched PJFS namespace creation from the root reserve through its second region descriptor")
