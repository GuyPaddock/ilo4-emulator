"""Compare the native fan sleep request with the health scanner's timed receive.

The receive results are inputs. No elapsed time, scheduler or physical device
is emulated. The branches after each result execute in the stock HEALTH task.
"""

import sys
from pathlib import Path

from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R6,
    UC_ARM_REG_R7, UC_ARM_REG_R10,
)

from integration import execute, read, store
from report_task import HEALTH_BIAS, make_report_machine, substitute
from task_timeslice import LIBC_BIAS


def check_fan_sleep(image: bytes, seconds: int) -> tuple[int, int]:
    """Read the actual sleep argument after the fan worker converts its rate.

    Args:
        image: Digest-checked stock application ELF.
        seconds: Value supplied to the fan loop's sleep field.

    Returns:
        The two words at the native timed sleep interface.
    """
    cpu = make_report_machine(image)
    record = 0x195000
    cpu.reg_write(UC_ARM_REG_R6, record)
    store(cpu, record + 4, seconds, 4)
    execute(cpu, 0xE1544C - HEALTH_BIAS, 0x933380 + LIBC_BIAS)
    timer = cpu.reg_read(UC_ARM_REG_R0)
    words = (read(cpu, timer, 4), read(cpu, timer + 4, 4))
    if words != (seconds, 0):
        raise AssertionError(("fan sleep", seconds, words))
    print(f"fan sleep field={seconds} requested timer={words}")
    return words


def check_scan_routes(image: bytes, one_second: tuple[int, int], messages: tuple[int, ...]) -> None:
    """Reach the scan after a timeout, with and without prior messages.

    Args:
        image: Stock application with the native error-name table and receive loop.
        one_second: Timer words independently obtained from the fan sleep conversion.
        messages: Message codes delivered successfully before the receive times out.
    """
    cpu = make_report_machine(image)
    timeout = 209
    cpu.reg_write(UC_ARM_REG_R0, read(cpu, 0xE77498 - HEALTH_BIAS, 4))
    cpu.reg_write(UC_ARM_REG_R1, timeout)
    cpu.reg_write(UC_ARM_REG_LR, 0x50000)
    execute(cpu, 0x17A053C, 0x50000)
    label = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R0), 32)).split(b"\0", 1)[0]
    if label != b"OperationTimedOut":
        raise AssertionError(("timeout identification", label))
    worker = read(cpu, 0xDED0A4 - HEALTH_BIAS, 4)
    cpu.reg_write(UC_ARM_REG_R7, worker)
    cpu.reg_write(UC_ARM_REG_R10, 1)
    store(cpu, worker + 4, 4, 4)
    store(cpu, read(cpu, 0xDED194 - HEALTH_BIAS, 4), 1, 4)  # configured platform
    substitute(cpu, 0xDED270 - HEALTH_BIAS, 0)  # successful scan semaphore acquisition
    receive = 0xDED04C - HEALTH_BIAS
    loop = 0xDED004 - HEALTH_BIAS
    scan = 0xDED294 - HEALTH_BIAS
    expected_state = 4
    for message in (*messages, None):
        result = timeout if message is None else 0
        execute(cpu, loop, receive)
        transfer = cpu.reg_read(UC_ARM_REG_R1)
        timer = cpu.reg_read(UC_ARM_REG_R2)
        words = (read(cpu, timer, 4), read(cpu, timer + 4, 4))
        if words != one_second or read(cpu, transfer + 8, 4) != 4:
            raise AssertionError(("scan receive parameters", words, read(cpu, transfer + 8, 4)))
        # Successful receive delivers four bytes. Timeout delivers no message.
        if message is not None:
            store(cpu, read(cpu, transfer + 4, 4), message << 16, 4)
        if message == 2:
            expected_state = 5
        cpu.reg_write(UC_ARM_REG_R0, result)
        execute(cpu, receive + 4, scan if result == timeout else loop)
        if read(cpu, worker + 4, 4) != expected_state:
            raise AssertionError(("worker state after receive", result, message, read(cpu, worker + 4, 4)))
        action = "enter scan" if result == timeout else "renew receive"
        print(f"receive timer={words} result={result} message={message} "
              f"worker_state={expected_state} next={action}")


def main() -> None:
    """Compare both workers' wait parameters and distinguish message and timeout returns."""
    image = Path(sys.argv[1]).read_bytes()
    one_second = check_fan_sleep(image, 1)
    check_fan_sleep(image, 2)
    check_scan_routes(image, one_second, ())
    check_scan_routes(image, one_second, (0, 2))


if __name__ == "__main__":
    main()
