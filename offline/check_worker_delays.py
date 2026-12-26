"""HEALTH has several sleep callers per worker. Exercise their argument setup and
time conversion separately from the scheduled run, stopping before timer service.
"""

from pathlib import Path
import struct
import sys

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1

from check_health_route import application
from check_provider_i2c import execute, mapping
from thermal_workers import SLEEP_ENTRY, TIMER_CALL, observe_sleep


def observe_call(image: bytes, name: str, start: int, delay: int, expected: tuple[int, int]) -> None:
    """Check one native caller through the timer argument and the observer's record.

    Args:
        image: Digest-verified stock application.
        name: Worker assigned to this call site.
        start: Address of the instruction sequence preparing R0.
        delay: Expected microseconds at the sleep entry.
        expected: Expected whole seconds and unsigned binary fraction.
    """
    guest = mapping(image, 8)
    if start == 0x40564:
        # Execute the worker's R5 load separately to skip the unrelated logging call.
        execute(guest, 0x40548, 0x4054C)
    execute(guest, start, SLEEP_ENTRY)
    link = guest.reg_read(UC_ARM_REG_LR)
    assert link == start + (12 if start == 0x44AE0 else 8)
    assert guest.reg_read(UC_ARM_REG_R0) == delay

    # Only the observer sees this synthetic current task and isolated stack extent.
    kernel = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    task = 0x21000000
    kernel.mem_map(0x203B5000, 4096)
    kernel.mem_map(task, 4096)
    kernel.mem_write(0x203B5B4C, struct.pack("<I", task))
    kernel.mem_write(task + 0x1EC, struct.pack("<II", 0x1000000, 0x1004000))
    events: list[dict] = []
    observe_sleep(kernel, guest, 0, task, name, events, followup=delay < 1_000_000)
    execute(guest, SLEEP_ENTRY, TIMER_CALL, 3000)
    argument = guest.reg_read(UC_ARM_REG_R0)
    assert guest.reg_read(UC_ARM_REG_R1) == 0
    assert struct.unpack("<II", guest.mem_read(argument, 8)) == expected
    # Run the branch so the pre-instruction observer also sees the call.
    guest.emu_start(TIMER_CALL, 0, count=1)
    row, = events
    assert (row["name"], row["link"], row["delay_us"]) == (name, link, delay)
    assert (row["seconds"], row["fraction"], row["argument"]) == (*expected, argument)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    stock = application(Path(sys.argv[1]))
    observe_call(stock, "cpu", 0x40564, 1_000_000, (1, 0))
    observe_call(stock, "cpu", 0x40604, 50, (0, 214748))
    observe_call(stock, "DIMM temperature mon", 0x44AE0, 10_000_000, (10, 0))
    observe_call(stock, "DIMM temperature mon", 0x44AEC, 1000, (0, 4294967))
    print("Verified four isolated HEALTH sleep callers and their timer arguments.")
