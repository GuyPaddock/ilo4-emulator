"""Exercise a worker-owned bounded hold beside the stock v2.77 PWM selector.

Only the byte operand of the observed ordinary register store can change.
The adapter owns private test RAM and supplies time and per-pass lifecycle.
"""

import sys
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R12, UC_ARM_REG_SP

from bounded_arm import ArmProgram, BoundedHold, compile_policy, fan_descriptor
from curve_output import ZONE_RECORDS, captured_pieces, configure_group
from fault_reactions import FIRST_ID, deliver_event, make_reaction_fixture
from stock_tail import FAN_BANK_SLOT
from integration import CACHE, CHANNEL, FAULT_COUNT, FLAGS, GLOBAL_RECORD, GROUP, HISTORY, REGISTER
from integration import TABLE, execute, read, set_manual_duty, store
from issue_reporting import read_report
from replay import changes, replay, traces
from dip_timing import workload_schedule


EXCLUDED_SELECTIONS = (0xE0FD1C, 0xE10110, 0xE10180, 0xE101A8, 0xE1039C, 0xE10474,
                       0xE10560, 0xE105F4, 0xE10670, 0xE1087C, 0xE108B4)
RAW_OPERAND = 0xDFCD6C


def check_output(image: bytes, program: ArmProgram, fan: int, enabled: bool | None) -> list[tuple[int, ...]]:
    """Compare requested, published and issued duties through holds, faults and retries."""
    run = make_reaction_fixture(image, False)
    cpu = run.cpu
    hold = BoundedHold(program)
    if enabled:
        assert hold.configure(5000)
    store(cpu, TABLE + 3 * 4, 0, 4)
    store(cpu, TABLE + (fan - 1) * 4, CHANNEL, 4)
    register = REGISTER + fan - 4
    descriptor = bytes.fromhex("00 00 0c 14 00 00") + bytes([fan + 15]) + bytes(9)
    cpu.mem_write(CHANNEL + 0x30, descriptor)
    history = HISTORY + (fan - 4) * 4
    store(cpu, register, 42)
    # Per-invocation witnesses. Seeing the same duty or seeing a lock clear later
    # must never reclassify a native exceptional selection as ordinary.
    witnessed: list[int] = []
    writes: list[tuple[int, int]] = []

    def exclude(machine: Uc, pc: int, size: int, data: object) -> None:
        """Retain the native exceptional or different-unit branch until this issue completes."""
        witnessed.append(pc)
        hold.exclude()

    def issue(machine: Uc, pc: int, size: int, data: object) -> None:
        """Substitute only an observed ordinary byte write to the selected fan."""
        operand = machine.reg_read(UC_ARM_REG_R1)
        if operand > 255:
            hold.exclude()
            return
        selected = hold.select(
            tick, operand, mode=read(machine, 0xC0A7C, 4), history=read(machine, history, 4),
            group=read(machine, CHANNEL + GROUP), ceiling=read(machine, CHANNEL + 0x61),
            descriptor=bytes(machine.mem_read(CHANNEL + 0x30, 16)),
            register_offset=machine.reg_read(UC_ARM_REG_R12),
            resolved_bank=machine.reg_read(UC_ARM_REG_R3), mapped_bank=read(machine, FAN_BANK_SLOT, 4), prior_register=machine.reg_read(UC_ARM_REG_R2), record_id=CHANNEL,
        )
        if selected != operand:
            machine.reg_write(UC_ARM_REG_R1, selected)

    def record_write(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Count each ARM store in the emulated register bank, including repeated writes."""
        assert size == 1
        writes.append((address, value))

    if enabled is not None:
        for pc in EXCLUDED_SELECTIONS:
            cpu.hook_add(UC_HOOK_CODE, exclude, begin=pc, end=pc)
        cpu.hook_add(UC_HOOK_CODE, issue, begin=RAW_OPERAND, end=RAW_OPERAND)
    cpu.hook_add(UC_HOOK_MEM_WRITE, record_write, begin=REGISTER - 3, end=REGISTER + 10)
    cases = (
        (0, 93, "ordinary", 93, 93), (1000, 86, "ordinary", 86, 93),
        (2000, 87, "pulse", 87, 93), (5999, 86, "ordinary", 86, 93),
        (6000, 87, "ordinary", 87, 87), (6001, 150, "ordinary", 150, 150),
        (6500, 149, "ordinary", 149, 150), (6700, 149, "fault", 160, 160),
        (6800, 149, "manual-release", 149, 149), (6900, 149, "zero", 0, 0),
        (7000, 93, "ordinary", 93, 93), (7500, 86, "ordinary", 86, 93),
        (7700, 86, "skip", 86, None), (7800, 86, "ordinary", 86, 86),
        (7900, 85, "reject", 85, None), (8000, 85, "ordinary", 85, 85),
        (8100, 84, "noop", 84, None), (8200, 84, "ordinary", 84, 84),
        (8300, 83, "ordinary", 83, 84), (8400, 70, "ordinary", 70, 70),
        (8500, 93, "ordinary", 93, 93), (8600, 86, "ordinary", 86, 93),
        (8700, 86, "manual-release", 86, 86), (8800, 85, "ordinary", 85, 85),
        (8900, 166, "ordinary", 166, 166), (9000, 160, "ordinary", 160, 166),
        (9100, 160, "fault", 160, 160), (9200, 159, "ordinary", 159, 159),
        (9300, 158, "ordinary", 158, 159), (9400, 155, "redirect", 155, 155),
        (9500, 154, "ordinary", 154, 154),
        (9600, 93, "ordinary", 93, 93), (9700, 87, "ordinary", 87, 93),
        (9800, 86, "late-ceiling", 86, 86), (9900, 85, "ordinary", 85, 85),
        (10000, 150, "ordinary", 150, 150), (10100, 148, "ordinary", 148, 150),
        (10200, 146, "global-local", 145, 145), (10300, 144, "ordinary", 144, 144),
    )
    observations: list[tuple[int, ...]] = []
    for tick, demand, mode, native, held in cases:
        witnessed.clear()
        writes.clear()
        if mode == "pulse":
            deliver_event(cpu, FIRST_ID, 1)
            deliver_event(cpu, FIRST_ID, 0)
        store(cpu, GLOBAL_RECORD + FLAGS, 0x1000, 2)
        store(cpu, CHANNEL + FLAGS, 0x200 if mode == "zero" else 0, 2)
        store(cpu, FAULT_COUNT, int(mode == "fault"))
        store(cpu, CHANNEL + 0x61, 0)
        store(cpu, CHANNEL + GROUP, demand)
        store(cpu, 0xC0A7C, 1, 4)
        cpu.mem_write(CHANNEL + 0x30, descriptor)
        if mode == "manual-release":
            set_manual_duty(cpu, CHANNEL, native)
        if mode == "global-local":
            set_manual_duty(cpu, CHANNEL, 147)
            set_manual_duty(cpu, GLOBAL_RECORD, 145)
        prior = read(cpu, register)
        cpu.reg_write(UC_ARM_REG_R6, fan - 1)
        if enabled is not None:
            hold.begin(fan)
        execute(cpu, 0xE10004, 0xE107F0)
        result_slot = cpu.reg_read(UC_ARM_REG_SP) + 16
        store(cpu, result_slot, 0xBAD, 4)
        assert read_report(cpu, fan) == native
        if mode == "manual-release":
            store(cpu, CHANNEL + FLAGS, 0, 2)  # release after stock selected the manual value
        if mode == "skip":
            store(cpu, CHANNEL + FLAGS, 0x800, 2)
            store(cpu, 0xC0A7C, 0, 4)
        if mode == "reject":
            store(cpu, CHANNEL + 0x33, 0)
        if mode == "noop":
            store(cpu, CHANNEL + 0x32, 0)
        if mode == "redirect":
            store(cpu, CHANNEL + 0x36, fan + 16)
        if mode == "late-ceiling":
            store(cpu, CHANNEL + 0x61, 90)
        execute(cpu, 0xE107F0, 0xE10940)
        if writes and enabled is not None:
            hold.finish()
        target = register + int(mode == "redirect")
        expected = [] if held is None else [(target, held if enabled and fan >= 4 else native)]
        assert writes == expected, (fan, tick, mode, writes, expected, witnessed)
        assert read(cpu, register) == (expected[0][1] if expected and target == register else prior)
        assert read(cpu, history, 4) == read(cpu, CHANNEL + CACHE) == read_report(cpu, fan) == native
        observations.append((read(cpu, result_slot, 4), read(cpu, CHANNEL + 0x5A),
                             read(cpu, history, 4), read_report(cpu, fan), len(writes)))
    print(f"fan {fan} enabled={enabled}: {len(cases)} native output passes matched expectations")

    # Drive the complete grouped-output call with the two archived PCIe curve
    # pieces. Native arbitration supplies the group byte and winning sensor.
    configure_group(cpu, captured_pieces())
    for address in (0xC8AB4, 0xC8AB8):
        store(cpu, address, 1, 4)
    cpu.reg_write(UC_ARM_REG_SP, 0x90000)
    messages: list[int] = []

    def observe_message(machine: Uc, pc: int, size: int, data: object) -> None:
        """Read the commanded duty sent by the native notification builder."""
        messages.append(read(machine, machine.reg_read(UC_ARM_REG_R3) + 2, 2))

    cpu.hook_add(UC_HOOK_CODE, observe_message, begin=0xE109D4, end=0xE109D4)
    curves = (
        (11000, 29, 31, 93, 93, 33), (12000, 28, 31, 86, 93, 33),
        (13000, 28, 34, 94, 94, 36), (14000, 28, 31, 86, 94, 33),
        (18999, 28, 31, 86, 94, 33), (19000, 28, 31, 86, 86, 33),
    )
    for tick, pci3, pci6, native, held, winner in curves:
        witnessed.clear()
        writes.clear()
        messages.clear()
        for record, temperature in zip(ZONE_RECORDS, (pci3, pci6), strict=True):
            store(cpu, record + 0x82, temperature * 100, 2)
        if enabled is not None:
            hold.begin(fan)
        execute(cpu, 0xE15420, 0xE1542C, instruction_limit=80000)
        assert writes == [(register, held if enabled and fan >= 4 else native)], (fan, tick, writes)
        if enabled is not None:
            hold.finish()
        assert read(cpu, CHANNEL + GROUP) == read(cpu, history, 4) == read_report(cpu, fan) == native
        assert read(cpu, CHANNEL + 0x5E, 2) == winner
        assert messages == [native] and read(cpu, 0xC8A70, 4) == native
        observations.append((winner, read(cpu, CHANNEL + GROUP), read(cpu, CHANNEL + CACHE),
                             read(cpu, history, 4), messages[0], read(cpu, 0xC8A70, 4), len(writes)))
    print(f"fan {fan} enabled={enabled}: PCI 3/6 winners, register, notification and pass maximum matched")
    return observations


def check_limits(program: ArmProgram) -> None:
    """Exercise frozen and discontinuous clocks, boundary settings and channel independence."""
    hold = BoundedHold(program)
    assert not hold.configure(5001)
    assert not hold.configure((1 << 32) + 5000)
    assert [hold.issue(4, i, d) for i, d in enumerate((93, 86))] == [93, 86]
    assert hold.configure(5000)
    assert hold.issue(4, 0, 93) == 93 and hold.issue(4, 100, 86) == 93
    for invalid_duration in (1 << 32, 5000 - (1 << 32), 0xFFFFFFFF):
        assert not hold.configure(invalid_duration)
    assert hold.configure(5000)
    assert hold.issue(4, 5099, 86) == 93 and hold.issue(4, 5100, 86) == 86
    assert hold.issue(4, 5101, 93) == 93 and hold.issue(4, 5102, 86) == 93
    assert hold.configure(0) and hold.configure(5000)
    assert hold.issue(4, 5103, 86) == 86
    hold.invalidate()
    assert hold.issue(4, 0, 93) == 93
    assert [hold.issue(4, 0, 86) for _ in range(6)] == [93] * 5 + [86]
    # A running clock also observes the issue budget. Exercise either side
    # of the cadence where five intervals and the deadline coincide.
    for interval_ms, expected_ms in ((200, 1000), (999, 4995), (1000, 5000), (1200, 6000), (2000, 6000)):
        hold.invalidate()
        assert hold.issue(4, 0, 93) == 93
        for elapsed_ms in range(0, expected_ms + 1, interval_ms):
            duty = hold.issue(4, 1 + elapsed_ms, 86)
            assert duty == (86 if elapsed_ms == expected_ms else 93), (interval_ms, elapsed_ms, duty)
        assert hold.issue(4, 2 + expected_ms, 100) == 100
    hold.invalidate()
    assert hold.issue(4, 50, 160) == 160 and hold.issue(4, 49, 153) == 153
    assert hold.issue(4, 11000, 146) == 146
    assert hold.issue(5, 11000, 85) == 85
    assert hold.issue(4, 11001, 140) == 146
    assert hold.configure(0) and hold.configure(5000)
    assert hold.issue(4, 11002, 140) == 140
    boundary = 1 << 32
    assert hold.issue(6, boundary - 3000, 93) == 93
    assert hold.issue(6, boundary - 2000, 86) == 93
    assert hold.issue(6, boundary + 2999, 88) == 93
    assert hold.issue(6, boundary + 3000, 86) == 86
    # Abandoned work never requires a cleanup call. Fan 4 remains independent.
    assert hold.issue(5, 12000, 93) == 93
    hold.begin(5)
    assert hold.select(12500, 86, mode=1, history=86, group=86, ceiling=0,
                       descriptor=fan_descriptor(5), register_offset=20, prior_register=93, record_id=5) == 93
    assert hold.issue(5, 12600, 86) == 86
    hold.begin(5)
    assert hold.select(12700, 145, mode=1, history=145, group=145, ceiling=0,
                       descriptor=fan_descriptor(5), register_offset=20, prior_register=86, record_id=5) == 145
    assert hold.issue(5, 12800, 140) == 140
    hold.begin(5)
    hold.finish()  # success on an unrelated operation that never reached select
    assert hold.issue(5, 12900, 135) == 135
    hold.begin(5)
    assert hold.select(13000, 130, mode=1, history=130, group=130, ceiling=0,
                       descriptor=fan_descriptor(5), register_offset=20, prior_register=135, record_id=5) == 135
    assert hold.configure(0) and hold.configure(5000)
    hold.finish()
    assert hold.issue(5, 13100, 130) == 130
    # An unexpected second selection before completion must not reuse staged data.
    hold.begin(5)
    for tick, native, expected in ((13200, 126, 130), (13201, 125, 125)):
        assert hold.select(tick, native, mode=1, history=native, group=native, ceiling=0,
                           descriptor=fan_descriptor(5), register_offset=20, prior_register=130, record_id=5) == expected
    hold.finish()
    assert hold.issue(5, 13300, 124) == 124
    assert hold.select(13400, 118, mode=1, history=118, group=118, ceiling=0,
                       descriptor=fan_descriptor(5), register_offset=20, prior_register=124, record_id=5) == 118
    assert hold.issue(5, 13500, 119) == 124
    for final_tick, expected in ((5999, 93), (6000, 86), (6001, 86)):
        hold.invalidate()
        assert hold.issue(4, 0, 93) == 93
        assert hold.issue(4, 1000, 85) == 93
        assert hold.issue(4, final_tick, 86) == expected
    print("partial rebound 85 to 86 with 93 held: issued 93 before expiry, 86 at and after expiry")
    print("duration rejection, default-off, disable/re-enable, channel isolation and clock bounds passed")


def check_register_identity(program: ArmProgram) -> None:
    """A changed descriptor or destination must issue native duty and discard the hold."""
    hold = BoundedHold(program)
    assert hold.configure(5000)
    for fan in (4, 5, 6):
        descriptor = fan_descriptor(fan)
        offset = 15 + fan
        cases = [(descriptor, offset - 1), (descriptor, offset + 1), (descriptor, offset + 256)]
        for bit in range(128):
            changed = bytearray(descriptor)
            changed[bit // 8] ^= 1 << (bit % 8)
            cases.append((bytes(changed), offset))
        for index, (raw, target) in enumerate(cases):
            tick = index * 4
            assert hold.issue(fan, tick, 93) == 93
            assert hold.issue(fan, tick + 1, 86) == 93
            hold.begin(fan)
            issued = hold.select(tick + 2, 86, mode=1, history=86, group=86, ceiling=0,
                                 descriptor=raw, register_offset=target, prior_register=93, record_id=fan)
            assert issued == 86, (fan, index, issued)
            hold.finish()
            hold.replay_registers[fan] = issued
            assert hold.issue(fan, tick + 3, 80) == 80
    print("393 descriptor and register mismatches issued native demand and discarded pending holds")


def check_clock_reads(program: ArmProgram) -> None:
    """Force a word carry between reads and count all clock accesses on bypass routes.

    Args:
        program: Compiled policy to run against the synthetic two-word clock.
    """
    hold = BoundedHold(program)
    assert hold.configure(5000)
    assert hold.issue(4, 4294965, 93) == 93
    reads: list[int] = []

    def carry(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Advance the clock across its low-word carry on the final high-word read."""
        reads.append(address - hold.clock)
        assert size == 4
        if len(reads) == 4:
            machine.mem_write(hold.clock, (1 << 32 | 7).to_bytes(8, "little"))

    watch = hold.cpu.hook_add(UC_HOOK_MEM_READ, carry, begin=hold.clock, end=hold.clock + 7)
    hold.cpu.ctl_flush_tb()
    carried = hold.issue(4, 4294967, 86)
    assert carried == 86, (carried, reads)
    assert reads == [0, 4, 0, 4]
    reads.clear()
    assert hold.issue(4, 4294968, 86, ordinary=False) == 86
    assert hold.issue(3, 4294968, 60) == 60
    assert hold.configure(0) and hold.issue(4, 4294968, 88) == 88
    assert reads == []
    hold.cpu.hook_del(watch)
    assert hold.configure(5000) and hold.issue(4, 4294969, 86) == 86
    print("clock carry issued native after four reads; exceptional, front and disabled routes read no clock")


def check_decision_cost(program: ArmProgram) -> None:
    """Count guest instructions in policy calls on representative output paths.

    Args:
        program: Compiled ARM policy from the current qualification build.
    """
    hold = BoundedHold(program)
    count = 0

    def count_instruction(machine: Uc, pc: int, size: int, data: object) -> None:
        """Count instructions visited within the policy's executable page."""
        nonlocal count
        count += 1

    hold.cpu.hook_add(UC_HOOK_CODE, count_instruction, begin=hold.code,
                      end=hold.code + len(program.code) - 1)
    hold.cpu.ctl_flush_tb()
    for label, tick, demand, expected in (
        ("disabled", 0, 93, 93), ("seed", 0, 93, 93), ("first down", 1000, 86, 93),
        ("pending", 2000, 87, 93), ("expiry", 6000, 86, 86), ("rise", 6100, 150, 150),
        ("fault", 6200, 160, 160), ("recovery", 6300, 145, 145),
    ):
        if label == "seed":
            assert hold.configure(5000)
        count = 0
        active = hold.begin(4)
        start_cost = count
        assert active == (label != "disabled")
        output = demand
        if active and label != "fault":
            output = hold.select(tick, demand, mode=1, history=demand, group=demand, ceiling=0,
                                 descriptor=fan_descriptor(4), register_offset=19, prior_register=previous, record_id=4)
            hold.finish()
        assert output == expected
        previous = output
        print(f"policy instructions {label}: begin={start_cost}, select and finish={count-start_cost}")

    hold.invalidate()
    record = 0x192000
    previous = 93
    for label, tick, demand, expected in (
        ("seed", 0, 93, 93), ("hold", 1000, 86, 93), ("rise", 2000, 150, 150),
        ("expiry start", 3000, 145, 150), ("expiry", 8000, 145, 145),
    ):
        count = 0
        assert hold.begin_sampled(4)
        begin_cost = count
        for kind, value in enumerate((demand, 0, 0, 12, 20, 0)):
            hold.capture_sample(kind, 0 if kind == 2 else record, value)
        capture_cost = count - begin_cost
        output = hold.select_sampled(tick, demand, record_id=record, descriptor_address=record + 0x30,
                                     mode=1, history=demand, register_offset=19, resolved_bank=0x30000,
                                     mapped_bank=0x30000, prior_register=previous)
        hold.finish()
        assert output == expected
        previous = output
        print(f"sampled instructions {label}: begin={begin_cost}, capture={capture_cost}, "
              f"select and finish={count - begin_cost - capture_cost}, total={count}")


def check_silent_pass_timing(program: ArmProgram) -> None:
    """Verify that moving one unobservable pass changes the fate of the final dip.

    Args:
        program: Compiled bounded policy used for each rear fan.
    """
    for workload in ("cuda/load", "qwen/inference"):
        series = [samples for name, _, samples in traces() if name == workload]
        schedules = [workload_schedule(series, at_expiry=expiry) for expiry in (False, True)]
        assert sum(a != b for a, b in zip(*schedules, strict=True)) == 1
        for at_expiry, schedule in zip((False, True), schedules, strict=True):
            policy = BoundedHold(program)
            assert policy.configure(5000)
            transitions = []
            for fan in (4, 5, 6):
                outputs = [policy.issue(fan, tick, demand) for tick, demand in schedule]
                assert all(output >= demand for output, (_, demand) in zip(outputs, schedule, strict=True))
                transitions.append(sum(a != b for a, b in zip(outputs, outputs[1:])))
            native = len(changes(series[0]))
            expected = native if at_expiry else native - 2
            assert transitions == [expected] * 3
            print(f"{workload} shared edge times, silent pass at "
                  f"{'expiry' if at_expiry else 'mid-dip'}: {native} -> {expected} per fan")


def main() -> None:
    """Run the compiled candidate through the stock selector and captured ordinary traces."""
    image = Path(sys.argv[1]).read_bytes()
    if not __debug__:
        raise RuntimeError("qualification requires Python assertions to be enabled")
    with tempfile.TemporaryDirectory() as name:
        program = compile_policy(Path(name))
        worker = BoundedHold(program)
        print(f"standalone ARM policy: {len(program.code)} text bytes, {worker.bank_size} state bytes, "
              f"{worker.scratch_size} pass-local bytes")
        check_silent_pass_timing(program)
        check_limits(program)
        check_register_identity(program)
        check_clock_reads(program)
        check_decision_cost(program)
        for fan in (3, 4, 5, 6):
            stock = check_output(image, program, fan, None)
            for enabled in (False, True):
                assert check_output(image, program, fan, enabled) == stock
        for label, fan, samples in traces():
            periods = {"passive": (2.71, 5.42), "cuda/load": (2.71, 5.36),
                       "qwen/inference": (5.36, 5.42)}
            if label not in periods:
                continue
            for period in periods[label]:
                hold = BoundedHold(program)
                assert hold.configure(5000)
                sampled_hold = BoundedHold(program)
                assert sampled_hold.configure(5000)
                record = 0x192000 + (fan - 4) * 0x400
                previous_demand = previous_output = samples[0][1]
                falls_on_rise = 0

                def update(channel: int, now: float, demand: int) -> int:
                    """Run the C policy on an assumed ordinary update of the capture."""
                    nonlocal previous_demand, previous_output, falls_on_rise
                    output = hold.issue(channel, round(now * 1000), demand)
                    assert sampled_hold.begin_sampled(channel)
                    for kind, value in enumerate((demand, 0, 0, 12, 20, 0)):
                        sampled_hold.capture_sample(kind, 0 if kind == 2 else record, value)
                    direct = sampled_hold.select_sampled(round(now * 1000), demand, record_id=record,
                                                         descriptor_address=record + 0x30, mode=1, history=demand,
                                                         register_offset=15 + channel, resolved_bank=0x30000,
                                                         mapped_bank=0x30000, prior_register=previous_output)
                    assert direct == output, (label, channel, now, demand, direct, output)
                    sampled_hold.finish()
                    if demand > previous_demand and output < previous_output:
                        falls_on_rise += 1
                    previous_demand, previous_output = demand, output
                    assert demand <= output <= demand + 8
                    return output
                result = replay(samples, fan, period, 5, update=update)
                assert result is not None and result.max_deficit == 0
                print(f"{label} fan {fan} grid {period}s: {len(changes(samples))} -> "
                      f"{result.transitions} transitions; mean extra {result.extra_duty_pp:.3f} pp; falls on rise {falls_on_rise}")
        print("direct ARM sampled decision matched every ordinary replay issue on all 18 channel grids")


if __name__ == "__main__":
    main()
