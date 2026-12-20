"""Run the stock ADR register sequence with synthetic board and RAM values."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import UC_ARM_REG_R5

from adr_monitor import bind_adr
from check_health_route import application
from check_provider_i2c import execute, mapping


def exercise(image, status, control, initial):
    guest = mapping(image, 47)
    events = []
    bind_adr(guest, 0, 1, events, status=status, control=control)
    # Stock literal load, then the block after the helper's zero-result branch.
    execute(guest, 0x11E60, 0x11E64)
    assert guest.reg_read(UC_ARM_REG_R5) == 0x1F0004E
    guest.mem_write(0x2C70C, struct.pack("<I", initial))
    guest.mem_write(0x2DA40, b"\xa5" * 4)
    execute(guest, 0x11E70, 0x11EEC)
    enabled = bool(control & 0x40000000)
    flags = (0x30 if enabled else 0x20) if status & 0x8000 else 0
    assert guest.mem_read(0x2C70C, 4) == struct.pack("<I", (initial & ~0x30) | flags)
    assert guest.mem_read(0x2DA40, 4) == b"\x1f\0\xa5\xa5"
    reads = [row["value"] for row in events if row["event"] == "modeled ADR read"]
    assert reads == ([status, control, status] if enabled else [status, control])
    stores = [row for row in events if row["event"] == "ADR store without effect"]
    assert [(row["size"], row["value"]) for row in stores] == [
        (2, 6), (4, 64), (2, 30), (4, 1 << 30), (2, 31), (4, 1 << 31)]


if __name__ == "__main__":
    image = application(Path(sys.argv[1]))
    for status in (0, 0x8000, 0xFFFF7FFF, 0xFFFFFFFF):
        for control in (0, 0x40000000, 0xBFFFFFFF, 0xFFFFFFFF):
            for initial in (0xA5A5A585, 0x5A5A5A7A):
                exercise(image, status, control, initial)
    print("Verified 32 isolated stock ADR flag and register traces with synthetic inputs.")
