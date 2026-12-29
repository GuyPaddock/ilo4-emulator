"""Separate the stock HEALTH mode decision, fan loop and register stores in isolation."""

from pathlib import Path
import struct
import sys

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ, UC_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R6, UC_ARM_REG_SP

from check_health_route import application
from check_provider_i2c import execute, mapping
from stock_tail import FAN_BANK_SLOT


# Private scratch ranges in check_provider_i2c.mapping. No startup state is imported.
TABLE = 0x1000000
RECORDS = TABLE + 0x2000
BANK = TABLE + 0x3800
MODE = 0xC0A7C
INITIAL = 42
GROUPS = bytes(range(87, 93))


def check_output(image: bytes, mode: int, count: int) -> None:
    """Vary only the mode and count across otherwise identical synthetic fixtures."""
    guest = mapping(image, 8)
    guest.mem_map(0x1F00000, 4096)  # Zero-backed summary words, no device effects.
    for slot, address in ((0xD63F4, TABLE), (0xC305C, RECORDS), (FAN_BANK_SLOT, BANK)):
        guest.mem_write(slot, struct.pack("<I", address))
    guest.mem_write(TABLE + 0x1F40, b"\x01")
    guest.mem_write(TABLE + 0x1F50, struct.pack("<H", count))
    guest.mem_write(MODE, struct.pack("<I", mode))
    for index, group in enumerate(GROUPS):
        offset = index * 256
        guest.mem_write(TABLE + index * 4, struct.pack("<I", offset))
        guest.mem_write(RECORDS + offset + 0x30, bytes([0, 0, 12, 20, 0, 0, 16 + index]))
        guest.mem_write(RECORDS + offset + 0x5C, bytes([INITIAL, group]))
    guest.mem_write(BANK + 16, bytes([INITIAL]) * len(GROUPS))

    check_decision(guest, mode, count, [RECORDS + i * 256 for i in range(len(GROUPS))])


def check_decision(guest: Uc, mode: int, count: int, records: list[int]) -> None:
    """Check the stock decision against channel addresses independent of the guest index."""
    assert len(records) == len(GROUPS) and 0 <= count <= len(records)
    # Load the worker's own state pointers. Enter after acquisition and reload checks.
    execute(guest, 0x390E0, 0x390E8)
    assert guest.reg_read(UC_ARM_REG_R6) == MODE
    stack = guest.reg_read(UC_ARM_REG_SP)
    stages = []
    accesses = []
    loop_counts = []
    thermal = (0x36C5C, 0x36304, 0x3523C)
    channel = (0x34004, 0x33B9C, 0x20D90)

    def observe_stage(machine: Uc, pc: int, size: int, data: object) -> None:
        if pc in thermal or pc in channel or pc == 0x33FDC:
            stages.append(pc)

    def observe_count(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        if machine.reg_read(UC_ARM_REG_PC) == 0x9E05C:
            assert (address, size) == (TABLE + 0x1F50, 2)
            loop_counts.append(int.from_bytes(machine.mem_read(address, size), "little"))

    def observe_bank(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        if access == UC_MEM_READ:
            value = int.from_bytes(machine.mem_read(address, size), "little")
        accesses.append((machine.reg_read(UC_ARM_REG_PC), access, address, size, value))

    guest.hook_add(UC_HOOK_CODE, observe_stage)
    guest.hook_add(UC_HOOK_MEM_READ, observe_count, begin=TABLE + 0x1F50, end=TABLE + 0x1F51)
    guest.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, observe_bank, begin=BANK, end=BANK + 255)
    execute(guest, 0x391BC, 0x3942C, 20000)
    assert guest.reg_read(UC_ARM_REG_SP) == stack
    assert loop_counts and all(value == count for value in loop_counts)
    assert stages == [*(thermal if mode == 1 else ()), 0x33FDC, *(channel * count)]
    expected = GROUPS[:count] if mode == 1 else bytes(count)
    pairs = []
    for index, duty in enumerate(expected):
        address = BANK + 16 + index
        pairs.append((0x20D00, UC_MEM_READ, address, 1, INITIAL))
        pairs.append((0x20D90, UC_MEM_WRITE, address, 1, duty))
    assert accesses == pairs, (mode, count, accesses)
    final = expected + bytes([INITIAL]) * (len(GROUPS) - count)
    assert guest.mem_read(BANK + 16, len(GROUPS)) == final
    for address, duty, group in zip(records, final, GROUPS, strict=True):
        assert guest.mem_read(address + 0x5C, 2) == bytes([duty, group])


if __name__ == "__main__":
    assert __debug__
    image = application(Path(sys.argv[1]))
    for mode in (1, 3):
        for count in (0, 1, 6):
            check_output(image, mode, count)
    print("Verified six isolated HEALTH mode and count cases, command caches and register accesses.")
