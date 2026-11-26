"""Compare issue-time fan duty and native HEALTH reports in two offline ARM machines."""

import re
import sys
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R2,
    UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R12, UC_ARM_REG_SP,
)

from arm_policy import build_program, run_events
from integration import CACHE, CHANNEL, FLAGS, GROUP, HISTORY, REGISTER, TABLE, OutputPasses
from integration import execute, read, set_manual_duty, store


# Milliseconds, ordinary request, dispatch outcome, expected rear duty on issue.
PASSES = (
    (0, 93, "issue", 93), (1000, 86, "issue", 93), (6000, 84, "issue", 86),
    (11000, 84, "issue", 84), (11001, 150, "issue", 150),
    (12000, 80, "reject", None), (12001, 78, "issue", 78),
    (13000, 70, "noop", None), (13001, 72, "issue", 72),
    (14000, 68, "skip", None), (14001, 69, "issue", 69),
)


def read_report(cpu: Uc, fan: int) -> int:
    """Run the stock report body on a separate stack and return this fan's byte."""
    context = cpu.context_save()
    reply = 0x28000
    cpu.mem_write(reply, b"\xa5" * 72)
    cpu.reg_write(UC_ARM_REG_R0, reply)
    cpu.reg_write(UC_ARM_REG_LR, 0x50000)
    cpu.reg_write(UC_ARM_REG_SP, 0x90000)
    execute(cpu, 0xE0441C, 0x50000)
    cpu.context_restore(context)
    packet = cpu.mem_read(reply, 72)
    duty = packet[3 + fan]
    expected = bytearray(b"\xa5" * 4 + bytes(64) + b"\xa5" * 4)
    expected[3 + fan] = duty
    if packet != expected:
        raise AssertionError(("unrelated report data changed", fan, packet.hex()))
    return duty


def check_timeline(image: bytes, program: bytes, fan: int, descriptor: bytes, duration: int) -> None:
    """Compare native history, reports, issued bytes and failure handling across passes.

    The stock machine decides whether a register store is reached. The separate
    policy machine replays the observed event prefix to each decision. Only
    after an emulated store does the model publish a differing duty.
    """
    events: list[tuple[str, int, int, int]] = [("C", 0, duration, 0)]
    fixture = OutputPasses(image, False)
    cpu = fixture.cpu
    store(cpu, TABLE + 3 * 4, 0, 4)
    store(cpu, TABLE + (fan - 1) * 4, CHANNEL, 4)
    history = HISTORY + (fan - 4) * 4
    register = REGISTER + fan - 4
    store(cpu, register, 42)
    writes: list[tuple[int, int]] = []

    def record_issue(machine: Uc, access: int, address: int, size: int,
                     value: int, data: object) -> None:
        """Count all stores to the six synthetic register bytes, including repeats."""
        writes.append((address, value))

    def stop_before_issue(machine: Uc, address: int, size: int, data: object) -> None:
        """Return control to the observer before the native register store executes."""
        machine.emu_stop()

    cpu.hook_add(UC_HOOK_MEM_WRITE, record_issue, begin=REGISTER - 3, end=REGISTER + 2)
    previous = 42
    status = 0
    for tick, request, outcome, rear_expected in PASSES:
        between = None
        writes.clear()
        cpu.mem_write(CHANNEL + 0x30, descriptor)
        store(cpu, 0xC0A7C, 1, 4)
        store(cpu, CHANNEL + FLAGS, 0, 2)
        store(cpu, CHANNEL + GROUP, request)
        cpu.reg_write(UC_ARM_REG_R6, fan - 1)
        execute(cpu, 0xE10004, 0xE107F0)
        early = read_report(cpu, fan)
        if (early, read(cpu, history, 4), read(cpu, register)) != (request, request, previous):
            raise AssertionError(("native publication", fan, tick, early))
        if outcome == "skip":
            store(cpu, CHANNEL + FLAGS, 0x800, 2)
            store(cpu, 0xC0A7C, 0, 4)
        elif outcome == "reject":
            store(cpu, CHANNEL + 0x33, 0)
        elif outcome == "noop":
            store(cpu, CHANNEL + 0x32, 0)
        result_slot = cpu.reg_read(UC_ARM_REG_SP) + 16
        store(cpu, result_slot, 0xBAD, 4)
        stop = cpu.hook_add(UC_HOOK_CODE, stop_before_issue, begin=0xDFCD90, end=0xDFCD90)
        cpu.ctl_flush_tb()
        cpu.emu_start(0xE107F0, 0xE10940, count=10000)
        cpu.hook_del(stop)
        boundary = cpu.reg_read(UC_ARM_REG_PC)
        if boundary == 0xDFCD90:
            address = cpu.reg_read(UC_ARM_REG_R3) + cpu.reg_read(UC_ARM_REG_R12)
            if (address, cpu.reg_read(UC_ARM_REG_R2)) != (register, request):
                raise AssertionError(("unexpected encoded command", address, fan, tick))
            issue_event = ("N", fan, tick, cpu.reg_read(UC_ARM_REG_R2))
            selected = run_events(program, [*events, issue_event])[-1]
            if selected != request:
                cpu.reg_write(UC_ARM_REG_R2, selected)
            execute(cpu, boundary, 0xDFCD94)
            between = read_report(cpu, fan)
            if (between, read(cpu, register), writes) != (request, selected, [(register, selected)]):
                raise AssertionError(("issue before cache update", fan, tick, between, writes))
            if selected != request:
                store(cpu, CHANNEL + CACHE, selected)
            events.append(issue_event)
            execute(cpu, 0xDFCD94, 0xE10940)
        elif boundary == 0xE10940:
            events.append(("S", fan, tick, 0))
        else:
            raise AssertionError(("unexpected end of dispatch", boundary))
        expected = rear_expected if duration and fan >= 4 else request
        final = read_report(cpu, fan)
        if outcome == "issue":
            if writes != [(register, expected)] or final != expected:
                raise AssertionError(("issue", fan, tick, writes, final, expected))
            previous = expected
        elif writes or final != request:
            raise AssertionError(("unissued", fan, tick, writes, final))
        if outcome == "reject":
            status = 8
        observed = (read(cpu, history, 4), read(cpu, register), read(cpu, CHANNEL + 0x5A),
                    read(cpu, result_slot, 4))
        result = {"issue": 0, "reject": 1, "noop": 0, "skip": 0xBAD}[outcome]
        if observed != (request, previous, status, result):
            raise AssertionError(("completed pass", fan, tick, observed))
        if fan == 4 and duration:
            print(f"t={tick} {outcome} request={request} report_early/mid/final="
                  f"{early}/{between}/{final} register={previous} stores={[v for _, v in writes]}")


def check_manual_handover(image: bytes, program: bytes) -> None:
    """Compare identical endpoint inputs reached via automatic and manual selection."""
    observations = []
    commands = []
    for is_manual in (False, True):
        fixture = OutputPasses(image, False)
        cpu = fixture.cpu
        fixture.check_pass("seed for handover", 0, 93, (93, 93, 93, 0), [93])
        store(cpu, CHANNEL + GROUP, 86)
        store(cpu, CHANNEL + 0x63, 86)  # identical inactive manual value in control
        if is_manual:
            set_manual_duty(cpu, CHANNEL, 86)
        cpu.reg_write(UC_ARM_REG_R6, 3)
        fixture.blocks.clear()
        execute(cpu, 0xE10004, 0xE107F0)
        used_manual_selection = 0xE10560 in fixture.blocks
        if used_manual_selection != is_manual:
            raise AssertionError("unexpected local manual selection")
        if is_manual:
            context = cpu.context_save()
            cpu.reg_write(UC_ARM_REG_SP, 0x90000)
            store(cpu, 0x90090, CHANNEL, 4)
            cpu.reg_write(UC_ARM_REG_R0, 0)
            execute(cpu, 0xE1A01C, 0xE1A044)
            cpu.context_restore(context)
        execute(cpu, 0xE107F0, 0xDFCD90)
        observations.append((
            bytes(cpu.mem_read(CHANNEL, 0x70)), read(cpu, 0xC0A7C, 4),
            read(cpu, HISTORY, 4), read(cpu, REGISTER), cpu.reg_read(UC_ARM_REG_R2),
            cpu.reg_read(UC_ARM_REG_R3) + cpu.reg_read(UC_ARM_REG_R12),
        ))
        fixture.writes.clear()
        execute(cpu, 0xDFCD90, 0xE10940)
        if fixture.writes != [86]:
            raise AssertionError(("stock action at handover", fixture.writes))
        # Test whether retaining the actual selection-path information resolves
        # this collision, including the first ordinary pass after the handover.
        op = "E" if used_manual_selection else "N"
        results = run_events(program, [("C", 0, 5000, 0), ("N", 4, 0, 93),
                                       (op, 4, 1000, 86), ("N", 4, 2000, 84)])
        commands.append(results[-2:])
    if observations[0] != observations[1] or observations[0][1:] != (1, 86, 93, 86, REGISTER):
        raise AssertionError("endpoint snapshots differ between automatic and manual passes")
    if commands != [[93, 93], [86, 84]]:
        raise AssertionError(commands)
    print("matching automatic and released-manual endpoint snapshots; "
          f"selection-path policy outputs now/next={commands}")


def main() -> None:
    """Run the same sequence for each captured descriptor, with smoothing off and on."""
    image = Path(sys.argv[1]).read_bytes()
    capture = Path(__file__).resolve().parents[2] / "evidence/approved-ilo-reset/fan-info-p.txt"
    first_table = capture.read_text().split("Global PWMs:", 1)[0]
    matches = re.findall(r"^\s*(\d+)\s+.*? -  ((?:[0-9a-f]{2} ){16})\(Fan Register \[(\d+)\]\)",
                         first_table, re.MULTILINE)
    if [(int(index), int(reg)) for index, _, reg in matches] != list(enumerate(range(16, 22))):
        raise ValueError("expected one archived descriptor for each of six physical fans")
    with tempfile.TemporaryDirectory() as temporary:
        program = build_program(Path(temporary))
        for index, raw, _ in matches:
            for duration in (0, 5000):
                check_timeline(image, program, int(index) + 1, bytes.fromhex(raw), duration)
        check_manual_handover(image, program)
    print(f"{len(PASSES) * 12} passes checked across six archived descriptors at 0 and 5000 ms")


if __name__ == "__main__":
    main()
