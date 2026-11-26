"""Exercise fan-task dispatch and the health worker's outer semaphore calls offline."""

import sys
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_INTR, Uc
from unicorn.arm_const import (
    UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP,
)

from fault_reactions import make_reaction_fixture
from integration import CACHE, CHANNEL, FLAGS, HISTORY, REGISTER, FanHold, execute, read, store
from stock_tail import HEALTH_RUNTIME_TEXT


def read_fan_report(cpu: Uc, expected: int) -> int:
    """Run the stock HEALTH request and verify its complete fan-duty payload."""
    context = cpu.context_save()
    request, reply = 0x27000, 0x28000
    cpu.reg_write(UC_ARM_REG_SP, 0x90000)
    cpu.reg_write(UC_ARM_REG_R5, request)
    cpu.reg_write(UC_ARM_REG_R6, reply)
    store(cpu, request, 11, 4)
    cpu.mem_write(reply, bytes([0xA5]) * 72)
    execute(cpu, 0xE04CD0, 0xE050DC)
    payload = bytearray(64)
    payload[3] = expected
    guard = bytes([0xA5]) * 4
    packet = cpu.mem_read(reply, 72)
    if packet != guard + payload + guard:
        raise AssertionError(("unexpected report bytes", packet.hex()))
    cpu.context_restore(context)
    return packet[7]


def check_task_dispatch(image: bytes, mode: int, report_held: bool | None = None,
                        outcome: str = "success") -> None:
    """Run the stock fan task with a health scan scheduled inside its outer wait.

    Args:
        image: Stock reference ELF checked by the common ARM fixture.
        mode: Synthetic fan mode, idle, full automatic or output-only.
        report_held: For an automatic pass, interpose a stock report before issue.
            True models a pending hold, False leaves the stock selection intact.
        outcome: Successful dispatch, late skip, rejected subtype, or an
            unhandled descriptor class that takes the dispatcher's default return.
    """
    run = make_reaction_fixture(image, False)
    cpu = run.cpu
    cpu.mem_map(0x1F00000, 0x1000)  # synthetic output-stage register page
    fan_handle, health_handle = 101, 102
    store(cpu, 0xC8A6C, fan_handle, 4)
    store(cpu, 0xC2EAC, health_handle, 4)
    report_handle = 103
    store(cpu, 0xC2E94, report_handle, 4)
    store(cpu, 0xC0A7C, mode, 4)
    store(cpu, CHANNEL + 4, 0x80, 2)
    store(cpu, CHANNEL + 0x6B, 119)
    store(cpu, read(cpu, 0xDEC348, 4) + 4, 6, 4)
    owners: set[int] = set()
    operations: list[tuple[str, int]] = []
    dispatch_results: list[int] = []

    def observe_dispatch_return(machine: Uc, pc: int, size: int, data: object) -> None:
        """Capture the access result independently of cache and register stores."""
        dispatch_results.append(read(machine, machine.reg_read(UC_ARM_REG_SP) + 16, 4))

    def model_semaphore(machine: Uc, interrupt: int, data: object) -> None:
        """Supply successful kernel results for three distinct synthetic semaphores."""
        handle = machine.reg_read(UC_ARM_REG_R0)
        operation = machine.reg_read(UC_ARM_REG_R1)
        offset = machine.reg_read(UC_ARM_REG_PC) - HEALTH_RUNTIME_TEXT
        if interrupt != 2 or handle not in (fan_handle, health_handle, report_handle):
            raise AssertionError((interrupt, handle))
        if (offset, operation) == (0xA28, 153):
            if handle in owners:
                raise AssertionError(("unexpected contention", handle))
            owners.add(handle)
            operations.append(("wait", handle))
        elif (offset, operation) == (0xA0C, 88):
            owners.remove(handle)
            operations.append(("release", handle))
        else:
            raise AssertionError((offset, operation))
        machine.reg_write(UC_ARM_REG_R0, 0)

    def skip_notification(machine: Uc, pc: int, size: int, data: object) -> None:
        """Suppress only unrelated notifications and trace output."""
        machine.reg_write(UC_ARM_REG_R0, int(pc == 0xE10950))
        machine.reg_write(UC_ARM_REG_PC, pc + 4)

    cpu.hook_add(UC_HOOK_INTR, model_semaphore)
    cpu.hook_add(UC_HOOK_CODE, observe_dispatch_return, begin=0xE1090C, end=0xE1090C)
    for pc in (0xDED290, 0xE10950, 0xE04D00):
        cpu.hook_add(UC_HOOK_CODE, skip_notification, begin=pc, end=pc)
    pause = 0xE15118 if mode == 0 else 0xE107EC
    execute(cpu, 0xE150D0, pause)
    fan_context = cpu.context_save()
    cpu.reg_write(UC_ARM_REG_SP, 0x90000)
    execute(cpu, 0xDED260, 0xDED2A4)
    cpu.context_restore(fan_context)
    expected_ops = [("wait", fan_handle), ("wait", health_handle),
                    ("release", health_handle)]
    if report_held is not None:
        if mode != 1 or cpu.reg_read(UC_ARM_REG_R5) != 87:
            raise AssertionError("expected ordinary stock selection of 87")
        if report_held:
            policy = FanHold(5)
            policy.update(4, 0, 93)
            cpu.reg_write(UC_ARM_REG_R5, policy.update(4, 1, 87))
        if outcome == "success":
            execute(cpu, pause, 0xDFCD90)
            pause = 0xDFCD90
            reported = read_fan_report(cpu, 93 if report_held else 87)
            if (read(cpu, REGISTER), run.writes, owners) != (42, [], {fan_handle}):
                raise AssertionError(("report before issue", reported, run.writes, owners))
            expected_ops.extend([("wait", report_handle), ("release", report_handle)])
            print(f"reader with fan held: hold={report_held} reply={reported} register=42")
        elif outcome == "skip":
            store(cpu, CHANNEL + FLAGS, read(cpu, CHANNEL + FLAGS, 2) | 0x800, 2)
            store(cpu, 0xC0A7C, 0, 4)
        elif outcome == "rejected":
            store(cpu, CHANNEL + 0x33, 0)
        elif outcome == "unhandled":
            store(cpu, CHANNEL + 0x32, 0)
        else:
            raise ValueError(outcome)
    execute(cpu, pause, 0xE1544C)
    expected_ops.append(("release", fan_handle))
    if report_held is not None:
        if owners:
            raise AssertionError(("fan pass still owns a semaphore", owners))
        reported = read_fan_report(cpu, 93 if report_held else 87)
        expected_ops.extend([("wait", report_handle), ("release", report_handle)])
        observed = (read(cpu, HISTORY, 4), reported, read(cpu, REGISTER), read(cpu, CHANNEL + 0x5A))
        expected_register = reported if outcome == "success" else 42
        if observed != (87, reported, expected_register, 8 if outcome == "rejected" else 0):
            raise AssertionError((outcome, observed))
        expected_results = {"success": [0], "skip": [], "rejected": [1], "unhandled": [0]}
        if dispatch_results != expected_results[outcome]:
            raise AssertionError((outcome, dispatch_results))
        print(f"reader after release: outcome={outcome} hold={report_held} "
              f"history/reply/register/status={observed} access={dispatch_results}")
    if owners or operations != expected_ops or 0xDEC670 not in run.blocks:
        raise AssertionError(operations)
    expected_writes = {0: [], 1: [93 if report_held else 87], 3: [119]}[mode]
    if outcome != "success":
        expected_writes = []
    thermal_stages = {0xE12C5C, 0xE12304, 0xE1123C}
    reached = run.blocks.intersection(thermal_stages)
    if run.writes != expected_writes or reached != (thermal_stages if mode == 1 else set()):
        raise AssertionError((run.writes, reached))
    print(f"fan mode={mode} operations={operations} stores={run.writes} "
          f"cache/register={(read(cpu, CHANNEL + CACHE), read(cpu, REGISTER))}")


def main() -> None:
    """Exercise idle, automatic and output-only iterations on synthetic records."""
    image = Path(sys.argv[1]).read_bytes()
    for mode in (0, 1, 3):
        check_task_dispatch(image, mode)
    for outcome in ("success", "skip", "rejected", "unhandled"):
        for held in (False, True):
            check_task_dispatch(image, 1, held, outcome)


if __name__ == "__main__":
    main()
