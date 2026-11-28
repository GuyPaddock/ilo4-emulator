"""Check what the stock health worker retains after a fan fault and recovery."""

import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
    UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP,
)

from arm_policy import build_program, run_events
from fault_reactions import BLOWOUT_ACTION, FIRST_ID, make_reaction_fixture
from integration import CACHE, CHANNEL, FLAGS, GLOBAL_RECORD, OutputPasses, execute, read, store
from stock_tail import HEALTH_RUNTIME_TEXT


@dataclass
class Scan:
    """Local outcomes at return from one stock health scan."""

    health_data: bytes
    sensor_record: bytes
    global_flags: int
    completed_scans: int
    edges: tuple[int, ...]
    change_stores: tuple[int, ...]
    blowout_stores: tuple[tuple[int, int, int], ...]
    sampled_duty_reads: tuple[int, ...]
    refreshed_duty: bool


def simulate_log_outage(cpu: Uc, image: bytes, calls: list[str]) -> None:
    """Run the stock event-log client against a transport that rejects every request.

    Args:
        cpu: HEALTH fixture using reference-text addresses for execution.
        image: Stock application ELF already checked by the fixture.
        calls: Per-scan record of requests reaching the simulated transport.
    """
    # HEALTH maps libevlog program header 56 at 0x1c00000. This fixture
    # executes HEALTH at its reference ELF addresses.
    base = 0x1C00000 + (0xDEC000 - 0x10000)
    cpu.mem_map(base, 0x3D000)
    cpu.mem_write(base, image[0x744F0:0x744F0 + 0x3CD34])

    def reject_request(machine: Uc, pc: int, size: int, data: object) -> None:
        """Reject the named LogService request before the service accepts any record."""
        name = bytes(machine.mem_read(machine.reg_read(UC_ARM_REG_R0), 11))
        request = machine.reg_read(UC_ARM_REG_R1)
        operation = read(machine, request, 4)
        if name != b"LogService\0" or operation not in (1, 2):
            raise AssertionError(("unexpected event service request", name, operation))
        if operation == 1 and read(machine, request + 12, 2) != 34:
            raise AssertionError("expected the fan's 34-byte event record")
        if operation == 2 and read(machine, request + 8, 4) != 0xffffffff:
            raise AssertionError("unexpected recovery lookup after failed event creation")
        action = "append" if operation == 1 else "lookup"
        calls.append(f"{action} flags={read(machine, GLOBAL_RECORD + FLAGS, 2):#x}")
        machine.reg_write(UC_ARM_REG_R0, 1)
        machine.reg_write(UC_ARM_REG_PC, pc + 4)

    for site in (0x979D70, 0x979FC0):
        address = base + site - 0x965000
        cpu.hook_add(UC_HOOK_CODE, reject_request, begin=address, end=address)

    def observe_client_result(machine: Uc, pc: int, size: int, data: object) -> None:
        """Record the native client return at the HEALTH caller after each rejected request."""
        calls.append(f"client result={machine.reg_read(UC_ARM_REG_R0)}")

    for address in (0xDFFE2C, 0xDFFA34, 0xDFF9F0):
        cpu.hook_add(UC_HOOK_CODE, observe_client_result, begin=address, end=address)


def run_scans(image: bytes, samples: tuple[int, ...], sampled_duty: int | None = None,
              after_scan: Callable[[OutputPasses, Scan], None] | None = None,
              *, retain_scans: bool = True, periodic_sensor_count: int = 1,
              is_log_unavailable: bool = False, observe_cpu: Callable[[Uc], None] | None = None,
              on_receive: Callable[[OutputPasses, int, int], int | None] | None = None,
              sample_fan_status: Callable[[], int] | None = None) -> list[Scan]:
    """Supply fan samples at acquisition and run the native scan through reporting.

    Args:
        image: Digest-checked reference containing the stock transition table.
        samples: Return values for the fan status read, with presence held at one.
        sampled_duty: Initial cache value observed by the stock type-3 fan monitor.
            The producer cache returns to 86 before the first status scan.
        after_scan: Optional fan-worker schedule after health releases its semaphore.
        periodic_sensor_count: Number of fixture sensor records eligible for periodic publication.
        retain_scans: Keep memory snapshots in the result for later comparisons.
        observe_cpu: Install tracing on the persistent machine before its first scan.
        on_receive: Run other ready tasks during a modeled receive on the shared
            machine. Return a message code, or None for expiry, given its requested interval.
        sample_fan_status: Sample a time-dependent status at the native device read.
        is_log_unavailable: Reject requests at the event-log transport and execute
            native open and recovery wrappers through their error paths.

    Returns:
        Matched post-scan snapshots. Event-log storage and physical devices are
        outside this machine. The successful log adapter supplies a nonzero record ID.
    """
    run = make_reaction_fixture(image, False)
    cpu = run.cpu
    if observe_cpu is not None:
        observe_cpu(cpu)
    state = read(cpu, 0xDF4558, 4)
    changed = read(cpu, 0xDECD7C, 4)
    worker = read(cpu, 0xDEC348, 4)
    # Restore the transition and state-description tables from HEALTH's initialized data.
    tables = read(cpu, 0xDF4554, 4)
    end = read(cpu, 0xDF4A50, 4) + 9 * 16
    start_offset = 0x426144 + tables - 0xC0000
    cpu.mem_write(tables, image[start_offset:start_offset + end - tables])
    store(cpu, worker + 4, 4, 4)
    store(cpu, worker + 0x2C, 1, 4)
    store(cpu, read(cpu, 0xDEC980, 4), 1, 4)
    scan_handle, summary_handle = 102, 104
    store(cpu, read(cpu, 0xDED4CC, 4), scan_handle, 4)
    store(cpu, read(cpu, 0xE2B984, 4), summary_handle, 4)
    store(cpu, 0x24000, 4)  # synthetic sensor descriptor handled by the fan scan
    store(cpu, state + 2, 1)
    for offset in (0x1A, 0x1B, 0x2F):
        store(cpu, state + offset, 255)

    edges: list[int] = []
    change_stores: list[int] = []
    flag_publications: list[tuple[int, int, int]] = []
    log_calls: list[str] = []
    periodic_messages: list[tuple[int, int]] = []
    acquisitions: list[int] = []
    kernel_ops: list[tuple[int, int]] = []
    duty_reads: list[int] = []

    def record_duty_read(machine: Uc, access: int, address: int, size: int,
                         value: int, data: object) -> None:
        """Record instructions that consume the sampled command during a scan."""
        duty_reads.append(machine.reg_read(UC_ARM_REG_PC))

    def supply_service(machine: Uc, pc: int, size: int, data: object) -> None:
        """Provide acquisition, log storage, outgoing notification and platform results."""
        nonlocal sample
        result = 0
        if pc == 0xDFA700:
            address = machine.reg_read(UC_ARM_REG_R1)
            acquisitions.append(address)
            if address == 0x24040:
                result = 42
            else:
                if address == 0x24030 and sample_fan_status is not None:
                    sample = sample_fan_status()
                result = {0x24020: 1, 0x24030: sample}[address]
        elif pc == 0xDFFC68:
            store(machine, machine.reg_read(UC_ARM_REG_R0) + 2, 0x12345678, 4)
            log_calls.append("open")
        elif pc == 0xDFF9F8:
            if machine.reg_read(UC_ARM_REG_R1) != 0x12345678:
                raise AssertionError("recovery lost the active log record ID")
            log_calls.append("close")
        elif pc == 0xE68B94:
            if read(machine, changed, 4):
                raise AssertionError("change word was still set at publication")
            if read(machine, worker + 0x2C, 4) % 120 == 0:
                periodic_messages.append((machine.reg_read(UC_ARM_REG_R1), machine.reg_read(UC_ARM_REG_R2)))
            else:
                log_calls.append("publish")
        machine.reg_write(UC_ARM_REG_R0, result)
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    def model_wait_release(machine: Uc, interrupt: int, data: object) -> None:
        """Return successful kernel results only for the two expected wrappers."""
        op = machine.reg_read(UC_ARM_REG_R1)
        offset = machine.reg_read(UC_ARM_REG_PC) - HEALTH_RUNTIME_TEXT
        if interrupt != 2 or (offset, op) not in ((0xA28, 153), (0xA0C, 88)):
            raise AssertionError((interrupt, offset, op))
        kernel_ops.append((op, machine.reg_read(UC_ARM_REG_R0)))
        machine.reg_write(UC_ARM_REG_R0, 0)

    def observe_reaction(machine: Uc, pc: int, size: int, data: object) -> None:
        """Record native reaction directions without changing the worker's action."""
        if (machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)) != (
                FIRST_ID, BLOWOUT_ACTION):
            raise AssertionError("unexpected thermal reaction")
        if kernel_ops != [(153, scan_handle)]:
            raise AssertionError(("unexpected ownership at reaction", kernel_ops))
        edges.append(machine.reg_read(UC_ARM_REG_R2))

    def observe_change(machine: Uc, access: int, address: int, size: int,
                       value: int, data: object) -> None:
        """Observe every change-word store even when its final value is zero."""
        change_stores.append(value)

    def observe_blowout(machine: Uc, access: int, address: int, size: int,
                        value: int, data: object) -> None:
        """Sample scan progress and the change word at the native blowout flag store."""
        flag_publications.append((value, read(machine, worker + 0x2C, 4),
                                  read(machine, changed, 4)))

    log_services = () if is_log_unavailable else (0xDFFC68, 0xDFF9F8)
    if is_log_unavailable:
        simulate_log_outage(cpu, image, log_calls)
    for pc in (0xDFA700, *log_services, 0xDFEE3C, 0xE68B94,
               0xE61A64, 0xE00774, 0xDFF978, 0xDF7A70, 0xE773A8):
        cpu.hook_add(UC_HOOK_CODE, supply_service, begin=pc, end=pc)
    cpu.hook_add(UC_HOOK_INTR, model_wait_release)
    cpu.hook_add(UC_HOOK_CODE, observe_reaction, begin=0xE01520, end=0xE01520)
    cpu.hook_add(UC_HOOK_MEM_WRITE, observe_change, begin=changed, end=changed + 3)
    cpu.hook_add(UC_HOOK_MEM_WRITE, observe_blowout, begin=GLOBAL_RECORD + FLAGS,
                 end=GLOBAL_RECORD + FLAGS)

    def sample_command() -> None:
        """Run a complete type-3 monitor invocation on the synthetic fan descriptor."""
        context = cpu.context_save()
        cpu.reg_write(UC_ARM_REG_R0, 0)
        cpu.reg_write(UC_ARM_REG_R1, 3)
        cpu.reg_write(UC_ARM_REG_LR, 0x50000)
        execute(cpu, 0xDF4A58, 0x50000)
        cpu.context_restore(context)

    if sampled_duty is not None:
        store(cpu, CHANNEL + 2, 39, 2)
        store(cpu, 0x24084, 39, 2)
        store(cpu, CHANNEL + CACHE, sampled_duty)
        sample_command()
        if acquisitions != [0x24040] or read(cpu, state + 8, 4) != sampled_duty:
            raise AssertionError(("fan monitor did not sample command", acquisitions))
        store(cpu, CHANNEL + CACHE, 86)
    cpu.hook_add(UC_HOOK_MEM_READ, record_duty_read, begin=state + 8, end=state + 11)
    scans = []
    previous = 1
    if on_receive is not None:
        cpu.hook_add(UC_HOOK_CODE, supply_service, begin=0xE77198, end=0xE77198)
        cpu.mem_map(0x257C000, 0x34000)
        cpu.mem_write(0x257C000, image[0x40170:0x40170 + 0x33B84])
        store(cpu, read(cpu, 0xDED194, 4), 1, 4)
        store(cpu, read(cpu, 0xE4AE5C, 4), 105, 4)
        store(cpu, read(cpu, 0xDED190, 4), 106, 4)
        cpu.reg_write(UC_ARM_REG_SP, 0x81000)
        execute(cpu, 0xDECFE4, 0xDED04C)
    for number, sample in enumerate(samples, 2):
        if on_receive is not None:
            while True:
                transfer = cpu.reg_read(UC_ARM_REG_R1)
                timer = cpu.reg_read(UC_ARM_REG_R2)
                assert cpu.reg_read(UC_ARM_REG_R0) == 106 and read(cpu, transfer + 8, 4) == 4
                message = on_receive(run, read(cpu, timer, 4), read(cpu, timer + 4, 4))
                if message is None:
                    cpu.reg_write(UC_ARM_REG_R0, 209)
                    execute(cpu, 0xDED050, 0xDED260)
                    break
                store(cpu, read(cpu, transfer + 4, 4), message << 16, 4)
                cpu.reg_write(UC_ARM_REG_R0, 0)
                execute(cpu, 0xDED050, 0xDED04C)
        edges.clear()
        change_stores.clear()
        flag_publications.clear()
        log_calls.clear()
        periodic_messages.clear()
        acquisitions.clear()
        kernel_ops.clear()
        duty_reads.clear()
        execute(cpu, 0xDED260, 0xDED2A4, instruction_limit=50000)
        transitioned = sample != previous
        expected_calls = ["open" if sample == 0 else "close", "publish"] if transitioned else []
        if transitioned and is_log_unavailable:
            expected_calls = ["append flags=0x1000", "client result=7", "publish"] if sample == 0 else [
                "lookup flags=0x1040", "client result=7", "append flags=0x1040",
                "client result=7", "publish"]
        expected_ops = [(153, scan_handle), (153, summary_handle),
                        (88, summary_handle), (88, scan_handle)]
        scan_index = number - 1  # the completed-scan counter starts at one in this fixture
        periodic = scan_index % 120 == 0
        expected_messages = [(4, i) for i in range(periodic_sensor_count)] + [(8, 0)] if periodic else []
        if periodic and transitioned:
            expected_calls.remove("publish")
        if periodic_messages != expected_messages:
            raise AssertionError((scan_index, periodic_messages, expected_messages))
        expected_inputs = [0x24020, 0x24030]
        if scan_index % 5 == 0:
            expected_inputs.append(0x24040)
        if (edges != ([1 - sample] if transitioned else []) or log_calls != expected_calls
                or acquisitions != expected_inputs or kernel_ops != expected_ops):
            raise AssertionError((number, edges, log_calls, acquisitions, kernel_ops))
        scan = Scan(bytes(cpu.mem_read(0xC0000, 0x91000)), bytes(cpu.mem_read(state, 64)),
                    read(cpu, GLOBAL_RECORD + FLAGS, 2), read(cpu, worker + 0x2C, 4),
                    tuple(edges), tuple(change_stores), tuple(flag_publications), tuple(duty_reads),
                    0x24040 in acquisitions)
        expected_publications = ((0x40 if sample == 0 else 0, number - 1, 0),) if transitioned else ()
        expected_stores = (1, 0) if transitioned else (0,) if periodic else ()
        if (scan.completed_scans != number or scan.change_stores != expected_stores
                or scan.blowout_stores != expected_publications
                or scan.global_flags != (0x1040 if sample == 0 else 0x1000)):
            raise AssertionError((number, scan.change_stores, scan.global_flags, flag_publications))
        if retain_scans:
            scans.append(scan)
        if sampled_duty is not None:
            context = cpu.context_save()
            cpu.reg_write(UC_ARM_REG_R5, 0x28000)
            cpu.reg_write(UC_ARM_REG_R6, 0)
            execute(cpu, 0xDFF920, 0xDFF930)
            cpu.context_restore(context)
            expected_duty = sampled_duty if scan_index < 5 else 86
            if read(cpu, 0x28000) != expected_duty or len(duty_reads) != len(scan.sampled_duty_reads) + 1:
                raise AssertionError(("reported duty or memory read count", duty_reads))
        if after_scan is not None:
            after_scan(run, scan)
        if on_receive is not None:
            kernel_ops.clear()
            execute(cpu, 0xDED2A4, 0xDED04C)
            assert kernel_ops == [(153, 105), (88, 105)]
        previous = sample
    return scans


def check_sampled_duty(image: bytes) -> None:
    """Detect feedback from a previously reported command during fault and recovery."""
    samples = (1, 0, 1, 1, 1, 1, 1, 1, 1, 1)
    early = run_scans(image, samples, 84)
    late = run_scans(image, samples, 86)
    for scan_number, (first, second) in enumerate(zip(early, late, strict=True), 1):
        differences = [i + 0xC0000 for i, (a, b) in enumerate(zip(first.health_data, second.health_data))
                       if a != b]
        expected_differences = [0x110FF8] if scan_number < 5 else []
        if differences != expected_differences or first.sampled_duty_reads or second.sampled_duty_reads:
            raise AssertionError(("fan monitor changed scan behavior", differences[:12],
                                  first.sampled_duty_reads, second.sampled_duty_reads))
        if first.blowout_stores != second.blowout_stores or first.edges != second.edges:
            raise AssertionError(("fault response diverged", first.edges, second.edges))
    refresh_scans = [i for i, scan in enumerate(early, 1) if scan.refreshed_duty]
    print(f"earlier cache sample 84 vs 86 with final cache 86: four divergent replies, "
          f"then six matching replies at 86; duty acquisitions on scans {refresh_scans}; "
          "no sampled-word reads by the scans; matching blowout entry/exit")


def main() -> None:
    """Require a real blowout pulse and check when the two HEALTH snapshots coincide."""
    image = Path(sys.argv[1]).read_bytes()
    quiet = run_scans(image, (1, 1, 1, 1))
    pulse = run_scans(image, (1, 0, 1, 1))
    if quiet[0] != pulse[0]:
        raise AssertionError("different starting states")
    recovered, stable = pulse[-2:]
    changed_bytes = [i for i, (a, b) in enumerate(zip(recovered.health_data, quiet[-2].health_data))
                     if a != b]
    if changed_bytes != [0x11101C - 0xC0000] or recovered.sensor_record[0x2C] != 1:
        raise AssertionError(("unexpected surviving recovery bytes", changed_bytes))
    if stable != quiet[-1]:
        raise AssertionError("expected equal end-of-scan snapshots after one ordinary poll")
    for scan in pulse:
        print(f"scan={scan.completed_scans} reaction={scan.edges} blowout={scan.global_flags:#x} "
              f"change_stores={scan.change_stores} record+0x2c={scan.sensor_record[0x2C]}")
        for value, count, change_word in scan.blowout_stores:
            print(f"  at blowout store: low flags={value:#x} scan count={count} change word={change_word}")
    # The final request arrives after the original five-second hold would expire.
    prefix = [("C", 0, 5000, 0), ("N", 4, 0, 93), ("N", 4, 1000, 86)]
    with tempfile.TemporaryDirectory() as directory:
        program = build_program(Path(directory))
        commands = []
        for timeline in (quiet, pulse):
            invalidations = [("S", 4, 0, 0) for scan in timeline for _ in scan.edges]
            events = [*prefix, *invalidations, ("N", 4, 7000, 84), ("N", 4, 7001, 185)]
            commands.append(run_events(program, events)[-2:])
    if commands != [[86, 185], [84, 185]]:
        raise AssertionError(commands)
    print(f"equal final HEALTH data ({len(stable.health_data)} bytes), scan count and global flags")
    print(f"reaction-informed ARM policy: quiet={commands[0]}, fault/recovery={commands[1]}")
    check_sampled_duty(image)
    outage = run_scans(image, (1, 0, 1, 1), is_log_unavailable=True)
    log_ids = [int.from_bytes(scan.sensor_record[12:16], "little") for scan in outage]
    if log_ids != [0, 0xffffffff, 0, 0] or outage[-1] != quiet[-1]:
        raise AssertionError(("unavailable event log", log_ids, outage[-1].edges))
    if [scan.blowout_stores for scan in outage] != [scan.blowout_stores for scan in pulse]:
        raise AssertionError("event-log failure changed the fan reaction")
    print("LogService transport unavailable: entry append returned 7 before blowout; "
          "exit lookup and fallback append both returned 7 before recovery")
    print(f"sensor event IDs={[hex(record_id) for record_id in log_ids]}; "
          "matched native blowout stores and final quiet snapshot")


if __name__ == "__main__":
    main()
