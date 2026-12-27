"""Isolate the first register accesses of the USB power-event task."""

from pathlib import Path
import sys

from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP

from check_health_route import application
from check_provider_i2c import execute, mapping
from runtime_lookup import PHYSICAL_RESOURCES


def check(image: bytes, first: int, status: int) -> None:
    guest = mapping(image, 15)
    accesses = []

    def read(machine, offset, width, data):
        accesses.append((machine.reg_read(UC_ARM_REG_PC), offset, width))
        return {0x20: first, 0: status}[offset]

    def write(machine, offset, width, value, data):
        accesses.append((machine.reg_read(UC_ARM_REG_PC), offset, width, value))

    guest.mmio_map(0x1F06000, 4096, read, None, write, None)
    # Stop at the first distinct path before it needs further device state.
    stop = 0x174B4 if status & 6 else 0x17650 if status & 1 else 0x328E4
    execute(guest, 0x17848, stop, 1000)
    assert accesses == [(0x178D0, 0x22, 2, 0x60C1), (0x178D8, 0x20, 2),
                        (0x178E4, 0x28, 2, 0), (0x17494, 0, 2)]
    assert guest.mem_read(0x72458, 4) == status.to_bytes(4, "little")
    if stop == 0x328E4:
        pointer = guest.reg_read(UC_ARM_REG_SP) + 8
        assert guest.reg_read(UC_ARM_REG_R0) == pointer and guest.reg_read(UC_ARM_REG_R1) == 1
        assert guest.mem_read(pointer, 22) == bytes(3) + b"\x04\x0e" + bytes(17)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    stock = application(Path(sys.argv[1]))
    assert PHYSICAL_RESOURCES["MR80400"][1:] == (0x80400000, 0x80400FFF)
    for sample in (0, 0xFFFF):
        for low in range(8):
            for high in (0, 0xFFF8):
                check(stock, sample, high | low)
    print("Verified 32 isolated UHCI power entry cases through three branch destinations.")
