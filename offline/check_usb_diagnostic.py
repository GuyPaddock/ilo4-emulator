"""Isolate the svcsILO USB diagnostic decision using synthetic device words."""

from itertools import product
from pathlib import Path
import sys

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP,
)

from check_health_route import application
from check_provider_i2c import execute, mapping


def check(image: bytes, first: int, second: int, selector: int) -> tuple:
    guest = mapping(image, 25)
    reads = []
    writes = []
    samples = {0x1F13000: first, 0x1F13014: second, 0x1F02070: selector}
    # Make both setting and clearing bit 6 observable, including unrelated bits.
    failure = selector == 1 << 24 and first == second == 0
    flags = 0xA504 | (0 if failure else 64)
    guest.mem_write(0x5C0B8, flags.to_bytes(4, "little") + (0x8102).to_bytes(4, "little"))
    guest.mem_write(0x5C414, b"!" * 120)
    guest.reg_write(UC_ARM_REG_LR, 0x1950C)
    guest.reg_write(UC_ARM_REG_R5, 0x1234)
    guest.reg_write(UC_ARM_REG_R6, 0x5678)
    sp = guest.reg_read(UC_ARM_REG_SP)

    def record(machine, access, address, size, value, data):
        writes.append((machine.reg_read(UC_ARM_REG_PC), address, size, value))

    guest.hook_add(UC_HOOK_MEM_WRITE, record)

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

    stop = 0x19548 if failure else 0x1956C
    execute(guest, 0x19534, stop)
    if failure:
        message = b"BMC USB port is not functional\0"
        assert guest.mem_read(guest.reg_read(UC_ARM_REG_R1), len(message)) == message
    else:
        message = b""
        assert guest.reg_read(UC_ARM_REG_R0) == 64
        assert guest.reg_read(UC_ARM_REG_R1) == 0x192D0
    execute(guest, stop, 0x1950C, 2000)
    assert len(reads) == 3
    assert guest.mem_read(0x5C414, 120) == message.ljust(119, b"\0") + b"!"
    store = 0x19908 if failure else 0x19944
    assert writes[-2:] == [(store, 0x5C0B8, 4, flags ^ 64), (store, 0x5C0BC, 4, 0x8142)]
    assert guest.reg_read(UC_ARM_REG_SP) == sp
    assert (guest.reg_read(UC_ARM_REG_R5), guest.reg_read(UC_ARM_REG_R6)) == (0x1234, 0x5678)
    return tuple(writes)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    stock = application(Path(sys.argv[1]))
    for bits in range(4):
        traces = [check(stock, a, b, bits << 24) for a, b in product((0, 1), (0, 1 << 31))]
        assert len(set(traces)) == (2 if bits == 1 else 1)
    print("Checked 16 isolated svcsILO USB returns, write traces and diagnostic flags.")
