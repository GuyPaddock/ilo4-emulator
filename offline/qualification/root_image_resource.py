"""Check native resource lookup and image-worker dispatch after ILOMAIN starts."""

import hashlib
import struct

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                               UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_SP)

from retry_lookup import word
from root_timer import deliver_clock_interrupt
from stock_tail import IMAGE_HASH


def run_until_instruction(cpu: Uc, target: int, budget: int) -> None:
    """Run the kernel to a named instruction before it executes."""
    def stop_at_target(machine: Uc, address: int, size: int, data: object) -> None:
        """Stop even when the target is inside a translated block."""
        machine.emu_stop()

    observer = cpu.hook_add(UC_HOOK_CODE, stop_at_target, begin=target, end=target)
    try:
        cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), target, count=budget)
    finally:
        cpu.hook_del(observer)
    assert cpu.reg_read(UC_ARM_REG_PC) == target


def check_image_buffer_request(cpu: Uc, root: int) -> tuple[int, int]:
    """Resolve ILOMAIN's output buffer from the native allocation and send."""
    buffer, limit = struct.unpack("<II", cpu.mem_read(0x200ee070, 8))
    capacity = limit - buffer
    assert (buffer, capacity) == (0x207bc000, 26 << 20)
    assert struct.unpack("<II", cpu.mem_read(0x201129b8, 8)) == (buffer, capacity)
    assert word(cpu, 0x203b5b4c) == root and cpu.reg_read(UC_ARM_REG_R1) == 7
    assert (cpu.reg_read(UC_ARM_REG_R2), cpu.reg_read(UC_ARM_REG_R3)) == (buffer, capacity)
    return buffer, capacity


def check_image_resource(cpu: Uc, events: list[dict[str, int | str]], stage: str) -> None:
    """Back the declared FYI region privately and follow root's first resource retry."""
    def word(address: int) -> int:
        return int.from_bytes(cpu.mem_read(address, 4), "little")

    def run_to(target: int, budget: int = 1000000) -> None:
        """Run the current boot path to its next observed instruction."""
        run_until_instruction(cpu, target, budget)

    _, table, count = struct.unpack("<3I", cpu.mem_read(0x203b5670, 12))
    matches = []
    for row in range(count):
        flags, group, lower, upper, name = struct.unpack("<5I", cpu.mem_read(table + 20 * row, 20))
        if name and bytes(cpu.mem_read(name, 9)) == b"MRFYIRAM\0":
            matches.append((row, flags, group, lower, upper))
    assert matches == [(19, 0x507, 0, 0x67ff0000, 0x67ff3fff)]
    row, _, _, lower, upper = matches[0]
    length = upper - lower + 1
    cpu.mem_map(lower, length, 3)
    cpu.mem_write(lower, bytes([0xa5]) * length)
    for page in (0x200f8000, 0x200f6000):
        cpu.mem_map(page, 4096, 3)
    root = word(0x203b5b4c)
    run_to(0x200357c8)
    assert bytes(cpu.mem_read(lower, length)) == bytes(length)
    assert bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), 9)) == b"CONGKIMG\0"
    slot = cpu.reg_read(UC_ARM_REG_R0)
    run_to(0x200357cc)
    assert cpu.reg_read(UC_ARM_REG_R0) == 138 and word(slot) == 0
    events.append(dict(phase="MRFYIRAM clear completed", row=row, start=lower, size=length,
                       backing="private modeled RAM"))
    events.append(dict(phase="CONGKIMG lookup", status=138, handle=word(slot)))
    run_to(0x20021bdc)
    child = word(0x203b5b4c)
    pointer, size = struct.unpack("<II", cpu.mem_read(child + 0xc4, 8))
    assert child != root and bytes(cpu.mem_read(pointer, size)) == b"gkimg"
    assert word(child + 0x90) == 127 and word(child + 0x1f0) - word(child + 0x1ec) == 12288
    events.append(dict(phase="gkimg entry", task=child, entry=cpu.reg_read(UC_ARM_REG_PC), priority=127))
    run_to(0x200b72fc)
    idle = word(0x203b5b4c)
    assert idle not in (child, root) and word(root + 0x158) == 21
    assert bytes(cpu.mem_read(0xc0000098, 8)) == struct.pack("<Q", 10000000)
    deliver_clock_interrupt(cpu, 10005000)
    assert word(0x203b5b54) == 0x200ef360
    cpu.reg_write(UC_ARM_REG_R0, idle)
    cpu.emu_start(0x200b0a00, 0x200357dc, count=200000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200357dc and word(0x203b5b4c) == root
    run_to(0x200357c8)
    assert cpu.reg_read(UC_ARM_REG_R0) == slot
    assert bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), 9)) == b"CONGKIMG\0"
    run_to(0x200357cc)
    assert cpu.reg_read(UC_ARM_REG_R0) == 0 and word(slot) != 0
    events.append(dict(phase="CONGKIMG lookup", status=0, handle=word(slot), counter=10005000))
    if stage == "image-buffer":
        run_to(0x20035970)
        buffer, capacity = check_image_buffer_request(cpu, root)
        events.append(dict(phase="ILOMAIN provides image buffer", address=buffer, capacity=capacity,
                           task=root, service=7))
    run_to(0x20020ef4)
    assert word(0x203b5b4c) == child and cpu.reg_read(UC_ARM_REG_R6) == 0xf8000000
    events.append(dict(phase="gkimg first bank read pending", task=child, address=cpu.reg_read(UC_ARM_REG_R6)))
    if stage == "board-resource":
        return

    descriptor = cpu.reg_read(UC_ARM_REG_R7)
    catalog = word(descriptor + 4)
    base, length = struct.unpack("<II", cpu.mem_read(descriptor + 16, 8))
    assert (base, length) == (0xf8000000, 0x1000000)
    # Both bank contents are experimental inputs. Guest access is read-only.
    copied = stage in ("bank-copy", "image-buffer")
    contents = bytes(cpu.mem_read(0xf9000000, length)) if copied else b"\xff" * length
    cpu.mem_map(base, length, 1)
    cpu.mem_write(base, contents)
    run_to(0x200213e0)
    count = cpu.reg_read(UC_ARM_REG_R0)
    assert count == (5 if copied else 0)
    entries = bytearray(cpu.mem_read(catalog, count * 64)) if count else bytearray()
    events.append(dict(phase="gkimg catalog", task=child, base=base, size=length, entries=count,
                       backing="copy of archived bank" if copied else "synthetic all ff"))
    offsets = (0, 0x440, 0xef0000, 0xf70000, 0xff0000)
    for index in range(count):
        row = entries[index * 64:(index + 1) * 64]
        status, _, kind, _, offset, _, size = struct.unpack_from("<7I", row)
        assert offset == offsets[index] and size <= length - offset
        events.append(dict(phase="catalog record", index=index, status=status, kind=kind,
                           offset=offset, size=size))
        # The caller requests 64 KiB alignment. The stock formatter fills two fields before IPC.
        lower = offset & ~0xffff
        extent = ((offset - lower + size + 0xffff) // 65536) * 65536
        struct.pack_into("<I", entries, index * 64 + 20, lower)
        struct.pack_into("<I", entries, index * 64 + 28, extent)
    run_to(0x200359d8)
    sp = cpu.reg_read(UC_ARM_REG_SP)
    assert word(0x203b5b4c) == root and cpu.reg_read(UC_ARM_REG_R0) == 0
    assert struct.unpack("<3I", cpu.mem_read(sp + 48, 12)) == (0, len(entries), len(entries))
    destination = word(0x20035bac)
    if entries:
        assert bytes(cpu.mem_read(destination, len(entries))) == entries
    events.append(dict(phase="ILOMAIN catalog reply", task=root, status=0, returned_bytes=len(entries)))
    run_to(0x20035a84)
    selected = cpu.reg_read(UC_ARM_REG_R6)
    assert selected == (destination + 64 if copied else 0)
    events.append(dict(phase="ILOMAIN catalog selection", record=selected))
    if copied:
        run_to(0x20035acc)
        assert cpu.reg_read(UC_ARM_REG_R1) == 3 and cpu.reg_read(UC_ARM_REG_R3) == 0x448
        events.append(dict(phase="ILOMAIN selected image request", service=3, argument=0x448))
    else:
        run_to(0x20035cd0)
        events.append(dict(phase="ILOMAIN empty catalog branch", pc=0x20035cd0))
    if stage != "image-buffer":
        return

    # Back only the native kernel address interval. Other board views have no modeled alias.
    cpu.mem_map(buffer, capacity, 3)
    cpu.mem_map(0x200f4000, 4096, 3)
    run_to(0x2000dcac, 4000000000)
    check_loaded_image(cpu, buffer, (child, root, idle), events)


def check_loaded_image(cpu: Uc, buffer: int, boot_tasks: tuple[int, ...],
                       events: list[dict[str, int | str]]) -> tuple[bytes, int]:
    """Check the decoded stock ELF and the loader's native partition returns."""
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2000dcac
    loader = word(cpu, 0x203b5b4c)
    name, length = struct.unpack("<II", cpu.mem_read(loader + 0xc4, 8))
    assert bytes(cpu.mem_read(name, length)) == b"LoaderTask"
    assert loader not in boot_tasks and cpu.reg_read(UC_ARM_REG_R0) == 0
    image_size = 24048632
    image = bytes(cpu.mem_read(buffer, image_size))
    digest = hashlib.sha256(image).hexdigest()
    assert digest == IMAGE_HASH
    events.append(dict(phase="LoaderTask receives image request", task=loader, decoded_size=image_size,
                       address=buffer, sha256=digest, status=0))
    run_until_instruction(cpu, 0x2000e4d8, 1000000)
    metadata = cpu.reg_read(UC_ARM_REG_R0)
    partitions = word(cpu, metadata)
    assert partitions == 50
    run_until_instruction(cpu, 0x2000d288, 1000000)
    assert cpu.reg_read(UC_ARM_REG_R0) == metadata and cpu.reg_read(UC_ARM_REG_R1) == word(cpu, metadata + 4)
    returns: list[tuple[int, int]] = []

    def partition_return(machine: Uc, pc: int, size: int, data: object) -> None:
        """Capture each partition status under the dispatched loader."""
        assert word(machine, 0x203b5b4c) == loader
        returns.append((machine.reg_read(UC_ARM_REG_R5), machine.reg_read(UC_ARM_REG_R0)))

    hook = cpu.hook_add(UC_HOOK_CODE, partition_return, begin=0x2008bb00, end=0x2008bb00)
    try:
        run_until_instruction(cpu, 0x2000d2cc, 650000000)
    finally:
        cpu.hook_del(hook)
    assert returns == [(index, 0) for index in range(1, partitions)]
    assert word(cpu, 0x203b5b4c) == loader and cpu.reg_read(UC_ARM_REG_R0) == metadata
    assert cpu.reg_read(UC_ARM_REG_R1) == 0xffffffff
    high, low = struct.unpack("<II", cpu.mem_read(loader + 0xdc, 8))
    events.append(dict(phase="native loader calls initial-task constructor", task=loader, metadata=metadata,
                       successful_partitions=len(returns), caller_high=high, caller_low=low,
                       constructor_mode=cpu.reg_read(UC_ARM_REG_R2)))
    return image, metadata
