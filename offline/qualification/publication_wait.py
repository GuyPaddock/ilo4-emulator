"""Run the stock publication-to-issue interval with each PWM diagnostic gate selected."""

import sys
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2
from unicorn.arm_const import UC_ARM_REG_R5, UC_ARM_REG_R7, UC_ARM_REG_SP

from arm_policy import build_program, run_events
from integration import CACHE, execute, read, store
from report_task import CHANNEL, HEALTH_BIAS, MESSAGE, REPLY, TABLE, VCOM_BIAS
from report_task import create_report_worker, initialize_output_tail, make_report_machine, start_report_service
from stock_tail import HISTORY


def check_publication(image: bytes, program: bytes, level: int, mask: int,
                      flag: int, placement: str) -> None:
    """Compare a stock or held issue with the fan worker's own earlier diagnostic.

    Args:
        image: Digest-checked stock application with HEALTH and its formatter.
        program: Standalone compiled hold policy for the separate event machine.
        level: Synthetic diagnostic level.
        mask: Synthetic channel-selection mask.
        flag: Synthetic diagnostic category flags.
        placement: Stock selection or modeled substitution at cache publication or register issue.
    """
    cpu = make_report_machine(image)
    start_report_service(cpu, create_report_worker(cpu, 0))
    service = cpu.context_save()
    service_stack = cpu.reg_read(UC_ARM_REG_SP)
    register = initialize_output_tail(cpu)
    cpu.mem_map(0x1F10000, 0x1000)  # stable clock used by the stock request handler
    store(cpu, 0xD63F4, TABLE, 4)
    store(cpu, TABLE + 0x1F50, 6, 2)
    store(cpu, TABLE + 12, CHANNEL, 4)
    masks = read(cpu, 0xE10240 - HEALTH_BIAS, 4)
    cpu.reg_write(UC_ARM_REG_R7, masks)
    store(cpu, masks, mask, 4)
    level_address = read(cpu, 0xE1070C - HEALTH_BIAS, 4)
    if read(cpu, level_address, 4) != 1:
        raise AssertionError("unexpected reference diagnostic initialization")
    store(cpu, level_address, level, 4)
    store(cpu, read(cpu, 0xE10710 - HEALTH_BIAS, 4), flag, 4)
    logger = read(cpu, 0xE77078 - HEALTH_BIAS, 4)
    store(cpu, logger, 105, 4)
    store(cpu, logger + 4, 106, 4)

    waits: list[tuple[int, int, int, int]] = []
    messages: list[str] = []
    writes: list[int] = []
    during_wait = None
    cache_was_logged = False
    logger_arguments: list[tuple[int, int]] = []

    def note_diagnostic_read(machine: Uc, pc: int, size: int, data: object) -> None:
        """Remember that this fan pass entered the actual stock diagnostic load."""
        nonlocal cache_was_logged
        cache_was_logged = True

    def record_kernel_call(machine: Uc, interrupt: int, data: object) -> None:
        """Model successful logging semaphore calls and observe the still-unissued register."""
        operation = machine.reg_read(UC_ARM_REG_R1)
        handle = machine.reg_read(UC_ARM_REG_R0)
        if interrupt != 2 or operation not in (153, 88) or handle not in (103, 106):
            raise AssertionError(("unexpected kernel call", interrupt, operation, handle,
                                  hex(machine.reg_read(UC_ARM_REG_PC))))
        waits.append((operation, handle, read(machine, CHANNEL + CACHE), read(machine, register)))
        machine.reg_write(UC_ARM_REG_R0, 0)

    def record_logger_arguments(machine: Uc, pc: int, size: int, data: object) -> None:
        """Observe the caller's arguments before the first manifest-dependent instruction."""
        logger_arguments.append((machine.reg_read(UC_ARM_REG_R1), machine.reg_read(UC_ARM_REG_R2)))
        if waits or writes or read(machine, register) != 93:
            raise AssertionError(("unexpected pre-logger action", waits, writes, read(machine, register)))

    def send_record(machine: Uc, pc: int, size: int, data: object) -> None:
        """Capture the bounded message built by stock before accepting it at the transport."""
        if machine.reg_read(UC_ARM_REG_R0) != 105:
            raise AssertionError("logging transport did not receive the fixture endpoint")
        payload = bytes(machine.mem_read(logger + 25, 128))
        messages.append(payload.split(b"\0", 1)[0].decode("ascii"))
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_PC, pc + 4)

    def record_write(machine: Uc, access: int, address: int, size: int,
                     value: int, data: object) -> None:
        """Count writes to the fan register, including repeated values."""
        writes.append(value)

    send = 0xE77120 - HEALTH_BIAS
    cpu.hook_add(UC_HOOK_INTR, record_kernel_call)
    diagnostic = 0xE1084C - HEALTH_BIAS
    cpu.hook_add(UC_HOOK_CODE, note_diagnostic_read, begin=diagnostic, end=diagnostic)
    logger_entry = 0xE77198 - HEALTH_BIAS
    cpu.hook_add(UC_HOOK_CODE, record_logger_arguments, begin=logger_entry, end=logger_entry)
    cpu.hook_add(UC_HOOK_CODE, send_record, begin=send, end=send)
    cpu.hook_add(UC_HOOK_MEM_WRITE, record_write, begin=register, end=register)
    should_log = level >= 3 and bool(mask & 8) and bool(flag & 0x400000)
    events = [("C", 0, 5000, 0), ("N", 4, 0, 93), ("N", 4, 1000, 86)]
    ordinary = ("N", 4, 6000, 84)
    published = run_events(program, [*events, ordinary])[-1] if placement == "early" else 84
    execute(cpu, 0xE107D8 - HEALTH_BIAS, 0xE107EC - HEALTH_BIAS)
    cpu.reg_write(UC_ARM_REG_R5, published)
    start = 0xE107EC - HEALTH_BIAS
    if should_log:
        # Run the fan's wait wrapper through its actual kernel instruction. The
        # fixture schedules the ready service before the fan resumes from its wait.
        execute(cpu, start, 0x1780A28)
        if waits != [(153, 106, published, 93)] or writes:
            raise AssertionError(("fan did not wait before issue", waits, writes))
        fan = cpu.context_save()
        cpu.context_restore(service)
        store(cpu, service_stack, 17, 4)
        store(cpu, service_stack + 12, 81, 4)
        cpu.reg_write(UC_ARM_REG_R0, 0)
        execute(cpu, 0x9B04F4 + VCOM_BIAS, 0x9B0578 + VCOM_BIAS)
        during_wait = read(cpu, REPLY + 7)
        if (read(cpu, MESSAGE + 16, 4), cpu.reg_read(UC_ARM_REG_SP),
                read(cpu, register), during_wait) != (0x44C, service_stack, 93, published):
            raise AssertionError(("incorrect report during fan wait", during_wait))
        cpu.context_restore(fan)
        if placement == "guarded":
            store(cpu, level_address, 1, 4)  # later settings no longer describe the earlier read
        start = 0x1780A28
    execute(cpu, start, 0xDFCD90 - HEALTH_BIAS)
    expected_waits = [(op, handle, published, 93) for op, handle in (
        (153, 106), (153, 103), (88, 103), (88, 106))] if should_log else []
    expected_messages = [f"PWM 3: speed: {published} \n"] if should_log else []
    if logger_arguments != ([(3, published)] if should_log else []):
        raise AssertionError(("pre-redirect channel and duty", logger_arguments, published))
    if waits != expected_waits or writes or messages != expected_messages or cache_was_logged != should_log:
        raise AssertionError(("pre-issue observations", waits, messages, writes))
    excluded = placement == "guarded" and cache_was_logged
    events.append(("E", 4, 6000, 84) if excluded else ordinary)
    selected = 84 if placement == "stock" else run_events(program, events)[-1]
    if placement in ("issue", "guarded") and selected != 84:
        store(cpu, CHANNEL + CACHE, selected)
        cpu.reg_write(UC_ARM_REG_R2, selected)
    execute(cpu, 0xDFCD90 - HEALTH_BIAS, 0xE10940 - HEALTH_BIAS)
    if (writes, read(cpu, HISTORY, 4), read(cpu, CHANNEL + CACHE)) != ([selected], 84, selected):
        raise AssertionError(("command after logging", writes))
    following: list[int] = []
    if placement == "guarded":
        store(cpu, level_address, 1, 4)
        for tick, request in ((6500, 83), (7000, 150)):
            events.append(("N", 4, tick, request))
            duty = run_events(program, events)[-1]
            cpu.reg_write(UC_ARM_REG_R5, request)
            execute(cpu, 0xE107D8 - HEALTH_BIAS, 0xDFCD90 - HEALTH_BIAS)
            if duty != request:
                store(cpu, CHANNEL + CACHE, duty)
                cpu.reg_write(UC_ARM_REG_R2, duty)
            execute(cpu, 0xDFCD90 - HEALTH_BIAS, 0xE10940 - HEALTH_BIAS)
            if (writes[-1], read(cpu, CHANNEL + CACHE), read(cpu, HISTORY, 4)) != (duty, duty, request):
                raise AssertionError(("ordinary handover", writes, request))
            following.append(duty)
        expected_duties = [84, 83, 150] if should_log else [86, 86, 150]
        if writes != expected_duties:
            raise AssertionError(("old hold survived or eligible hold lost", writes))
    print(f"level={level} fan-mask={mask:#x} category={flag:#x} {placement} "
          f"wait/release={[(op, handle) for op, handle, _, _ in waits]} "
          f"logger_arguments={logger_arguments} report_during_wait={during_wait} "
          f"diagnostic={messages!r} history=84 issue={selected} "
          f"following={following}")


def main() -> None:
    """Remove each diagnostic gate in turn and compare the two successful output cases."""
    image = Path(sys.argv[1]).read_bytes()
    with tempfile.TemporaryDirectory() as directory:
        program = build_program(Path(directory))
        for level, mask, flag in ((1, 0, 0), (2, 8, 0x400000), (3, 4, 0x400000),
                                  (3, 8, 0), (3, 8, 0x400000)):
            for placement in ("stock", "issue", "early", "guarded"):
                check_publication(image, program, level, mask, flag, placement)


if __name__ == "__main__":
    main()
