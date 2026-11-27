"""Follow the stock task time slice from the HEALTH creator to its three workers."""

import sys
from pathlib import Path
from collections.abc import Callable

from unicorn import UC_HOOK_CODE, UC_HOOK_INTR, Uc
from unicorn.arm_const import (
    UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5,
    UC_ARM_REG_SP,
)

from health_objects import HealthObjects
from integration import execute, read, store
from report_task import HEALTH_BIAS, make_report_machine, substitute


LIBC_BIAS = 0x17A0000 - 0x92E000
CREATOR = 101
CHILD = 102


def check_worker(image: bytes, selector: int, start: int, priority: int,
                 timer: tuple[int, int], *,
                 objects: HealthObjects | None = None,
                 on_machine: Callable[[Uc], None] | None = None,
                 on_child: Callable[[Uc, int, int], None] | None = None) -> None:
    """Vary the synthetic creator's timer and inspect the worker's actual kernel request.

    Args:
        image: Stock CP046020 reference application.
        selector: Active HEALTH task-creation API, zero or one.
        start: Creation site in the reference HEALTH disassembly.
        priority: Expected native scheduling argument for this worker.
        objects: Optional persistent partition object namespace.
        on_machine: Optional observer installed before the constructor runs.
        on_child: Optional consumer of the guest-produced entry and initial SP.
        timer: Two opaque words supplied by the kernel model to the creator's timer read.
    """
    creator = objects.current if objects else CREATOR
    child = CHILD
    cpu = make_report_machine(image)
    new_context = cpu.context_save()
    if on_machine is not None:
        on_machine(cpu)
    cpu.reg_write(UC_ARM_REG_R4, 0x195000)
    store(cpu, 0x1950E4, creator, 4)
    store(cpu, 0x17D81DC, selector, 4)
    cpu.reg_write(UC_ARM_REG_R5, 0xB40A8)
    observed: list[tuple[int, ...]] = []
    fan_stack_requests: list[int] = []

    def record_stack_size(machine: Uc, pc: int, size: int, data: object) -> None:
        """Record the fan allocator's size argument before the fixture supplies storage."""
        fan_stack_requests.append(machine.reg_read(UC_ARM_REG_R0))

    if start == 0xE1AFE4:
        allocator = (0x933B68 if selector else 0x933508) + LIBC_BIAS
        cpu.hook_add(UC_HOOK_CODE, record_stack_size, begin=allocator, end=allocator)
    # Supply heap storage, an empty creator name, and successful unrelated libc
    # setup. Both constructors still execute their timer reads and child setters.
    for site, result in ((0x933508, 0x190000), (0x933528, 0), (0x933ADC, 0),
                         (0x9335A8, 0), (0x933B44, 0), (0x9335D4, 0), (0x933BB0, 0),
                         (0x9335B4, 0), (0x933B90, 0), (0x9335E4, 1), (0x933BC0, 1), (0x9341AC, 0),
                         (0x9341D8, 0), (0x9341F8, 0)):
        substitute(cpu, site + LIBC_BIAS, result)

    def provide_stack(machine: Uc, pc: int, size: int, data: object) -> None:
        """Return fixture storage after the stock allocator published its rounded page count."""
        frame = machine.reg_read(UC_ARM_REG_SP)
        store(machine, read(machine, frame + 0x24, 4), 0x190000, 4)
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_PC, 0x933930 + LIBC_BIAS)

    store(cpu, read(cpu, 0x933E68 + LIBC_BIAS, 4), 12, 4)
    store(cpu, read(cpu, 0x933E6C + LIBC_BIAS, 4), 4096, 4)

    def model_kernel(machine: Uc, interrupt: int, data: object) -> None:
        """Return creator timer and child handles, retaining the exact priority and timer requests."""
        nonlocal child
        op = machine.reg_read(UC_ARM_REG_R1)
        task = machine.reg_read(UC_ARM_REG_R0)
        args = machine.reg_read(UC_ARM_REG_R3)
        if interrupt != 2:
            raise AssertionError(("unexpected exception", interrupt))
        if op == 45:
            observed.append((op, task, read(machine, args, 4)))
            for index, word in enumerate(timer):
                store(machine, args + 4 * index, word, 4)
        elif op == 24:
            child, companion = objects.create_child() if objects else (CHILD, CHILD + 1)
            machine.reg_write(UC_ARM_REG_R3, child)
            machine.reg_write(UC_ARM_REG_R5, companion)
        elif op == 33:
            if objects:
                objects.tasks[task].priority = args
            observed.append((op, task, args))
        elif op == 46:
            observed.append((op, task, read(machine, args + 12, 4),
                             read(machine, args, 4), read(machine, args + 4, 4)))
        else:
            raise AssertionError(("unexpected kernel service", op, hex(machine.reg_read(UC_ARM_REG_PC))))
        machine.reg_write(UC_ARM_REG_R0, 0)

    kernel_hook = cpu.hook_add(UC_HOOK_INTR, model_kernel)
    cpu.hook_add(UC_HOOK_CODE, provide_stack, begin=0x9337EC + LIBC_BIAS, end=0x9337EC + LIBC_BIAS)
    execute(cpu, start - HEALTH_BIAS, 0x934244 + LIBC_BIAS, instruction_limit=100000)
    expected = [(45, creator, 0), (33, child, priority), (46, child, 0, *timer)]
    if observed != expected:
        raise AssertionError(("task timer or priority differed", observed, expected))
    if start == 0xE1AFE4 and fan_stack_requests != [8192 if selector else 8508]:
        raise AssertionError(("unexpected fan stack allocation request", selector, fan_stack_requests))
    if start == 0xE1AFE4:
        execute(cpu, 0x934244 + LIBC_BIAS, 0x9343F4 + LIBC_BIAS, instruction_limit=100000)
        lower = cpu.reg_read(UC_ARM_REG_R1)
        upper = cpu.reg_read(UC_ARM_REG_R2)
        assert cpu.reg_read(UC_ARM_REG_R0) == child
        for site in (0x9343F4, 0x9343F8, 0x931DB0, 0x931DB4):
            substitute(cpu, site + LIBC_BIAS, 0)
        execute(cpu, 0x9343F4 + LIBC_BIAS, 0x931E14 + LIBC_BIAS)
        context = cpu.reg_read(UC_ARM_REG_R1)
        entry = read(cpu, context + 24, 4)
        initial_sp = read(cpu, context + 40, 4)
        expected_size = 7876 if selector else 8192
        assert lower == 0x190000 and upper - lower == expected_size
        assert entry == 0xE150D0 - HEALTH_BIAS and initial_sp == upper & ~7
        assert cpu.reg_read(UC_ARM_REG_R0) == child
        if on_child is not None:
            cpu.hook_del(kernel_hook)
            cpu.context_restore(new_context)
            if objects:
                objects.dispatch(child, entry, initial_sp)
            on_child(cpu, entry, initial_sp)
        print(f"fan child context: entry={entry:#x}, stack bounds={lower:#x}..{upper:#x} exclusive, "
              f"initial SP={initial_sp:#x}, {initial_sp - lower} bytes above base")
    print(f"creation={start:#x} selector={selector} priority={priority} "
          f"timer_index=0 creator_words={timer} child_words={observed[-1][-2:]}")


def main() -> None:
    """Compare successful timer inheritance on both HEALTH creation paths and two input values."""
    image = Path(sys.argv[1]).read_bytes()
    for selector in (0, 1):
        for start, priority in ((0xE1AFE4, 127), (0xDF17B0, 127), (0xDF14BC, 133), (0xDF1884, 133)):
            for timer in ((0, 23000), (1, 17)):
                check_worker(image, selector, start, priority, timer)


if __name__ == "__main__":
    main()
