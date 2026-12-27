"""Bound the discovery worker's queue fill in isolated stock ARM execution."""

from pathlib import Path
import sys

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_SP,
)

from check_health_route import application
from check_provider_i2c import execute, mapping


def check(image: bytes) -> None:
    guest = mapping(image, 38)
    stack = guest.reg_read(UC_ARM_REG_SP)
    execute(guest, 0x12138, 0x12158)
    name = guest.reg_read(UC_ARM_REG_R5)
    assert guest.mem_read(name, 15) == b"discovery_svcs\0"
    # Skip the startup log. Stop before the allocator and resume only the arithmetic.
    execute(guest, 0x1215C, 0x1881188)
    assert guest.reg_read(UC_ARM_REG_R7) == 4
    assert guest.reg_read(UC_ARM_REG_R1) == 0x120D8
    execute(guest, 0x1881190, 0x18811B8, 400)
    assert guest.reg_read(UC_ARM_REG_R8) == 4
    assert guest.reg_read(UC_ARM_REG_R6) == 512
    assert guest.reg_read(UC_ARM_REG_R0) == 6184
    execute(guest, 0x18811C0, 0x18811C4)
    count = guest.reg_read(UC_ARM_REG_R6)
    assert count == 256

    # Isolate the constructor's bounds check using a synthetic view and stack.
    guest.reg_write(UC_ARM_REG_SP, stack)
    guest.mem_write(stack, (1).to_bytes(4, "little"))
    for capacity in (3111, 3112, 4096):
        guest.reg_write(UC_ARM_REG_R0, 0x6000)
        guest.reg_write(UC_ARM_REG_R1, capacity)
        guest.reg_write(UC_ARM_REG_R2, count)
        guest.reg_write(UC_ARM_REG_R3, 4)
        guest.reg_write(UC_ARM_REG_SP, stack)
        if capacity < 3112:
            execute(guest, 0x1883B0C, 0x1883B64)
            assert guest.reg_read(UC_ARM_REG_R0) == 130
        else:
            execute(guest, 0x1883B0C, 0x1883B80)
            assert guest.reg_read(UC_ARM_REG_R8) == 1036
            assert guest.reg_read(UC_ARM_REG_R9) == 2076

    # Skip service calls. Exercise the actual clear routine with nonzero guards.
    guest.mem_map(0x6000, 4096)
    guest.mem_write(0x6000, b"!" * 4096)
    writes = []

    def observe(machine, access, address, size, value, data):
        writes.append((address, size, value))

    guest.hook_add(UC_HOOK_MEM_WRITE, observe, begin=0x6000, end=0x6FFF)
    execute(guest, 0x1883C38, 0x1883C4C, 2000)
    assert guest.mem_read(0x6000, 4096) == b"!" * 1036 + bytes(2076) + b"!" * 984
    assert writes == [(address, 4, 0) for address in range(0x640C, 0x6C28, 4)]
    assert guest.reg_read(UC_ARM_REG_LR) == 0x1782FFC


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    check(application(Path(sys.argv[1])))
    print("Checked discovery queue sizing, three capacities and 519 stock word stores on a synthetic page.")
