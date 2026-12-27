"""Isolate power-task call arguments before and after the host configuration exchange."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R5, UC_ARM_REG_SP

from check_health_route import application
from check_provider_i2c import execute, mapping
from thermal_workers import SLEEP_ENTRY, TIMER_CALL


def check(image: bytes, count: int) -> None:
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
    execute(guest, SLEEP_ENTRY, TIMER_CALL, 3000)
    assert guest.reg_read(UC_ARM_REG_R1) == 0
    assert struct.unpack("<2I", guest.mem_read(guest.reg_read(UC_ARM_REG_R0), 8)) == (0, 0x7FFFFFFF)
    # Inspect the continuation separately. No timer expiry is supplied.
    guest.reg_write(UC_ARM_REG_R5, flag)
    execute(guest, 0x1D590, 0x1D598)
    assert guest.mem_read(flag, 1) == b"\0"


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    stock = application(Path(sys.argv[1]))
    for length in (0, 2, 3, 8):
        check(stock, length)
    print("Checked four isolated power-manager GPIO branches and the half-second sleep conversion.")
