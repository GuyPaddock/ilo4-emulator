"""Isolate the svcsILO USB diagnostic decision using synthetic device words."""

from itertools import product
from pathlib import Path
import sys

from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1

from check_health_route import application
from check_provider_i2c import execute, mapping


def check(image: bytes, first: int, second: int, selector: int) -> None:
    guest = mapping(image, 25)
    reads = []
    samples = {0x1F13000: first, 0x1F13014: second, 0x1F02070: selector}

    def read(machine, offset, size, base):
        reads.append((machine.reg_read(UC_ARM_REG_PC), base + offset, size))
        return samples[base + offset]

    def write(machine, offset, size, value, base):
        raise AssertionError(("unexpected device store", base + offset, size, value))

    for page in (0x1F13000, 0x1F02000):
        guest.mmio_map(page, 4096, read, page, write, page)

    execute(guest, 0x19510, 0x19534)
    assert reads == [(0x19524, 0x1F13000, 4), (0x1952C, 0x1F13014, 4), (0x45874, 0x1F02070, 4)]
    result = (0, 1, 0, 0xFFFFFFFF)[selector >> 24]
    assert guest.reg_read(UC_ARM_REG_R0) == result

    # Stop before either diagnostic path calls a formatting or reporting routine.
    if result == 1 and first == second == 0:
        execute(guest, 0x19534, 0x19548)
        message = b"BMC USB port is not functional\0"
        assert guest.mem_read(guest.reg_read(UC_ARM_REG_R1), len(message)) == message
    else:
        execute(guest, 0x19534, 0x1956C)
        assert guest.reg_read(UC_ARM_REG_R0) == 64
        assert guest.reg_read(UC_ARM_REG_R1) == 0x192D0


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    stock = application(Path(sys.argv[1]))
    for a, b, bits in product((0, 1), (0, 1 << 31), range(4)):
        check(stock, a, b, bits << 24)
    print("Checked 16 isolated svcsILO USB diagnostic decisions with synthetic register words.")
