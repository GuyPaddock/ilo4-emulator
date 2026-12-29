"""Exercise the HEALTH service arguments, queue bounds and fill on an isolated page."""

from pathlib import Path
import sys

from unicorn import UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R6, UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_SP,
)

from check_health_route import application
from check_power_service import arguments
from check_provider_i2c import execute, mapping


def check(image: bytes) -> None:
    guest = mapping(image, 8)
    stack = guest.reg_read(UC_ARM_REG_SP)
    # Begin after the nested child activation. Observe the genuine constructor call.
    execute(guest, 0x29438, 0x1881164)
    name, handler, request, reply = arguments(guest)
    assert guest.mem_read(name, 7) == b"HEALTH\0"
    assert (name, handler, request, reply) == (0x294C0, 0x28C28, 1092, 1100)
    assert guest.reg_read(UC_ARM_REG_LR) == 0x2944C
    execute(guest, 0x1881164, 0x1881188)
    # Skip allocation. Only the sizing arithmetic and the halving instruction run.
    execute(guest, 0x1881190, 0x18811B8, 400)
    assert guest.reg_read(UC_ARM_REG_R0) == 4152
    assert guest.reg_read(UC_ARM_REG_R6) == 2
    execute(guest, 0x18811C0, 0x18811C4)
    count, width = guest.reg_read(UC_ARM_REG_R6), guest.reg_read(UC_ARM_REG_R8)
    assert (count, width) == (1, 2048)

    page = 0xF000
    guest.mem_write(stack, (1).to_bytes(4, "little"))
    for capacity in (2095, 2096, 4096):
        guest.reg_write(UC_ARM_REG_SP, stack)
        guest.reg_write(UC_ARM_REG_R0, page)
        guest.reg_write(UC_ARM_REG_R1, capacity)
        guest.reg_write(UC_ARM_REG_R2, count)
        guest.reg_write(UC_ARM_REG_R3, width)
        if capacity == 2095:
            execute(guest, 0x1883B0C, 0x1883B64)
            assert guest.reg_read(UC_ARM_REG_R0) == 130
        else:
            execute(guest, 0x1883B0C, 0x1883B80)
            assert (guest.reg_read(UC_ARM_REG_R8), guest.reg_read(UC_ARM_REG_R9)) == (16, 2080)

    # No service successes supplied. Start the fill with the bounds registers above.
    guest.mem_map(page, 4096)
    guard = bytes(range(256)) * 16
    guest.mem_write(page, guard)
    stores = []

    def observe(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        stores.append((address - page, size, value))

    guest.hook_add(UC_HOOK_MEM_WRITE, observe, begin=page, end=page + 4095)
    execute(guest, 0x1883C38, 0x1883C4C, 2000)
    assert stores == [(i, 4, 0) for i in range(16, 2096, 4)]
    assert guest.mem_read(page, 4096) == guard[:16] + bytes(2080) + guard[2096:]
    assert guest.reg_read(UC_ARM_REG_LR) == 0x1782FFC


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    check(application(Path(sys.argv[1])))
    print("Checked HEALTH constructor arguments, three capacities and 520 isolated ARM stores.")
