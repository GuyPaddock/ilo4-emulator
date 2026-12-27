"""Observe the stock register update and wait arguments without issuing a kernel call."""

from pathlib import Path
import sys

from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP

from board_wait import LOCAL, MASK, PHYSICAL
from check_health_route import application
from check_provider_i2c import execute, mapping
from runtime_lookup import PHYSICAL_RESOURCES


def check(image: bytes, sample: int) -> None:
    guest = mapping(image, 25)
    observed = []

    def read(machine, offset, size, data):
        observed.append((machine.reg_read(UC_ARM_REG_PC), offset, size))
        return sample

    def store(machine, offset, size, value, data):
        observed.append((machine.reg_read(UC_ARM_REG_PC), offset, size, value))

    guest.mmio_map(LOCAL & ~4095, 4096, read, None, store, None)
    # A stack marker verifies argument provenance without inventing a device object.
    marker = 0x12345678
    guest.mem_write(guest.reg_read(UC_ARM_REG_SP) + 12, marker.to_bytes(4, "little"))
    execute(guest, 0x125F0, 0x1260C)
    assert observed == [(0x125F4, 0xB4, 4), (0x125FC, 0xB4, 4, sample | MASK)]
    assert [guest.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)] == [marker, 0, 0]
    execute(guest, 0x1260C, 0x1780A10)
    assert guest.reg_read(UC_ARM_REG_R1) == 153


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    stock = application(Path(sys.argv[1]))
    assert PHYSICAL_RESOURCES["MRC0000"][1] + (LOCAL & 4095) == PHYSICAL
    for value in (0, MASK, 0xA5A51234, 0xFFFFFFFF):
        check(stock, value)
    print("Checked four isolated stock board updates through operation 153 argument setup.")
