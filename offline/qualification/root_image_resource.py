"""Check native resource lookup and image-worker dispatch after ILOMAIN starts."""

import struct

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R6

from root_timer import deliver_clock_interrupt


def check_image_resource(cpu: Uc, events: list[dict[str, int | str]]) -> None:
    """Back the declared FYI region privately and follow root's first resource retry."""
    def word(address: int) -> int:
        return int.from_bytes(cpu.mem_read(address, 4), "little")

    def run_to(target: int) -> None:
        def stop_at_target(machine: Uc, address: int, size: int, data: object) -> None:
            machine.emu_stop()

        observer = cpu.hook_add(UC_HOOK_CODE, stop_at_target, begin=target, end=target)
        try:
            cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), target, count=1000000)
        finally:
            cpu.hook_del(observer)
        assert cpu.reg_read(UC_ARM_REG_PC) == target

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
    run_to(0x20020ef4)
    assert word(0x203b5b4c) == child and cpu.reg_read(UC_ARM_REG_R6) == 0xf8000000
    events.append(dict(phase="gkimg first bank read pending", task=child, address=cpu.reg_read(UC_ARM_REG_R6)))
