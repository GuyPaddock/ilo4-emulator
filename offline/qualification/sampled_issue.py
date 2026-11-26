"""Observe stock fan-worker register results for the offline hold policy."""

from collections.abc import Callable
from itertools import permutations

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ, UC_PROT_EXEC, UC_PROT_READ, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R12, UC_ARM_REG_SP)

from bounded_arm import ArmProgram, BoundedHold
from bounded_output import EXCLUDED_SELECTIONS, RAW_OPERAND
from fault_reactions import make_reaction_fixture
from integration import CACHE, CHANNEL, FAULT_COUNT, GROUP, HISTORY, TABLE, execute, read, set_manual_duty, store
from stock_tail import FAN_BANK_SLOT


# Each PC follows the stock load or combine that supplies the named operand.
GROUP_LOAD = 0xE10058
CEILING_LOAD = 0xE10410
CLASS_LOAD = 0xE0FBBC
BANK_TYPE_LOAD = 0xDFCC90
CEILING_ADDRESS = 0xE1040C
FLAGS_COMBINED = 0xDFCD18
OPERANDS = {GROUP_LOAD: UC_ARM_REG_R5, CEILING_LOAD: UC_ARM_REG_R0,
            CLASS_LOAD: UC_ARM_REG_R0, BANK_TYPE_LOAD: UC_ARM_REG_R12,
            FLAGS_COMBINED: UC_ARM_REG_R5}

SAMPLE_KINDS = {pc: index for index, pc in enumerate((GROUP_LOAD, CEILING_ADDRESS, CEILING_LOAD,
                                                      CLASS_LOAD, BANK_TYPE_LOAD, FLAGS_COMBINED))}


class SampledFields:
    """One channel selection's register results, scoped to its native ARM frames."""

    def __init__(self, frame: int, policy: BoundedHold) -> None:
        """Associate register observations with one selector frame."""
        self.frame = frame
        self.policy = policy

    def capture(self, cpu: Uc, pc: int) -> bool:
        """Ignore calls on other frames; reject duplicate or mixed-source samples."""
        depth = 0
        caller = None
        if pc == CLASS_LOAD:
            depth, caller = 32, 0xE1090C
        elif pc in (BANK_TYPE_LOAD, FLAGS_COMBINED):
            depth, caller = 56, 0xE0FC00
        if cpu.reg_read(UC_ARM_REG_SP) + depth != self.frame or (
                caller is not None and cpu.reg_read(UC_ARM_REG_LR) != caller):
            return False
        source = 0
        if pc != CEILING_LOAD:
            source = cpu.reg_read(UC_ARM_REG_R5 if pc == CLASS_LOAD else UC_ARM_REG_R0)
            if depth:
                source -= 0x30
        value = cpu.reg_read(OPERANDS[pc]) if pc in OPERANDS else 0
        self.policy.capture_sample(SAMPLE_KINDS[pc], source, value)
        return True


def check_capture_order(program: ArmProgram) -> None:
    """Only the complete native load sequence for this record may return a group byte."""
    policy = BoundedHold(program)
    record = 0x192000
    values = (86, 0, 0, 12, 20, 0)
    ordered = tuple(range(len(values)))

    def feed(kinds: tuple[int, ...]) -> int:
        """Start a new pass, submit its samples and return its observable eligibility."""
        policy.reset_samples()
        for kind in kinds:
            policy.capture_sample(kind, 0 if kind == 2 else record, values[kind])
        return policy.sampled_group(record)

    for sequence in permutations(ordered):
        assert feed(sequence) == (86 if sequence == ordered else 256)
    for kind in ordered:
        assert feed(ordered[:kind] + ordered[kind + 1:]) == 256
        assert feed(ordered[:kind] + (kind,) + ordered[kind:]) == 256
    assert feed(ordered) == 86 and policy.sampled_group(record + 4) == 256
    print(f"compiled sample state {policy.sample_size} bytes: 720 orderings, six omissions and six duplicates checked")


def check_sampled_decision(program: ArmProgram) -> None:
    """Rejected operands pass through intact, consume samples and cannot seed a later hold."""
    policy = BoundedHold(program)
    assert policy.configure(5000)
    source = 0x192000
    ordinary = dict(record_id=source, descriptor_address=source + 0x30, mode=1, history=86,
                    register_offset=19, prior_register=93, resolved_bank=0x30000, mapped_bank=0x30000)

    def capture(group: int) -> None:
        """Submit the six ordinary fan 4 values for a single record."""
        for kind, value in enumerate((group, 0, 0, 12, 20, 0)):
            policy.capture_sample(kind, 0 if kind == 2 else source, value)

    for override in (dict(mode=2), dict(history=85), dict(register_offset=20), dict(record_id=source + 4),
                     dict(descriptor_address=source + 0x31), dict(mapped_bank=0), dict(resolved_bank=1),
                     dict(prior_register=256), dict()):
        assert policy.begin_sampled(4)
        capture(93)
        assert policy.select_sampled(0, 93, **(ordinary | dict(history=93))) == 93
        policy.finish()
        assert policy.begin_sampled(4)
        capture(86)
        operand = 86 if override else 0x10056
        assert policy.select_sampled(1000, operand, **(ordinary | override)) == operand
        assert policy.sampled_group(source) == 256
        policy.finish()
        assert policy.begin_sampled(4)
        capture(86)
        assert policy.select_sampled(2000, 86, **ordinary) == 86
        policy.finish()
    policy.begin_sampled(4)
    capture(86)
    assert policy.sampled_group(source) == 86
    policy.begin_sampled(5)
    assert policy.sampled_group(source) == 256
    print("direct sampled decision: nine invalid inputs passed native operands, consumed samples, "
          "and left the next pass unseeded; channel entry discarded abandoned samples")


def run_shared_selection(cpu: Uc, capture: Callable[[Uc, int, int, object], None], end: int,
                         *, start: int = 0xE10004) -> None:
    """Pause stock for each observation so the compiled code runs on the same CPU."""
    sites = (*OPERANDS, CEILING_ADDRESS, *EXCLUDED_SELECTIONS)
    stopped = False

    def pause(machine: Uc, pc: int, size: int, data: object) -> None:
        nonlocal stopped
        stopped = True
        machine.emu_stop()

    hooks = [cpu.hook_add(UC_HOOK_CODE, pause, begin=pc, end=pc) for pc in sites]
    pc = start
    try:
        for _ in range(64):
            stopped = False
            cpu.ctl_flush_tb()
            cpu.emu_start(pc, end, count=10000)
            pc = cpu.reg_read(UC_ARM_REG_PC)
            if pc == end:
                return
            if not stopped or pc not in sites:
                raise AssertionError(f"unexpected native selection stop {pc:#x}")
            capture(cpu, pc, 4, None)
            if cpu.reg_read(UC_ARM_REG_PC) != pc:
                raise AssertionError("policy failed to restore native PC")
            # Execute the observed instruction exactly once on resumption.
            hook_index = sites.index(pc)
            cpu.hook_del(hooks[hook_index])
            cpu.ctl_flush_tb()
            cpu.emu_start(pc, end, count=1)
            hooks[hook_index] = cpu.hook_add(UC_HOOK_CODE, pause, begin=pc, end=pc)
            pc = cpu.reg_read(UC_ARM_REG_PC)
        raise AssertionError("worker exceeded the scalar observation budget")
    finally:
        for hook in hooks:
            cpu.hook_del(hook)


def check_sampled_issue(image: bytes, program: ArmProgram) -> None:
    """Record actual writes across a stable-bank retirement, ceiling edits and manual entry."""
    check_capture_order(program)
    check_sampled_decision(program)
    for scenario in ("ordinary", "retired", "late ceiling", "existing ceiling", "manual",
                     "unread byte", "mixed records", "fan fault", "reject", "no issue"):
        stock_reports: list[tuple[int, int, int, int]] = []
        for enabled, shared in ((False, False), (True, False), (True, True)):
            reports: list[tuple[int, int, int, int]] = []
            run = make_reaction_fixture(image, False)
            cpu = run.cpu
            policy = BoundedHold(program, stock_cpu=cpu if shared else None)
            stack_depths: list[int] = []
            if shared:
                policy.reserve_worker_frame(0x1C2000)
                policy.initialize()
                cpu.mem_protect(0xDEC000, 0xAD000, UC_PROT_READ | UC_PROT_EXEC)

                def check_policy_access(machine: Uc, access: int, address: int, size: int,
                                       value: int, data: object) -> None:
                    """Check policy loads and stores against the exact fixture allocations."""
                    if not policy.code <= machine.reg_read(UC_ARM_REG_PC) < policy.code + len(program.code):
                        return
                    if policy.stack - 32 <= address < address + size <= policy.stack:
                        if access != UC_MEM_READ:
                            stack_depths.append(policy.stack - address)
                        return
                    if access == UC_MEM_READ and any(base <= address < address + size <= base + length
                            for base, length in ((policy.issue_inputs, 36), (policy.clock, 8),
                                                 (policy.code, len(program.code)))):
                        return
                    if not any(base <= address < address + size <= base + size_limit for base, size_limit in (
                            (policy.bank, policy.bank_size), (policy.scratch, policy.scratch_size),
                            (policy.samples, policy.sample_size))):
                        raise AssertionError(f"unexpected shared policy data access at {address:#x}")

                cpu.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, check_policy_access)
            assert policy.configure(5000)
            samples: SampledFields
            excluded: list[int] = []
            alternate = 0x19D000
            record = 0x192000
            cpu.mem_write(record, bytes(cpu.mem_read(CHANNEL, 0x90)))
            store(cpu, TABLE + 3 * 4, record, 4)

            def capture(machine: Uc, pc: int, size: int, data: object) -> None:
                """Retain native register results and latch exceptional branches for this pass."""
                if pc not in EXCLUDED_SELECTIONS:
                    samples.capture(machine, pc)
                if scenario == "mixed records" and index == 1:
                    if pc == GROUP_LOAD:
                        store(machine, TABLE + 3 * 4, alternate, 4)
                    elif pc == CEILING_LOAD:
                        store(machine, TABLE + 3 * 4, record, 4)
                if pc in EXCLUDED_SELECTIONS:
                    excluded.append(pc)

            def record_completion(machine: Uc) -> None:
                """Keep each native completion's history, cached PWM, sticky flags and return status."""
                reports.append((read(machine, HISTORY, 4), read(machine, record + CACHE),
                                read(machine, record + 0x5A, 2), read(machine, machine.reg_read(UC_ARM_REG_SP) + 16, 4)))

            def finish_dispatch() -> None:
                """Return status and surviving store operands come from the same stock call."""
                if shared:
                    assert cpu.reg_read(UC_ARM_REG_PC) == 0xE1090C
                    address = (cpu.reg_read(UC_ARM_REG_R3) + cpu.reg_read(UC_ARM_REG_R12)) & 0xFFFFFFFF
                    policy.complete_issue(cpu.reg_read(UC_ARM_REG_R0), address, cpu.reg_read(UC_ARM_REG_R2))
                execute(cpu, 0xE1090C, 0xE10940)
                record_completion(cpu)

            for pc in (() if shared else (*OPERANDS, CEILING_ADDRESS, *EXCLUDED_SELECTIONS)):
                cpu.hook_add(UC_HOOK_CODE, capture, begin=pc, end=pc)
            no_store_test = scenario in ("reject", "no issue")
            for index, demand in enumerate((93, 86, 86, 85 if no_store_test else 100)):
                policy.begin_sampled(4)
                samples = SampledFields(cpu.reg_read(UC_ARM_REG_SP), policy)
                excluded.clear()
                store(cpu, record + GROUP, demand)
                if scenario == "fan fault":
                    store(cpu, FAULT_COUNT, int(index == 2))
                if index == 1 and scenario == "mixed records":
                    cpu.mem_write(alternate, bytes(cpu.mem_read(record, 0x90)))
                if index == 1 and scenario in ("existing ceiling", "mixed records"):
                    store(cpu, record + 0x61, 90)
                if index == 1 and scenario == "manual":
                    set_manual_duty(cpu, record, demand)
                if index == 2 and scenario == "manual":
                    store(cpu, record + 0x58, 0, 2)
                if index == 1 and scenario == "unread byte":
                    store(cpu, record + 0x3F, 1)
                cpu.reg_write(UC_ARM_REG_R6, 3)
                if no_store_test:
                    field = record + (0x33 if scenario == "reject" else 0x32)
                    store(cpu, field, 0 if index == 2 else (20 if scenario == "reject" else 12))
                end = 0xE1090C if no_store_test and index == 2 else RAW_OPERAND
                if shared:
                    run_shared_selection(cpu, capture, end)
                else:
                    execute(cpu, 0xE10004, end)
                if end != RAW_OPERAND:
                    finish_dispatch()
                    assert len(run.writes) == 2
                    assert read(cpu, cpu.reg_read(UC_ARM_REG_SP) + 16, 4) == int(scenario == "reject")
                    continue
                operand = cpu.reg_read(UC_ARM_REG_R1)
                if index == 1 and scenario == "retired":
                    cpu.mem_write(alternate, bytes(cpu.mem_read(record, 0x90)))
                    store(cpu, TABLE + 3 * 4, alternate, 4)
                    cpu.mem_unmap(record, 4096)
                    record = alternate
                if index == 1 and scenario == "late ceiling":
                    store(cpu, record + 0x61, 90)
                if scenario == "mixed records" and index == 1:
                    assert policy.sampled_group(record) == 256
                if enabled:
                    bank = cpu.reg_read(UC_ARM_REG_R3)
                    offset = cpu.reg_read(UC_ARM_REG_R12)
                    record_id = cpu.reg_read(UC_ARM_REG_R0) - 0x30
                    # No channel memory access here. Test only the no-ceiling,
                    # raw-byte route and the six bytes consumed on that route.
                    descriptor_ptr = cpu.reg_read(UC_ARM_REG_R0)
                    mapped = read(cpu, FAN_BANK_SLOT, 4)
                    if not excluded:
                        operand = policy.select_sampled(index * 1000, operand, mode=read(cpu, 0xC0A7C, 4),
                                                        history=read(cpu, HISTORY, 4), register_offset=offset,
                                                        prior_register=cpu.reg_read(UC_ARM_REG_R2), record_id=record_id,
                                                        descriptor_address=descriptor_ptr, resolved_bank=bank,
                                                        mapped_bank=mapped)
                    else:
                        policy.exclude()
                    cpu.reg_write(UC_ARM_REG_R1, operand)
                execute(cpu, RAW_OPERAND, 0xE1090C)
                finish_dispatch()
                assert len(run.writes) == index + 1 - int(no_store_test and index == 3)
                assert read(cpu, cpu.reg_read(UC_ARM_REG_SP) + 16, 4) == 0
                if enabled and not shared:
                    policy.finish()
            native = [93, 86, 86, 90 if "ceiling" in scenario or scenario == "mixed records" else 100]
            if scenario == "fan fault":
                native[2] = 160
            if no_store_test:
                native = [93, 86, 85]
            expected = native.copy()
            if enabled and scenario not in ("existing ceiling", "manual", "mixed records"):
                expected[1] = 93
                if scenario in ("ordinary", "unread byte"):
                    expected[2] = 93
            assert run.writes == expected, (scenario, enabled, run.writes, expected)
            if not enabled:
                stock_reports = reports
            else:
                assert len(reports) == 4 and reports == stock_reports, (scenario, reports, stock_reports)
            if shared:
                assert stack_depths and max(stack_depths) <= 32
                print(f"shared CPU {scenario}: actual issues {run.writes}, deepest compiler frame write {max(stack_depths)}")
            else:
                print(f"register samples {scenario}, enabled={enabled}: actual issues {run.writes}")
