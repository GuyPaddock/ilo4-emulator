"""Drive stock segmented PCIe curves, fan arbitration and output beside the health scan."""

import re
import struct
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3
from unicorn.arm_const import UC_ARM_REG_R5, UC_ARM_REG_SP

from arm_policy import build_program, run_events
from integration import CACHE, CHANNEL, FLAGS, GROUP, HISTORY, REGISTER, TABLE, OutputPasses
from integration import execute, read, store
from scan_history import Scan, run_scans


ZONE_RECORDS = (0x32000, 0x33000)
ZONE_IDS = (33, 36)
# (model milliseconds, PCI 3 Celsius, PCI 6 Celsius), grouped by health scan.
FAN_PASSES = (
    ((0, 29, 31), (1000, 28, 31), (2000, 29, 31), (3000, 28, 31),
     (7999, 28, 31), (8000, 28, 31), (8001, 28, 34), (9000, 28, 31)),
    ((9500, 28, 31),),
    ((10000, 28, 31),),
    ((11000, 29, 31),),
)


@dataclass(frozen=True)
class FanOutput:
    """One paired comparison of native selection inputs and actual emulated issue."""

    tick: int
    drives: tuple[int, ...]
    winner: int
    group: int
    native: int
    issued: int
    exceptional: bool
    notified: int
    maximum: int


def captured_pieces() -> list[bytes]:
    """Recover the two active linear pieces from the first archived algorithm report."""
    path = Path(__file__).resolve().parents[2] / "evidence/approved-ilo-reset/fan-info-a.txt"
    first = path.read_text().split("PID Algorithms", 1)[0]
    pieces = []
    for index in (32, 35):
        row = next(line for line in first.splitlines() if line.startswith(f"{index}  "))
        active = re.search(r"L \((\d+)\.00C-(\d+)\.00C\)\*", row)
        endpoints = re.search(r"PWM (\d+) <--> (\d+):", row)
        if active is None or endpoints is None:
            raise ValueError(f"active linear piece missing for algorithm {index}")
        low, high = map(int, active.groups())
        minimum, maximum = map(int, endpoints.groups())
        pieces.append(struct.pack("<BBhhBB", 2, 0, low * 100, high * 100, minimum, maximum))
    return pieces


def configure_group(cpu: Uc, pieces: list[bytes]) -> None:
    """Populate two synthetic sensor records and one fastest-of-two fan group."""
    store(cpu, TABLE + 0x1F46, 12, 2)
    store(cpu, TABLE + 0x1F48, 2, 2)
    store(cpu, CHANNEL + FLAGS, 2, 2)
    store(cpu, CHANNEL + 0x72, 2)
    present = read(cpu, 0xE12568, 4)
    for index, (address, identity, piece) in enumerate(zip(ZONE_RECORDS, ZONE_IDS, pieces, strict=True)):
        store(cpu, TABLE + 4 * (12 + index), address, 4)
        store(cpu, address + 2, identity, 2)
        store(cpu, address + 0xA8, 1)
        cpu.mem_write(address + 0xC0, piece)
        store(cpu, present + 20 * index + 8, 1, 4)
        member = CHANNEL + 124 + 4 * index
        store(cpu, member, identity, 2)
        store(cpu, member + 2, 100)  # synthetic equal contribution weights
    cpu.mem_map(0x1F00000, 0x1000)


def check_dispatch_reports(image: bytes, program: bytes, pieces: list[bytes],
                           outcome: str, duration: int | None) -> None:
    """Check native reporting around skips, failed writes and changes in encoding.

    The fan has a pending decrease when its descriptor is rejected, returns success
    without a write, skips dispatch, or converts the command to a different unit.
    An identical decrease on the next pass checks whether a prior held issue
    can leak through the recovery.
    """
    notifications: list[int] = []
    events = [("C", 0, duration or 0, 0)]

    def observe_notification(cpu: Uc, pc: int, size: int, data: object) -> None:
        """Record the duty in the stock message before the transport receives it."""
        notifications.append(read(cpu, cpu.reg_read(UC_ARM_REG_R3) + 2, 2))

    def after_scan(run: OutputPasses, scan: Scan) -> None:
        """Exercise a seed, held decrease, missed write, retry and subsequent increase."""
        cpu = run.cpu
        context = cpu.context_save()
        cpu.reg_write(UC_ARM_REG_SP, 0x90000)
        configure_group(cpu, pieces)
        for address in (0xC8AB4, 0xC8AB8):
            store(cpu, address, 1, 4)
        cpu.hook_add(UC_HOOK_CODE, observe_notification, begin=0xE109D4, end=0xE109D4)
        descriptor = bytes(cpu.mem_read(CHANNEL + 0x30, 16))
        prior_issue = 0
        for step, (temperature, native) in enumerate(((29, 93), (28, 86), (27, 79), (27, 79), (29, 93))):
            changed = step == 2
            missed = changed and outcome in ("skip", "noop", "reject")
            cpu.mem_write(CHANNEL + 0x30, descriptor)
            store(cpu, CHANNEL + FLAGS, 2, 2)
            store(cpu, 0xC0A7C, 1, 4)
            store(cpu, ZONE_RECORDS[0] + 0x82, temperature * 100, 2)
            store(cpu, ZONE_RECORDS[1] + 0x82, 3100, 2)
            run.writes.clear()
            notifications.clear()
            execute(cpu, 0xE15420, 0xE107F0)
            result_slot = cpu.reg_read(UC_ARM_REG_SP) + 16
            store(cpu, result_slot, 0xBAD, 4)
            if changed:
                if outcome in ("skip", "scaled"):
                    store(cpu, CHANNEL + FLAGS, 0x802, 2)
                    store(cpu, CHANNEL + 0x6C, 2)
                    if missed:
                        store(cpu, 0xC0A7C, 0, 4)
                elif outcome == "percent":
                    store(cpu, CHANNEL + FLAGS, 0x22, 2)
                elif outcome == "noop":
                    store(cpu, CHANNEL + 0x32, 0)
                elif outcome == "reject":
                    store(cpu, CHANNEL + 0x33, 0)
                else:
                    raise ValueError(outcome)
                execute(cpu, 0xE107F0, 0xE10940)
                events.append(("S", 4, step * 1000, 0))
            else:
                execute(cpu, 0xE107F0, 0xDFCD90)
                selected = native
                if duration is not None:
                    events.append(("N", 4, step * 1000, native))
                    selected = run_events(program, events)[-1]
                if cpu.reg_read(UC_ARM_REG_R2) != native:
                    raise AssertionError(("unexpected register operand", outcome, step))
                if selected != native:
                    store(cpu, CHANNEL + CACHE, selected)
                    cpu.reg_write(UC_ARM_REG_R2, selected)
                execute(cpu, 0xDFCD90, 0xE1090C)
                if selected != native:
                    cpu.reg_write(UC_ARM_REG_R5, selected)
                execute(cpu, 0xE1090C, 0xE10940)
            execute(cpu, 0xE10940, 0xE1542C)
            command = 93 if step == 1 and duration else native
            notified = command
            if changed and outcome in ("skip", "scaled"):
                notified = 2 * native
            if changed and outcome == "percent":
                notified = native * 100 // 255
            if not missed:
                prior_issue = notified
            expected_max = 0 if changed and outcome in ("skip", "scaled", "percent") else command
            expected_status = 8 if outcome == "reject" and step >= 2 else 0
            result = {"skip": 0xBAD, "noop": 0, "reject": 1}[outcome] if missed else 0
            observed = (read(cpu, HISTORY, 4), read(cpu, CHANNEL + CACHE), run.writes,
                        read(cpu, REGISTER), notifications, read(cpu, 0xC8A70, 4),
                        read(cpu, result_slot, 4), read(cpu, CHANNEL + 0x5A))
            expected = (native, command, [] if missed else [notified], prior_issue,
                        [notified], expected_max, result, expected_status)
            if observed != expected:
                raise AssertionError(("dispatch reporting", outcome, duration, step, observed, expected))
            if changed and duration:
                print(f"{outcome}: native={native} store={run.writes} register={prior_issue} "
                      f"message={notifications[0]} maximum={expected_max} status={expected_status}")
        cpu.context_restore(context)

    run_scans(image, (1,), after_scan=after_scan)


def run_sequence(image: bytes, program: bytes, pieces: list[bytes], sampled: int,
                 duration: int | None, between_passes: bool, forward_issue: bool = False) -> list[FanOutput]:
    """Run both workers in one machine and schedule the compiled hold at eligible issue."""
    outputs: list[FanOutput] = []
    events = [("C", 0, duration or 0, 0)]
    sample_reads: list[int] = []
    messages: list[tuple[int, ...]] = []

    def observe_read(machine: Uc, access: int, address: int, size: int,
                     value: int, data: object) -> None:
        """Count fan-worker reads of the word holding the earlier monitor sample."""
        sample_reads.append(machine.reg_read(UC_ARM_REG_PC))

    def observe_notification(machine: Uc, address: int, size: int, data: object) -> None:
        """Read the actual type-7 fan message at the call into the service transport."""
        if (machine.reg_read(UC_ARM_REG_R1), machine.reg_read(UC_ARM_REG_R2),
                read(machine, machine.reg_read(UC_ARM_REG_SP), 4)) != (7, 3, 8):
            raise AssertionError("unexpected notification envelope")
        message = machine.reg_read(UC_ARM_REG_R3)
        messages.append(struct.unpack("<4H", machine.mem_read(message, 8)))

    def after_scan(run: OutputPasses, scan: Scan) -> None:
        """Resume the fan worker on its own stack after the native status scan."""
        cpu = run.cpu
        scan_index = scan.completed_scans - 2
        saved = cpu.context_save()
        cpu.reg_write(UC_ARM_REG_SP, 0x90000)
        if scan_index == 0:
            configure_group(cpu, pieces)
            # Equal nonzero operands give remainder zero in the stock interval check.
            for address in (0xC8AB4, 0xC8AB8):
                store(cpu, address, 1, 4)
            cpu.hook_add(UC_HOOK_CODE, observe_notification, begin=0xE109D4, end=0xE109D4)
        if scan.edges:
            events.append(("S", 4, 0, 0))  # modeled delivery, observed scan transition
        sampled_word = read(cpu, 0xDF4558, 4) + 8
        watch = cpu.hook_add(UC_HOOK_MEM_READ, observe_read, begin=sampled_word, end=sampled_word + 3)
        for tick, pci3, pci6 in FAN_PASSES[scan_index]:
            if between_passes and scan_index == 1:
                continue
            run.blocks.clear()
            run.writes.clear()
            messages.clear()
            for address, temperature in zip(ZONE_RECORDS, (pci3, pci6), strict=True):
                store(cpu, address + 0x82, temperature * 100, 2)
            execute(cpu, 0xE15420, 0xDFCD90)
            native = cpu.reg_read(UC_ARM_REG_R2)
            exceptional = 0xE0FD1C in run.blocks
            if (native, run.writes) != (read(cpu, HISTORY, 4), []):
                raise AssertionError(("unexpected state at issue", tick, native, run.writes))
            if exceptional != bool(scan.global_flags & 0x40):
                raise AssertionError(("fault selection disagrees with HEALTH", tick))
            selected = native
            if duration is not None:
                events.append(("E" if exceptional else "N", 4, tick, native))
                selected = run_events(program, events)[-1]
                if native != selected:
                    store(cpu, CHANNEL + CACHE, selected)
                    cpu.reg_write(UC_ARM_REG_R2, selected)
            execute(cpu, 0xDFCD90, 0xE1090C)
            if run.writes != [selected] or read(cpu, cpu.reg_read(UC_ARM_REG_SP) + 16, 4) != 0:
                raise AssertionError(("unexpected dispatch result", tick, run.writes))
            if forward_issue and selected != native:
                cpu.reg_write(UC_ARM_REG_R5, selected)
            execute(cpu, 0xE1090C, 0xE1542C)
            if (read(cpu, CHANNEL + CACHE), read(cpu, REGISTER), run.writes) != (selected, selected, [selected]):
                raise AssertionError(("command publication or issue changed", tick, run.writes))
            drives = tuple(read(cpu, addr + 0xA9) for addr in ZONE_RECORDS)
            winner = read(cpu, CHANNEL + 0x5E, 2)
            downstream = selected if forward_issue else native
            maximum = read(cpu, 0xC8A70, 4)
            if messages != [(39, downstream, winner, read(cpu, CHANNEL + FLAGS, 2))] or maximum != downstream:
                raise AssertionError(("output bookkeeping", tick, messages, maximum, downstream))
            if read(cpu, HISTORY, 4) != native:
                raise AssertionError(("native history changed", tick))
            outputs.append(FanOutput(tick, drives, winner, read(cpu, CHANNEL + GROUP),
                                     native, selected, exceptional, messages[0][1], maximum))
        cpu.hook_del(watch)
        cpu.context_restore(saved)

    run_scans(image, (1, 0, 1, 1), sampled, after_scan)
    if sample_reads:
        raise AssertionError(("fan selection consumed the earlier sampled duty", sample_reads))
    return outputs


def main() -> None:
    """Compare stock and held selection with fault observed mid-run or entirely between passes."""
    image = Path(sys.argv[1]).read_bytes()
    pieces = captured_pieces()
    temperatures = {tick: (pci3, pci6) for scan in FAN_PASSES for tick, pci3, pci6 in scan}
    with tempfile.TemporaryDirectory() as directory:
        program = build_program(Path(directory))
        for between_passes in (False, True):
            stock = run_sequence(image, program, pieces, 84, None, between_passes)
            for duration, forward in ((0, False), (5000, False), (5000, True)):
                early, late = (run_sequence(image, program, pieces, duty, duration, between_passes, forward)
                               for duty in (84, 86))
                if early != late or (duration == 0 and early != stock):
                    raise AssertionError(("monitor feedback or disabled divergence", early, late))
                for normal, held in zip(stock, early, strict=True):
                    if (normal.drives, normal.winner, normal.group, normal.native, normal.exceptional) != (
                            held.drives, held.winner, held.group, held.native, held.exceptional):
                        raise AssertionError(("native cooling decision changed", normal, held))
                    if held.issued < normal.native or (held.exceptional and held.issued != normal.issued):
                        raise AssertionError(("cooling demand lost", normal, held))
                if duration and not forward:
                    uncorrected = early
            print("fault and recovery between fan passes" if between_passes else "fan output during fault")
            expected = [93, 93, 93, 93, 93, 86, 94, 94] + ([] if between_passes else [160]) + [86, 93]
            if [row.issued for row in early] != expected:
                raise AssertionError(("held trace does not follow the five-second rule", early))
            for normal, initial, held in zip(stock, uncorrected, early, strict=True):
                pci3, pci6 = temperatures[normal.tick]
                drives = (30 + 7 * (pci3 - 20), 70 + 6 * (pci6 - 30))
                winner = ZONE_IDS[drives.index(max(drives))]
                if (normal.drives, normal.winner, normal.group) != (drives, winner, max(drives)):
                    raise AssertionError(("unexpected native segment result", normal))
                print(f"{normal.tick:5} drives={normal.drives} winner={normal.winner} "
                      f"group={normal.group} stock={normal.issued} held={held.issued} "
                      f"message/max before=({initial.notified},{initial.maximum}) "
                      f"after=({held.notified},{held.maximum}) fault={held.exceptional}")
        for outcome in ("reject", "noop", "skip", "percent", "scaled"):
            for duration in (None, 0, 5000):
                check_dispatch_reports(image, program, pieces, outcome, duration)


if __name__ == "__main__":
    main()
