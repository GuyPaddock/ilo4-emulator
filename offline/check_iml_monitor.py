"""Check isolated HEALTH monitor creation and queue selection before any service reply."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP

from check_health_route import application
from check_power_service import arguments
from check_provider_i2c import execute, mapping


def check(image: bytes) -> None:
    """Exercise both constructor branches and the empty and populated queue cache."""
    for selector, target in ((0, 0x17A54D8), (1, 0x17A5C90)):
        guest = mapping(image, 8)
        guest.mem_write(0x17D81DC, struct.pack("<I", selector))
        execute(guest, 0x159A4, target)
        assert arguments(guest) == (128, 0x2346C, 0, 4096)
        name, output = struct.unpack("<2I", guest.mem_read(guest.reg_read(UC_ARM_REG_SP), 8))
        assert guest.mem_read(name, 21) == b"Health - IML monitor\0" and output == 0xC304C

    for cached in (0, 73):
        guest = mapping(image, 8)
        stack = guest.reg_read(UC_ARM_REG_SP)
        guest.mem_write(0x1C45BD0, struct.pack("<I", cached))
        execute(guest, 0x2346C, 0x1C156A4)
        assert arguments(guest)[:2] == (0, stack - 528)
        assert guest.reg_read(UC_ARM_REG_LR) == 0x23488
        if cached:
            execute(guest, 0x1C156A4, 0x1C333A0)
            assert guest.reg_read(UC_ARM_REG_R0) == cached
            continue
        execute(guest, 0x1C156A4, 0x17A3AE4)
        descriptors, queue, kind, _ = arguments(guest)
        assert guest.mem_read(queue, 11) == b"lcq_health\0"
        assert guest.mem_read(kind, 13) == b"MessageQueue\0"
        assert struct.unpack("<12I", guest.mem_read(descriptors, 48))[::4] == (2, 2, 130)

    for index, buffer in ((6, stack - 528), (0, 0)):
        guest = mapping(image, 8)
        guest.reg_write(UC_ARM_REG_R0, index)
        guest.reg_write(UC_ARM_REG_R1, buffer)
        execute(guest, 0x1C156A4, 0x1C1577C)
        assert guest.reg_read(UC_ARM_REG_R0) == 1


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    check(application(Path(sys.argv[1])))
    print("Checked two IML constructor paths, queue lookup, cached dispatch and two rejected arguments.")
