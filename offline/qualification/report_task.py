"""Identify the worker that handles the stock fan-duty report in an offline ARM machine."""

import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
    UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP,
)

from integration import CACHE, execute, read, store
from stock_tail import HISTORY, IMAGE_HASH


# Relocate disassembler labels into the HEALTH process's own address space.
HEALTH_BIAS = 0xDEC000 - 0x10000
VCOM_BIAS = 0x1880000 - 0x9AF000
STACK_TOP = 0x210000
SERVICE, MESSAGE, REQUEST, REPLY = 0x180000, 0x181000, 0x182000, 0x183000
TABLE, CHANNEL = 0x184000, 0x187000
TASK_REGISTERS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)


@dataclass(frozen=True)
class ReportSchedule:
    """Select a modeled cache order and where a ready reporter gets the CPU."""

    label: str
    selected: int
    publish_before_issue: bool
    report_before_issue: bool
    expected_at_report: tuple[int, int]  # register, cache


SCHEDULES = (
    ReportSchedule("stock-before", 84, False, True, (93, 84)),
    ReportSchedule("stock-after", 84, False, False, (84, 84)),
    ReportSchedule("publish-after/reader-after-issue", 86, False, False, (86, 84)),
    ReportSchedule("publish-before/reader-before-issue", 86, True, True, (93, 86)),
    ReportSchedule("publish-before/reader-after-issue", 86, True, False, (86, 86)),
)


def initialize_output_tail(cpu: Uc) -> int:
    """Set up fan 4's native descriptor, prior command and emulated register window."""
    cpu.mem_map(0x1F00000, 0x1000)  # simulated byte registers, with the stock base table
    register = read(cpu, 0xB498C + 20 * 4, 4) + 19
    cpu.mem_write(CHANNEL + 0x30, bytes.fromhex("00000c14000013000000000000000000"))
    store(cpu, register, 93)
    store(cpu, 0xC0A7C, 1, 4)
    cpu.reg_write(UC_ARM_REG_SP, 0x200000)
    cpu.reg_write(UC_ARM_REG_R6, 3)
    cpu.reg_write(UC_ARM_REG_R5, 84)
    return register


def prepare_fan_command(cpu: Uc, selected: int) -> int:
    """Run the fan output tail on its own stack to its final register instruction."""
    register = initialize_output_tail(cpu)
    execute(cpu, 0xE107D8 - HEALTH_BIAS, 0xDFCD90 - HEALTH_BIAS)
    if (read(cpu, CHANNEL + CACHE), cpu.reg_read(UC_ARM_REG_R2)) != (84, 84):
        raise AssertionError("unexpected stock publication before issue")
    cpu.reg_write(UC_ARM_REG_R2, selected)  # isolated output of the earlier policy replay
    return register


def make_report_machine(image: bytes) -> Uc:
    """Load HEALTH, libc, INTEGRITY wrappers and reporting code at their process addresses."""
    if hashlib.sha256(image).hexdigest() != IMAGE_HASH:
        raise ValueError("unsupported reference ELF")
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0x10000, 0x210000)
    cpu.mem_write(0x10000, image[0x3791FC:0x426144])
    cpu.mem_write(0xC0000, image[0x426144:0x426144 + 0x2E8C])
    cpu.mem_map(0x1780000, 0x5000)
    cpu.mem_map(0x17A0000, 0x34000)  # HEALTH mapping of libc text
    cpu.mem_write(0x17A0000, image[0x40170:0x40170 + 0x33B84])
    cpu.mem_map(0x17D4000, 0x1000)
    cpu.mem_write(0x17D4000, image[0x428FE4:0x428FE4 + 0x7FC])
    cpu.mem_map(0x17D8000, 0x1000)  # startup API selector
    cpu.mem_map(0x1880000, 0x7000)
    cpu.mem_write(0x1780000, image[0x3B970:0x3B970 + 0x47EC])
    cpu.mem_write(0x1880000, image[0xB3590:0xB3590 + 0x6C18])
    cpu.reg_write(UC_ARM_REG_SP, STACK_TOP)
    return cpu


def create_report_worker(cpu: Uc, selector: int) -> int:
    """Check worker creation arguments and return the parent PC after child creation."""
    store(cpu, 0x17D81DC, selector, 4)
    create = (0x25814D8, 0x2581C90)[selector] - HEALTH_BIAS
    for start, name, priority, entry, stack in (
        (0xE1AFE4, "fan", 127, 0x390D0, 8192),
        (0xDF17B0, "health", 127, 0x10FE4, 16384),
        (0xDF14BC, "health_service", 133, 0x29214, 12288),
        (0xDF1884, "health_service", 133, 0x29214, 12288),
    ):
        cpu.reg_write(UC_ARM_REG_R5, 0xB40A8)  # scan task name from outer initializer
        execute(cpu, start - HEALTH_BIAS, create)
        name_address = read(cpu, STACK_TOP, 4)
        observed = bytes(cpu.mem_read(name_address, len(name) + 1))
        args = tuple(cpu.reg_read(reg) for reg in TASK_REGISTERS)
        if observed != name.encode() + b"\0" or args != (priority, entry, 0, stack):
            raise AssertionError((name, observed, args))
    parent_entry = cpu.reg_read(UC_ARM_REG_R1)
    execute(cpu, parent_entry, create)
    child_name = read(cpu, cpu.reg_read(UC_ARM_REG_SP), 4)
    if (bytes(cpu.mem_read(child_name, 14)), cpu.reg_read(UC_ARM_REG_R0),
            cpu.reg_read(UC_ARM_REG_R1)) != (b"health_vc_mon\0", 127, 0x28A60):
        raise AssertionError("unexpected child worker")

    return cpu.reg_read(UC_ARM_REG_LR)


def substitute(cpu: Uc, pc: int, value: int) -> None:
    """Supply a platform or transport result at its call instruction."""
    def return_value(machine: Uc, address: int, size: int, data: object) -> None:
        """Return to the next instruction without invoking the platform service."""
        machine.reg_write(UC_ARM_REG_R0, value)
        machine.reg_write(UC_ARM_REG_PC, address + 4)

    cpu.hook_add(UC_HOOK_CODE, return_value, begin=pc, end=pc)


def start_report_service(cpu: Uc, child_return: int) -> None:
    """Execute the stock service registration and stop at its first event wait."""
    # Return success from child creation/start on the parent stack. No child executes.
    cpu.reg_write(UC_ARM_REG_R0, 0)
    substitute(cpu, 0xE05434 - HEALTH_BIAS, 0)
    execute(cpu, child_return, 0x9B0164 + VCOM_BIAS)
    service_name = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R0), 7))
    if service_name != b"HEALTH\0":
        raise AssertionError(service_name)

    # Supply storage, a successful registration and a ready transport. The original
    # instructions store the callback, enter the service loop and invoke the handler.
    for call, result in (
        (0x9B0188, SERVICE), (0x9B01C8, 0), (0x9B01EC, MESSAGE),
        (0x9B022C, 1),  # optional secondary queue unavailable
        (0x9AF614, 0), (0x9AF634, 0), (0x9AF640, 0),
        (0x9B04A8, MESSAGE), (0x9B04CC, 0),
    ):
        substitute(cpu, call + VCOM_BIAS, result)
    store(cpu, MESSAGE + 4, 17, 4)
    store(cpu, MESSAGE + 12, 0x44C, 4)
    store(cpu, MESSAGE + 24, REQUEST, 4)
    store(cpu, MESSAGE + 28, REPLY, 4)
    store(cpu, REQUEST, 11, 4)
    store(cpu, 0xD63F4, TABLE, 4)
    store(cpu, TABLE + 0x1F50, 6, 2)
    store(cpu, TABLE + 12, CHANNEL, 4)
    store(cpu, 0xC2E94, 103, 4)
    store(cpu, 0x14DD8C, 1, 4)  # platform options already initialized
    cpu.mem_write(REPLY, b"\xA5" * 0x44C)
    execute(cpu, 0x9B0164 + VCOM_BIAS, 0x9B04F0 + VCOM_BIAS)


def check_report_task(image: bytes, selector: int, schedule: ReportSchedule) -> None:
    """Run the stock reporter between observable steps of the fan output worker."""
    cpu = make_report_machine(image)
    child_return = create_report_worker(cpu, selector)
    start_report_service(cpu, child_return)
    event_stack = cpu.reg_read(UC_ARM_REG_SP)
    service_context = cpu.context_save()
    selected = schedule.selected
    register = prepare_fan_command(cpu, selected)
    if schedule.publish_before_issue:
        store(cpu, CHANNEL + CACHE, selected)
    issue, resume = 0xDFCD90 - HEALTH_BIAS, 0xDFCD94 - HEALTH_BIAS
    if not schedule.report_before_issue:
        execute(cpu, issue, resume)
    fan_context = cpu.context_save()
    cpu.context_restore(service_context)
    store(cpu, event_stack, 17, 4)
    store(cpu, event_stack + 12, 81, 4)
    cpu.reg_write(UC_ARM_REG_R0, 0)
    execute(cpu, 0x9B04F4 + VCOM_BIAS, 0xE04C28 - HEALTH_BIAS)
    report_stack = cpu.reg_read(UC_ARM_REG_SP)
    if not STACK_TOP - 12288 < report_stack < event_stack < STACK_TOP:
        raise AssertionError(("parent stack bounds", event_stack, report_stack))
    if tuple(cpu.reg_read(reg) for reg in TASK_REGISTERS[:3]) != (REQUEST, REPLY, report_stack):
        raise AssertionError("unexpected handler arguments")
    if cpu.reg_read(UC_ARM_REG_LR) != 0x9B0474 + VCOM_BIAS:
        raise AssertionError("handler did not enter from the service dispatcher")

    for call in (0xE04CC0, 0xE04974, 0xE049EC, 0xE050F4, 0xE04D00, 0xE050F0):
        substitute(cpu, call - HEALTH_BIAS, 0)  # time and trace output
    operations: list[tuple[int, int]] = []

    def semaphore_result(machine: Uc, pc: int, size: int, data: object) -> None:
        """Record successful uncontended wait and release on the report task."""
        operations.append((pc + HEALTH_BIAS, machine.reg_read(UC_ARM_REG_R0)))
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_PC, pc + 4)

    for call in (0xE04CE0, 0xE050D8):
        cpu.hook_add(UC_HOOK_CODE, semaphore_result, begin=call - HEALTH_BIAS, end=call - HEALTH_BIAS)
    execute(cpu, 0xE04C28 - HEALTH_BIAS, 0x9B0578 + VCOM_BIAS)
    at_report = read(cpu, register), read(cpu, REPLY + 7)
    if at_report != schedule.expected_at_report:
        raise AssertionError((schedule.label, at_report))
    expected = bytearray(b"\xA5" * 0x44C)
    expected[4:68] = bytes(64)
    expected[7] = at_report[1]
    if cpu.mem_read(REPLY, len(expected)) != expected or read(cpu, MESSAGE + 16, 4) != len(expected):
        raise AssertionError("report bytes or returned length differ")
    if operations != [(0xE04CE0, 103), (0xE050D8, 103)] or cpu.reg_read(UC_ARM_REG_SP) != event_stack:
        raise AssertionError(("report did not return on the calling task", operations))
    cpu.context_restore(fan_context)
    if schedule.report_before_issue:
        execute(cpu, issue, resume)
    if selected != 84 and not schedule.publish_before_issue:
        store(cpu, CHANNEL + CACHE, selected)
    execute(cpu, resume, 0xE10940 - HEALTH_BIAS)
    completed = read(cpu, register), read(cpu, CHANNEL + CACHE), read(cpu, HISTORY, 4)
    if completed != (selected, selected, 84):
        raise AssertionError("reader changed the completed fan pass")
    print(f"selector={selector} fan=127 scan=127 health_service=133 child=127 "
          f"schedule={schedule.label} register/report={at_report} final_issue/cache={selected}/{selected} "
          f"reply_length={len(expected)} parent_stack_round_trip=yes")


if __name__ == "__main__":
    reference = Path(sys.argv[1]).read_bytes()
    for api_selector in (0, 1):
        for report_schedule in SCHEDULES:
            check_report_task(reference, api_selector, report_schedule)
