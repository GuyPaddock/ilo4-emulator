"""Exercise stock partition 20 monitor stores, wait arguments and status decoding."""

from pathlib import Path
from itertools import product
import sys

from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                               UC_ARM_REG_R5, UC_ARM_REG_R8, UC_ARM_REG_SP)

from check_health_route import application
from check_provider_i2c import execute, mapping
from power_monitor import MASK, MONITOR, PAGE, PHYSICAL, MonitorBoard

TRAP = 0x1780A24
STACK = 0x1003000
OBJECT = 0x8E228
HANDLE = 37  # Synthetic sentinel to check the argument source.


def check(image):
    guest = mapping(image, 20)
    guest.mem_write(OBJECT, HANDLE.to_bytes(4, "little"))
    reg = guest.reg_read
    cases = 0
    for selector, bits in product(range(4), range(32)):
        flags = sum((bits >> index & 1) << bit for index, bit in enumerate((0, 1, 8, 9, 22)))
        status = (selector << 24) | 0x80000004
        state = (0, 1, 0, 0xFFFFFFFF)[selector]
        events = []
        board = MonitorBoard(status | MASK)
        board.bind(guest, PAGE, 0, MONITOR, events)
        guest.reg_write(UC_ARM_REG_SP, STACK)
        execute(guest, 0x1DCB4, 0x1DCBC)
        assert reg(UC_ARM_REG_R8) == state
        execute(guest, 0x1DD60, TRAP)
        assert (reg(UC_ARM_REG_R0), reg(UC_ARM_REG_R1), reg(UC_ARM_REG_R3), reg(UC_ARM_REG_R5)) == (
            HANDLE, 79, 0xFFFFFFFF, 0xFF0000)
        assert board.status == status
        guest.reg_write(UC_ARM_REG_SP, STACK)
        execute(guest, 0x1DDC8, TRAP)
        assert (reg(UC_ARM_REG_R0), reg(UC_ARM_REG_R1), reg(UC_ARM_REG_R3), reg(UC_ARM_REG_R5)) == (
            HANDLE, 153, 0, 0)
        assert board.enable == MASK
        # Start at the successful wait branch, without simulating a kernel return.
        guest.reg_write(UC_ARM_REG_SP, STACK)
        guest.reg_write(UC_ARM_REG_R8, 0)
        board.status |= flags
        # The no-event branch returns to a block previously translated through the wait.
        guest.ctl_flush_tb()
        execute(guest, 0x1DFE0, 0x1781EA0 if flags else 0x1DDC8)
        expected = [(0x21230, 0x70, status | MASK), (0x1DD68, 0x70, MASK),
                    (0x1DDD0, 0x74, MASK), (0x1DFE8, 0x74, 0), (0x1E040, 0x70, status | flags)]
        if flags:
            expected.append((0x1DFF4, 0x70, flags))
            # Skip the time query. Observe the arguments before entering the handler.
            execute(guest, 0x1E00C, 0x1D59C)
            assert (reg(UC_ARM_REG_R0), reg(UC_ARM_REG_R1), reg(UC_ARM_REG_R2)) == (0, state, status | flags)
        assert [(e["pc"], e["physical"] - PHYSICAL, e["sample"]) for e in events] == expected
        assert board.status == status and board.enable == 0 and board.observed is None
        guest.mem_unmap(PAGE, 4096)
        guest.ctl_flush_tb()
        cases += 1
    return cases


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    print("Checked", check(application(Path(sys.argv[1]))), "isolated power monitor cases.")
