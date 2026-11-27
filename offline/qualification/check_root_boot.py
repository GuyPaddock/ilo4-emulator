"""Verify root memory enumeration and kernel task construction on stock ARM code."""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R5, UC_ARM_REG_SP,
                               UC_CPU_ARM_926)

from pjfs_board_memory import initialize_cache_geometry
from verify_processor_query import load_kernel, make_service_machine


def check_root_boot(kernel: bytes) -> None:
    """Check the objects and task frames produced by the board startup slice."""
    cpu = make_service_machine(kernel, UC_CPU_ARM_926)
    initialize_cache_geometry(cpu)
    cpu.mem_protect(0x200be000, 0x5000, 3)
    for address, length in ((0x200d4000, 4096), (0x200ee000, 4096), (0x20127000, 8192), (0x203b3000, 8192),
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
    cpu.emu_start(0x2009ec98, 0x2009ed60, count=30000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009ed60 and growth == [207, 207, 207, 0]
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
            lower = space + 4 * 4096  # The region constructor observes the post-table cursor.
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
    # Call the loader's real page source on exactly that root state.
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.emu_start(0x2009584c, 0x11000, count=512)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
    assert cpu.mem_read(space + 0x34, 4) == free_head


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    check_root_boot(load_kernel(parser.parse_args().firmware))
    print("Matched root boot allocation, 124 physical regions and both kernel task frames")
