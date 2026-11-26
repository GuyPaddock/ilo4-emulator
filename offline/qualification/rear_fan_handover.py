"""Interrupt a three-channel PWM pass with complete stock fan fault and recovery scans."""

import sys
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R5, UC_ARM_REG_R12, UC_ARM_REG_SP,
)

from arm_policy import build_program, run_events
from curve_output import ZONE_RECORDS, captured_pieces, configure_group
from integration import CACHE, CHANNEL, HISTORY, REGISTER, TABLE, OutputPasses, execute, read, store
from scan_history import Scan, run_scans


CHANNELS = (CHANNEL, 0x20400, 0x20800)
ISSUE = 0xDFCD90


def rear_report(cpu: Uc) -> tuple[int, ...]:
    """Run the ordinary cache-report body on a third stack and preserve the caller."""
    saved = cpu.context_save()
    cpu.reg_write(UC_ARM_REG_SP, 0xA0000)
    cpu.reg_write(UC_ARM_REG_LR, 0x50000)
    cpu.reg_write(UC_ARM_REG_R0, 0x28000)
    execute(cpu, 0xE0441C, 0x50000)
    cpu.context_restore(saved)
    return tuple(cpu.mem_read(0x28007, 3))


def configure_rear_channels(cpu: Uc, pieces: list[bytes], *, include_front: bool = False) -> None:
    """Populate three synthetic rear channels with the archived register descriptors.

    Args:
        cpu: Stock HEALTH emulator with its synthetic platform records.
        pieces: Two captured PCI temperature segments for group arbitration.
        include_front: Give the front fans the same synthetic group for a channel isolation test.
    """
    configure_group(cpu, pieces)
    path = Path(__file__).resolve().parents[2] / "evidence/approved-ilo-reset/fan-info-p.txt"
    first = path.read_text().split("Global PWMs:", 1)[0]
    channels = dict(enumerate(CHANNELS, 4))
    if include_front:
        channels.update({1: 0x21000, 2: 0x21400, 3: 0x21800})
    for fan, address in channels.items():
        row = next(line for line in first.splitlines() if f"(Fan Register [{15 + fan}])" in line)
        raw = bytes.fromhex(row.split(" -  ")[1].split("(")[0])
        if len(raw) != 16:
            raise ValueError("incomplete fan descriptor")
        if address != CHANNEL:
            cpu.mem_write(address, bytes(cpu.mem_read(CHANNEL, 0x90)))
        cpu.mem_write(address + 0x30, raw)
        store(cpu, TABLE + (fan - 1) * 4, address, 4)
        store(cpu, address + 2, 35 + fan, 2)
    store(cpu, 0xC8AB4, 1, 4)
    store(cpu, 0xC8AB8, 1, 4)


def run_handover(image: bytes, program: bytes, pieces: list[bytes],
                 pulse: bool, strategy: str) -> None:
    """Switch to the scan worker after selecting a decrease but before fan 4's store."""
    events = [("C", 0, 0 if strategy == "disabled" else 5000, 0)]
    issued: list[tuple[int, int]] = []
    reports: list[tuple[int, ...]] = []
    fan_state = None
    generation = 0
    prepared_generation = 0
    prepared = 0
    transport: list[tuple[int, int]] = []

    def observe_issue(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Capture every issue in channel order, including repeated values."""
        issued.append((4 + address - REGISTER, value))

    def observe_message(machine: Uc, address: int, size: int, data: object) -> None:
        """Record the fan index and duty sent by the original notification builder."""
        message = machine.reg_read(UC_ARM_REG_R3)
        transport.append((1 + machine.reg_read(UC_ARM_REG_R2), read(machine, message + 2, 2)))

    def setup(cpu: Uc) -> None:
        """Enable identical groups and each rear channel's archived physical register."""
        configure_rear_channels(cpu, pieces)
        cpu.hook_add(UC_HOOK_MEM_WRITE, observe_issue, begin=REGISTER, end=REGISTER + 2)
        cpu.hook_add(UC_HOOK_CODE, observe_message, begin=0xE109D4, end=0xE109D4)

    def prepare(run: OutputPasses, index: int, start: int, tick: int) -> int:
        """Run through native selection and publish the modeled duty for this register."""
        cpu = run.cpu
        run.blocks.clear()
        execute(cpu, start, ISSUE, instruction_limit=80000)
        register = cpu.reg_read(UC_ARM_REG_R3) + cpu.reg_read(UC_ARM_REG_R12)
        native = cpu.reg_read(UC_ARM_REG_R2)
        if (register, read(cpu, HISTORY + 4 * index, 4)) != (REGISTER + index, native):
            raise AssertionError(("native channel selection", index, register, native))
        if strategy == "stock":
            return native
        events.append(("E" if 0xE0FD1C in run.blocks else "N", 4 + index, tick, native))
        duty = run_events(program, events)[-1]
        if duty != native:
            store(cpu, CHANNELS[index] + CACHE, duty)
            cpu.reg_write(UC_ARM_REG_R2, duty)
        return duty

    def finish(cpu: Uc, index: int, duty: int) -> int:
        """Require one real register store and carry its logical duty through reporting."""
        execute(cpu, ISSUE, 0xE1090C)
        native = read(cpu, HISTORY + 4 * index, 4)
        if (issued[-1], read(cpu, cpu.reg_read(UC_ARM_REG_SP) + 16, 4)) != ((4 + index, duty), 0):
            raise AssertionError(("unexpected register write or error", index, duty, issued))
        if duty != native:
            cpu.reg_write(UC_ARM_REG_R5, duty)
        execute(cpu, 0xE1090C, 0xE10A28)
        return 0xE10A28

    def first(cpu: Uc, pci3: int) -> int:
        """Start an arbitration and output pass using the two active curve pieces."""
        store(cpu, ZONE_RECORDS[0] + 0x82, pci3 * 100, 2)
        store(cpu, ZONE_RECORDS[1] + 0x82, 3100, 2)
        return 0xE15420

    def complete_pass(run: OutputPasses, tick: int, pci3: int) -> None:
        """Issue one command for each rear channel, preserving the stock iteration order."""
        cpu = run.cpu
        start = first(cpu, pci3)
        for index in range(3):
            duty = prepare(run, index, start, tick)
            start = finish(cpu, index, duty)
        execute(cpu, start, 0xE1542C)

    def after_scan(run: OutputPasses, scan: Scan) -> None:
        """Suspend the fan worker across one or two complete native status scans."""
        nonlocal fan_state, generation, prepared_generation, prepared
        cpu = run.cpu
        scan_context = cpu.context_save()
        for _ in scan.edges:
            generation += 1
            events.extend(("S", fan, 0, 0) for fan in (4, 5, 6))
        phase = scan.completed_scans - 2
        if phase == 0:
            setup(cpu)
            cpu.reg_write(UC_ARM_REG_SP, 0x90000)
            complete_pass(run, 0, 29)
            complete_pass(run, 1000, 28)
            prepared = prepare(run, 0, first(cpu, 27), 6000)
            prepared_generation = generation
            fan_state = cpu.context_save()
        elif fan_state is not None:
            reports.append(rear_report(cpu))
            if not pulse or phase == 2:
                cpu.context_restore(fan_state)
                if strategy == "recheck" and generation != prepared_generation:
                    prepared = read(cpu, HISTORY, 4)
                    store(cpu, CHANNEL + CACHE, prepared)
                    cpu.reg_write(UC_ARM_REG_R2, prepared)
                start = finish(cpu, 0, prepared)
                for index in (1, 2):
                    duty = prepare(run, index, start, 6000)
                    start = finish(cpu, index, duty)
                execute(cpu, start, 0xE1542C)
                fan_state = None
        else:
            cpu.reg_write(UC_ARM_REG_SP, 0x90000)
            complete_pass(run, 7000 + phase, 28 if phase == 2 else 26)
            if phase == 3:
                complete_pass(run, 7004, 29)
        cpu.context_restore(scan_context)

    run_scans(image, (1, 0, 1, 1), after_scan=after_scan)
    is_enabled = strategy in ("prepared", "recheck")
    base = 93 if is_enabled else 86
    prepared_report = (86 if is_enabled else 79, base, base)
    if reports != [prepared_report] * (2 if pulse else 1):
        raise AssertionError(("unexpected observation during interruption", reports))
    first_resumed = 86 if strategy == "prepared" else 79
    others = 79 if pulse else 160
    rows = [(93, 93, 93), (base, base, base), (first_resumed, others, others)]
    if not pulse:
        rows.append((86, 86, 86))
    decline = (76, 76, 76)
    if is_enabled:
        decline = (76, 79, 79) if pulse else (86, 86, 86)
    rows.append(decline)
    rows.append((93, 93, 93))
    expected = [(4 + index, duty) for row in rows for index, duty in enumerate(row)]
    if issued != expected or transport != issued or fan_state is not None:
        raise AssertionError(("rear commands", strategy, pulse, issued, transport, expected))
    print(f"{'pulse' if pulse else 'active'} {strategy}: report during interruption={reports}; "
          f"interrupted pass={rows[2]}; following passes={rows[3:]}")


def main() -> None:
    """Compare unmodified output, an already prepared hold and a generation recheck."""
    image = Path(sys.argv[1]).read_bytes()
    pieces = captured_pieces()
    with tempfile.TemporaryDirectory() as directory:
        program = build_program(Path(directory))
        for pulse in (False, True):
            for strategy in ("stock", "disabled", "prepared", "recheck"):
                run_handover(image, program, pieces, pulse, strategy)


if __name__ == "__main__":
    main()
