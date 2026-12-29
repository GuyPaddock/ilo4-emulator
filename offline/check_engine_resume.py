"""Exercise the resumed engine observer with isolated ARM calls and a synthetic namespace."""

from pathlib import Path
import struct
import sys

from unicorn import UC_ARCH_ARM, UC_HOOK_MEM_WRITE_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_SP, UC_CPU_ARM_926,
)

from check_health_route import application
from check_provider_i2c import execute, mapping
from dvc_buffer import BOARD, ENGINE, FILLS, LOCAL, SOURCE, BufferPage, binding
from engine_resume import DESCRIPTOR, DESTINATION, EngineBuffer

PREFIX = 0x1E000000
BOARD_PAGE = PREFIX + 0x1F10000
VIEW = 0x30110000
OBJECT = VIEW + 64
LEAF = 0x30111000


def machine() -> Uc:
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.ctl_set_cpu_model(UC_CPU_ARM_926)
    cpu.cpr_write(15, 0, 13, 0, 0, 0, False, PREFIX)
    return cpu


def namespace() -> Uc:
    """Build synthetic references, coarse tables and distinct board samples."""
    cpu = machine()
    for page in (0x200C2000, 0x203B5000, ENGINE, 0x30100000, 0x30101000, VIEW, LEAF,
                 0xA0004000, 0xC0000000):
        cpu.mem_map(page, 4096)

    def put(address: int, *values: int) -> None:
        cpu.mem_write(address, struct.pack(f"<{len(values)}I", *values))

    put(0x203B5B4C, ENGINE)
    put(0x200C2EC0, PREFIX)
    owner, inline = 0x30100000, 0x30101000
    put(ENGINE + 0x78, owner)
    put(owner + 0x38, 64, inline, 64, 0)
    for handle, target in ((62, OBJECT), (10, VIEW)):
        slot = inline + (handle - 1) * 64
        put(slot, handle << 6 | 1)
        put(slot + 16, owner)
        put(slot + 32, target)
    put(OBJECT, 15 << 6 | 4)
    put(OBJECT + 24, SOURCE, SOURCE + 65535)
    put(VIEW, 4)
    put(VIEW + 20, owner, LOCAL, LOCAL + 65535)
    put(VIEW + 48, OBJECT)
    put(VIEW + 60, 16)
    put(0xA0004000 + (PREFIX >> 20) * 4, LEAF | 1)
    put(LEAF + (LOCAL >> 12) * 4, *(SOURCE + i * 4096 + 0xFF2 for i in range(16)))
    put(0xA0004000 + (BOARD_PAGE >> 20) * 4, LEAF + 1025)
    put(LEAF + 1024 + 16 * 4, 0xC0000FF2)
    put(0xC0000408, 17, 23)
    return cpu


def check(image: bytes, sentinel: int) -> dict:
    """Use genuine clear and packing code, followed by a separately entered stock copy."""
    kernel, guest = namespace(), machine()
    source = mapping(image, 1)
    for start, end, perms in source.mem_regions():
        length = end + 1 - start
        guest.mem_map(PREFIX + start, length, perms)
        guest.mem_write(PREFIX + start, bytes(source.mem_read(start, length)))
    scratch = 0x1000000
    guest.reg_write(UC_ARM_REG_SP, scratch + 0x3000)
    guest.mem_write(PREFIX + 0x4BE9C, struct.pack("<I", 2))
    guest.mem_write(PREFIX + DESCRIPTOR, struct.pack("<4I", 4, DESTINATION, 0, 0))
    first = BufferPage(0x73)
    first.index, first.board_index = len(FILLS), len(BOARD)
    buffer = EngineBuffer(first, sentinel)
    buffer.observe(guest, PREFIX)
    events = []
    buffer.board(kernel, guest, BOARD_PAGE, events)
    guest.reg_write(UC_ARM_REG_R6, scratch)
    guest.reg_write(UC_ARM_REG_R7, BOARD_PAGE - PREFIX + 0xC0)
    execute(guest, 0x1201C, 0x1202C)
    assert [row["sample"] for row in events] == [17, 23]
    assert [int.from_bytes(guest.mem_read(PREFIX + scratch + n, 4), "little") for n in (28, 44)] == [17, 23]

    def admit(cpu: Uc, access: int, address: int, size: int, value: int, data: object) -> bool:
        buffer.map(kernel, cpu, PREFIX, address, size, value)
        return True

    guest.hook_add(UC_HOOK_MEM_WRITE_UNMAPPED, admit)
    guest.reg_write(UC_ARM_REG_R0, 6)
    execute(guest, 0x16B28, 0x167BC, 5000)
    guest.reg_write(UC_ARM_REG_R0, scratch)
    guest.reg_write(UC_ARM_REG_R1, DESTINATION)
    guest.reg_write(UC_ARM_REG_R2, 3)
    guest.reg_write(UC_ARM_REG_LR, 0x16B20)
    execute(guest, 0x1782BFC, 0x16B20)
    row = buffer.finish(kernel, guest, PREFIX)
    assert row["second_bytes"] == 284 and row["stores"] == row["reads"] == 3
    assert buffer.expected[:2920] == bytes([0x73]) * 2920
    assert buffer.expected[2920:2923] == guest.mem_read(PREFIX + scratch, 3)
    assert buffer.expected[2923:4380] == bytes(1457)
    assert buffer.expected[4380:] == bytes([sentinel]) * (8192 - 4380)
    return row


if __name__ == "__main__":
    assert __debug__
    image = application(Path(sys.argv[1]))
    assert check(image, 0xA5) == check(image, 0)
    for address in (LEAF + 0x6E * 4, VIEW + 20, VIEW + 48, VIEW + 28, 0x200C2EC0):
        kernel = namespace()
        assert binding(kernel, PREFIX) == (OBJECT, VIEW)
        kernel.mem_write(address, bytes(4))
        try:
            binding(kernel, PREFIX)
        except AssertionError:
            continue
        raise AssertionError(f"accepted inconsistent mapping at {address:#x}")
    print("Checked engine packing, cross-page clear, two fill sentinels and five invalid bindings.")
