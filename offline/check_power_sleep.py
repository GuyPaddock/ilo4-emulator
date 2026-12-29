"""Isolate power-task call arguments before and after the host configuration exchange."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R5, UC_ARM_REG_SP

from check_health_route import application
from check_provider_i2c import execute, mapping
from provider_rtc import bind_selector
from thermal_workers import SLEEP_ENTRY, TIMER_CALL


def check(image: bytes, count: int, sample: int) -> None:
    guest = mapping(image, 20)
    execute(guest, 0x3EB00, 0x5949C, 500)
    sp = guest.reg_read(UC_ARM_REG_SP)
    assert guest.reg_read(UC_ARM_REG_LR) == 0x1D544
    assert guest.mem_read(guest.reg_read(UC_ARM_REG_R0), 7) == b"CQHDVX\0"
    assert guest.reg_read(UC_ARM_REG_R1) == sp + 4 and guest.reg_read(UC_ARM_REG_R2) == sp + 2
    assert guest.mem_read(sp + 2, 2) == b"\x08\0"

    # Markers distinguish the three source bytes. Skip the host and GPIO calls.
    guest.mem_write(sp + 2, struct.pack("<H3B", count, 0x12, 0x34, 0x56))
    for start, address, value in [(0x1D554, 0x49, 0x12), (0x1D560, 0x4A, 0x34)]:
        execute(guest, start, 0x71880)
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (address, value)
    if count > 2:
        execute(guest, 0x1D56C, 0x71880)
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (0x4B, 0x56)
        assert guest.reg_read(UC_ARM_REG_LR) == 0x1D580
    else:
        execute(guest, 0x1D56C, 0x1D580)
        assert guest.reg_read(UC_ARM_REG_LR) == 0x1D56C

    flag = guest.reg_read(UC_ARM_REG_R5)
    assert flag == 0xAD560
    execute(guest, 0x1D580, SLEEP_ENTRY)
    assert guest.mem_read(flag, 1) == b"\x01"
    assert guest.reg_read(UC_ARM_REG_R0) == 500000 and guest.reg_read(UC_ARM_REG_LR) == 0x1D590
    caller = guest.context_save()
    execute(guest, SLEEP_ENTRY, TIMER_CALL, 3000)
    assert guest.reg_read(UC_ARM_REG_R1) == 0
    assert struct.unpack("<2I", guest.mem_read(guest.reg_read(UC_ARM_REG_R0), 8)) == (0, 0x7FFFFFFF)
    # Inspect the continuation separately. No timer expiry is supplied.
    guest.context_restore(caller)
    execute(guest, 0x1D590, 0x3EB04)
    assert guest.mem_read(flag, 1) == b"\0"
    parent_sp = guest.reg_read(UC_ARM_REG_SP)
    events = []
    bind_selector(guest, 0x1F02000, 0, 0x23990000, events, sample, partition=20)
    execute(guest, 0x3EB04, 0x3EB08)
    assert events == [dict(event="shared selector read", task=0x23990000, pc=0x21230,
                           physical=0x80200070, value=sample)]
    assert guest.reg_read(UC_ARM_REG_R0) == sample >> 24
    # Stop on entry to the first selected callee. Neither return value is modeled.
    if sample:
        execute(guest, 0x3EB08, 0x719F0)
        assert guest.reg_read(UC_ARM_REG_LR) == 0x3EB1C
        assert guest.reg_read(UC_ARM_REG_R0) == 4 and guest.reg_read(UC_ARM_REG_R1) == parent_sp + 18
    else:
        execute(guest, 0x3EB08, 0x5D598)
        assert guest.reg_read(UC_ARM_REG_LR) == 0x3EB48
        assert guest.reg_read(UC_ARM_REG_R0) == 2


def check_table(image: bytes, mask: int | None) -> None:
    """Compare an untouched mapping with explicit synthetic initialized-table cases."""
    guest = mapping(image, 20)
    if mask is None:
        assert guest.mem_read(0xB95D8, 4) == bytes(4)
        execute(guest, 0x3EB40, 0x1882118, 10000)
        assert guest.reg_read(UC_ARM_REG_LR) == 0x5D6D0
        assert guest.mem_read(guest.reg_read(UC_ARM_REG_R0), 15) == b"xeplat_service\0"
        assert guest.reg_read(UC_ARM_REG_R2) == 12
        assert guest.mem_read(guest.reg_read(UC_ARM_REG_SP), 4) == struct.pack("<I", 40)
        return

    guest.mem_write(0xB95D8, struct.pack("<I", 1))
    guest.mem_write(0x8FB4C, mask.to_bytes(11, "little"))
    execute(guest, 0x3EB40, 0x3EB48)
    assert guest.reg_read(UC_ARM_REG_R0) == (mask >> 2 & 1)
    resume = 0x3EB48
    if not mask & (1 << 2):
        execute(guest, resume, 0x3EB58)
        assert guest.reg_read(UC_ARM_REG_R0) == (mask >> 80 & 1)
        resume = 0x3EB58
    if mask & ((1 << 2) | (1 << 80)):
        execute(guest, resume, 0x7CB48)
        assert guest.reg_read(UC_ARM_REG_LR) == 0x3EB80
    else:
        execute(guest, resume, 0x188223C, 1000)
        assert guest.reg_read(UC_ARM_REG_LR) == 0x5F9B8
        assert guest.mem_read(guest.reg_read(UC_ARM_REG_R0), 11) == b"iLOService\0"
        assert guest.mem_read(guest.reg_read(UC_ARM_REG_R1), 4) == struct.pack("<I", 11)
        assert guest.reg_read(UC_ARM_REG_R2) == 268


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    stock = application(Path(sys.argv[1]))
    for length in (0, 2, 3, 8):
        for selector in (0, 1 << 24):
            check(stock, length, selector)
    for bits in (None, 0, 1 << 2, 1 << 80, 1 << 3 | 1 << 79):
        check_table(stock, bits)
    print("Checked four isolated GPIO lengths, half-second conversion, both wake branches and five table cases.")
