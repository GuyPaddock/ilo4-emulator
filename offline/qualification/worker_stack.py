"""Measure the native fan-worker stack at the ordinary raw PWM decision."""

import sys
import struct
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R12, UC_ARM_REG_SP)

from bounded_arm import ArmProgram, BoundedHold, compile_policy, fan_descriptor
from bounded_output import EXCLUDED_SELECTIONS, RAW_OPERAND
from curve_output import ZONE_RECORDS, captured_pieces
from fault_reactions import FIRST_ID, SECOND_ID, deliver_event, make_reaction_fixture
from integration import CACHE, GROUP, HISTORY, REGISTER, TABLE, execute, read, store
from sampled_issue import SampledFields, run_shared_selection
from stock_tail import FAN_BANK_SLOT
from rear_fan_handover import configure_rear_channels


def measure_worker(image: bytes, initial_sp: int, program: ArmProgram,
                   *, copy_issue_fields: bool = False) -> tuple[int, ...]:
    """Retain the outer frame while stock executes three ordinary PWM writes.

    Args:
        image: Digest-checked stock ELF.
        initial_sp: Synthetic fan-task entry stack pointer.
        program: Compiled selector to exercise on a private copy of the worker stack.
        copy_issue_fields: Place issue inputs and a copy of pass state below the saved registers.

    Returns:
        Stack depths at the mode decision and three raw assignments.
    """
    run = make_reaction_fixture(image, False)
    cpu = run.cpu
    configure_rear_channels(cpu, captured_pieces())
    cpu.reg_write(UC_ARM_REG_SP, initial_sp)
    depths: list[int] = []
    stack_low = initial_sp
    lowest_write_pc = 0

    def record_native_stack(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Measure stock writes in the stack window during the exercised fan pass."""
        nonlocal stack_low, lowest_write_pc
        if address < stack_low:
            stack_low = address
            lowest_write_pc = machine.reg_read(UC_ARM_REG_PC)

    cpu.hook_add(UC_HOOK_MEM_WRITE, record_native_stack, begin=initial_sp - 8192, end=initial_sp - 1)

    def observe(machine: Uc, pc: int, size: int, data: object) -> None:
        """Supply the semaphore result and measure the original instruction frames."""
        if pc == 0xE15114:
            machine.reg_write(UC_ARM_REG_R0, 0)
            machine.reg_write(UC_ARM_REG_PC, pc + 4)
        else:
            depths.append(initial_sp - machine.reg_read(UC_ARM_REG_SP))

    for pc in (0xE15114, 0xE151C4, RAW_OPERAND):
        cpu.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    execute(cpu, 0xE150D0, 0xE15414)
    for record, temperature in zip(ZONE_RECORDS, (2900, 3100), strict=True):
        store(cpu, record + 0x82, temperature, 2)
    execute(cpu, 0xE15420, 0xE1542C, instruction_limit=80000)
    if run.writes != [93] or tuple(depths) != (60, 188, 188, 188):
        raise AssertionError((run.writes, depths))
    observed = tuple(depths)
    policy = BoundedHold(program)
    if not policy.configure(5000) or policy.issue(4, 0, 93) != 93:
        raise AssertionError("initial ordinary issue failed")
    policy.begin(4)
    store(cpu, ZONE_RECORDS[0] + 0x82, 2800, 2)
    execute(cpu, 0xE15420, RAW_OPERAND, instruction_limit=80000)
    raw_sp = cpu.reg_read(UC_ARM_REG_SP)
    base = (initial_sp - 8192) & ~4095
    copied = bytes(cpu.mem_read(base, initial_sp - base))
    policy.cpu.mem_map(base, 0x3000)
    policy.cpu.mem_write(base, copied)
    regs = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
            UC_ARM_REG_R12, UC_ARM_REG_LR, UC_ARM_REG_CPSR)
    saved = struct.pack("<7I", *(cpu.reg_read(reg) for reg in regs))
    policy.cpu.mem_write(raw_sp - len(saved), saved)
    policy.stack = (raw_sp - len(saved)) & ~7
    owner_scratch = policy.scratch
    if copy_issue_fields:
        policy.issue_inputs = policy.stack - 40
        policy.scratch = policy.issue_inputs - policy.scratch_size
        policy.cpu.mem_write(policy.scratch, bytes(policy.cpu.mem_read(owner_scratch, policy.scratch_size)))
        policy.stack = policy.scratch & ~7
    writes: list[int] = []

    def track_stack(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Reject any selector write outside its measured frame on the copied stack."""
        if copy_issue_fields and policy.scratch <= address < address + size <= policy.scratch + policy.scratch_size:
            return
        if not policy.stack - 32 <= address < address + size <= policy.stack:
            raise AssertionError(("unexpected stack write", address, size))
        writes.append(address)

    policy.cpu.hook_add(UC_HOOK_MEM_WRITE, track_stack, begin=base, end=initial_sp - 1)
    policy.cpu.ctl_flush_tb()
    operand = cpu.reg_read(UC_ARM_REG_R1)
    held = policy.select(1000, operand, mode=1, history=operand, group=operand, ceiling=0,
                         descriptor=fan_descriptor(4), register_offset=19, prior_register=cpu.reg_read(UC_ARM_REG_R2),
                         record_id=4)
    if (held != 93 or operand != 86 or not writes or
            policy.cpu.mem_read(raw_sp - len(saved), len(saved)) != saved or
            policy.cpu.mem_read(raw_sp, initial_sp - raw_sp) != copied[raw_sp - base:]):
        raise AssertionError("selector crossed its boundary or failed to hold")
    if copy_issue_fields:
        policy.cpu.mem_write(owner_scratch, bytes(policy.cpu.mem_read(policy.scratch, policy.scratch_size)))
        policy.scratch = owner_scratch
    cpu.reg_write(UC_ARM_REG_R1, held)
    execute(cpu, RAW_OPERAND, 0xE1542C, instruction_limit=80000)
    if run.writes != [93, 93]:
        raise AssertionError(("stock continuation", run.writes))
    policy.finish()
    print(f"stack issue/pass copies={copy_issue_fields}: held 86 at 93 with saved caller words intact; deepest selector write "
          f"{initial_sp - min(writes)} bytes below task entry")
    print(f"stock writes in exercised worker path reached {initial_sp - stack_low} bytes below entry "
          f"at {lowest_write_pc:#x}")
    return observed


def sample_worker_channel(cpu: Uc, policy: BoundedHold, start: int, fan: int, tick: int) -> int:
    """Run a grouped selection through the byte issue using the stock register samples.

    Args:
        cpu: Shared test CPU stopped before the channel lookup.
        policy: Candidate with state in the fan task's reserved frame.
        start: Stock continuation from the preceding group or fan.
        fan: Expected rear channel after stock skips absent slots.
        tick: Synthetic elapsed time in milliseconds.

    Returns:
        The stock record pointer originally returned by the lookup.
    """
    execute(cpu, start, 0xE10010, instruction_limit=80000)
    for _ in range(3):
        if cpu.reg_read(UC_ARM_REG_R0):
            break
        execute(cpu, 0xE10010, 0xE10A28)
        execute(cpu, 0xE10A28, 0xE10010)
    record = cpu.reg_read(UC_ARM_REG_R0)
    assert record and cpu.reg_read(UC_ARM_REG_R6) + 1 == fan
    if not policy.begin_sampled(fan):
        execute(cpu, 0xE10010, RAW_OPERAND)
        return record
    fields = SampledFields(cpu.reg_read(UC_ARM_REG_SP), policy)
    def observe(machine: Uc, pc: int, size: int, data: object) -> None:
        """Deliver stock branch and operand observations to the compiled owner."""
        if pc in EXCLUDED_SELECTIONS:
            policy.exclude()
        else:
            assert fields.capture(machine, pc)

    run_shared_selection(cpu, observe, RAW_OPERAND, start=0xE10010)
    duty = policy.select_sampled(
        tick, cpu.reg_read(UC_ARM_REG_R1), record_id=record, descriptor_address=cpu.reg_read(UC_ARM_REG_R0),
        mode=read(cpu, 0xC0A7C, 4), history=read(cpu, HISTORY + (fan - 4) * 4, 4),
        register_offset=cpu.reg_read(UC_ARM_REG_R12), prior_register=cpu.reg_read(UC_ARM_REG_R2),
        resolved_bank=cpu.reg_read(UC_ARM_REG_R3), mapped_bank=read(cpu, FAN_BANK_SLOT, 4))
    cpu.reg_write(UC_ARM_REG_R1, duty)
    return record


def check_recycled_stack(image: bytes, program: ArmProgram, top: int, *, completed: bool, faults: bool,
                         sampled: bool) -> None:
    """Run grouped PWM selection and overlapping fault reactions across owner replacement.

    Args:
        image: Pinned stock application ELF.
        program: Compiled policy with explicit worker initialization.
        top: Synthetic aligned initial stack pointer.
        completed: Whether the predecessor recorded its final issued command.
        faults: Assert two native reaction sources across worker replacement.
        sampled: Collect stock register operands in the shared task activation.
    """
    run = make_reaction_fixture(image, False)
    cpu = run.cpu
    configure_rear_channels(cpu, captured_pieces())
    cpu.reg_write(UC_ARM_REG_SP, top)
    policy = BoundedHold(program, stock_cpu=cpu)
    for fan in (4, 5, 6):
        slot = TABLE + (fan - 1) * 4
        record = 0x192000 + (fan - 4) * 0x400
        cpu.mem_write(record, bytes(cpu.mem_read(read(cpu, slot, 4), 0x90)))
        store(cpu, slot, record, 4)
    # The 36-byte sampled form uses four bytes of alignment padding.
    bottom = policy.reserve_worker_frame(top)
    frame = top - bottom
    cpu.mem_write(bottom, bytes([0xA5]) * frame)

    def protect_owner(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Reject native stores into the reservation and policy stores outside its typed state."""
        pc = machine.reg_read(UC_ARM_REG_PC)
        if not (policy.code <= pc < policy.code + len(program.code)
                and bottom <= address < address + size <= policy.issue_inputs):
            raise AssertionError(("owner storage overlap", pc, address, size))

    owner_accesses: list[tuple[int, int, int]] = []

    def check_policy_access(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Check compiled accesses against their actual owner objects and aligned call frame."""
        if not policy.code <= machine.reg_read(UC_ARM_REG_PC) < policy.code + len(program.code):
            return
        if bottom <= address < top:
            owner_accesses.append((access, address, size))
        writable = ((policy.bank, policy.bank_size), (policy.scratch, policy.scratch_size),
                    (policy.samples, policy.sample_size), (policy.stack - 32, 32))
        for base, length in writable:
            if base <= address < address + size <= base + length:
                return
        if access == UC_MEM_READ:
            readable = ((policy.issue_inputs, 36 if sampled else 40), (policy.clock, 8),
                        (policy.code, len(program.code)))
            for base, length in readable:
                if base <= address < address + size <= base + length:
                    return
        raise AssertionError(("unowned candidate access", address, size))

    lowest_write = bottom

    def observe_depth(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Record the deepest guest store below the persistent reservation."""
        nonlocal lowest_write
        lowest_write = min(lowest_write, address)

    def complete_kernel_call(machine: Uc, pc: int, size: int, data: object) -> None:
        """Model successful semaphore calls and immediate return from the scheduler sleep."""
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_PC, pc + 4)

    cpu.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, check_policy_access)
    cpu.hook_add(UC_HOOK_MEM_WRITE, protect_owner, begin=bottom, end=top - 1)
    cpu.hook_add(UC_HOOK_MEM_WRITE, observe_depth, begin=0x1C0000, end=bottom - 1)
    rear_issues: list[tuple[int, int]] = []

    def record_issue(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Capture the channel and value of each native byte store in order."""
        assert size == 1
        rear_issues.append((4 + address - REGISTER, value))

    cpu.hook_add(UC_HOOK_MEM_WRITE, record_issue, begin=REGISTER, end=REGISTER + 2)
    clock_reads: list[int] = []

    def record_clock(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Count guest clock loads so disabled and protective issues can be checked."""
        clock_reads.append(address)

    cpu.hook_add(UC_HOOK_MEM_READ, record_clock, begin=policy.clock, end=policy.clock + 7)
    demands = (93, 86, 86, 93, 86, 93, 86) + ((86, 86, 86) if faults else (86, 93, 86, 86, 86, 93, 86))
    for site in (0xE15114, 0xE15448, 0xE15458):
        cpu.hook_add(UC_HOOK_CODE, complete_kernel_call, begin=site, end=site)
    def observe_native_return(machine: Uc, pc: int, size: int, data: object) -> None:
        """Verify dispatch status and store operands during uninterrupted stock selection."""
        fan, issued = rear_issues[-1]
        address = (machine.reg_read(UC_ARM_REG_R3) + machine.reg_read(UC_ARM_REG_R12)) & 0xFFFFFFFF
        assert machine.reg_read(UC_ARM_REG_R0) == read(machine, machine.reg_read(UC_ARM_REG_SP) + 16, 4) == 0
        assert (address, machine.reg_read(UC_ARM_REG_R2)) == (REGISTER + fan - 4, issued)

    bypassed_groups = 0
    for index, demand in enumerate(demands):
        if faults and index in (2, 3, 4, 7, 8, 9):
            # Model the reaction task on its own stack, including entry before fan restart.
            original_sp = cpu.reg_read(UC_ARM_REG_SP)
            cpu.reg_write(UC_ARM_REG_SP, 0xA0000)
            if index in (2, 7):
                deliver_event(cpu, FIRST_ID, 1)
                deliver_event(cpu, SECOND_ID, 1)
            else:
                deliver_event(cpu, FIRST_ID if index in (3, 8) else SECOND_ID, 0)
            cpu.reg_write(UC_ARM_REG_SP, original_sp)
        if index in (0, 2):
            cpu.reg_write(UC_ARM_REG_SP, bottom)
            policy.initialize()
            assert policy.sampled_group(4) == 256
            policy.complete_issue(0, REGISTER + 2, 93)  # Return from the previous fan-6 issue.
            assert not policy.begin(4)
            execute(cpu, 0xE150D0, 0xE15414)
        else:
            execute(cpu, 0xE1542C, 0xE15414, instruction_limit=80000)
        if not faults and index == 7:
            policy.invalidate()
        if index == 6:
            assert not policy.configure(5001)
        if index == 10:
            assert policy.configure(0)
        if index in (0, 5, 11):
            assert policy.configure(5000)
        store(cpu, ZONE_RECORDS[0] + 0x82, 2900 if demand == 93 else 2800, 2)
        store(cpu, ZONE_RECORDS[1] + 0x82, 3100, 2)
        expected_native = 160 if faults and index in (2, 3, 7, 8) else demand
        expected_issue = 93 if index in (1, 6) or (not faults and index in (9, 13)) else expected_native
        clock_reads.clear()
        start = 0xE15420
        owner_accesses.clear()
        enabled = not sampled or policy.is_enabled()
        if sampled:
            assert enabled == (index not in (2, 3, 4, 10))
        if not enabled:
            bypassed_groups += 1
            observer = cpu.hook_add(UC_HOOK_CODE, observe_native_return, begin=0xE1090C, end=0xE1090C)
            try:
                execute(cpu, start, 0xE1542C, instruction_limit=80000)
            finally:
                cpu.hook_del(observer)
            assert rear_issues == [(fan, expected_native) for fan in (4, 5, 6)]
            for fan in (4, 5, 6):
                record = read(cpu, TABLE + (fan - 1) * 4, 4)
                assert read(cpu, record + CACHE) == read(cpu, HISTORY + (fan - 4) * 4, 4) == expected_native
            assert len(owner_accesses) == 1 and not clock_reads
            access, address, size = owner_accesses[0]
            assert access == UC_MEM_READ and policy.bank <= address < policy.bank + policy.bank_size and size == 4
            rear_issues.clear()
            continue
        for fan in (4, 5, 6):
            if sampled:
                record = sample_worker_channel(cpu, policy, start, fan, index * 1000)
            else:
                execute(cpu, start, RAW_OPERAND, instruction_limit=80000)
                record = read(cpu, TABLE + (fan - 1) * 4, 4)
            native = cpu.reg_read(UC_ARM_REG_R1)
            offset = cpu.reg_read(UC_ARM_REG_R12)
            descriptor = cpu.reg_read(UC_ARM_REG_R0)
            history = read(cpu, HISTORY + (fan - 4) * 4, 4)
            assert (native, offset, descriptor) == (expected_issue if sampled else expected_native,
                                                     15 + fan, record + 0x30)
            assert history == read(cpu, record + CACHE) == expected_native
            if not sampled and policy.begin(fan):
                selected = policy.select(
                    index * 1000, native, mode=read(cpu, 0xC0A7C, 4), history=history,
                    group=read(cpu, record + GROUP), ceiling=read(cpu, record + 0x61),
                    descriptor=bytes(cpu.mem_read(descriptor, 16)), register_offset=offset,
                    prior_register=cpu.reg_read(UC_ARM_REG_R2), record_id=record,
                    resolved_bank=cpu.reg_read(UC_ARM_REG_R3), mapped_bank=read(cpu, FAN_BANK_SLOT, 4))
                cpu.reg_write(UC_ARM_REG_R1, selected)
            elif not sampled:
                assert index in (2, 3, 4, 10)
            execute(cpu, RAW_OPERAND, 0xE1090C)
            status = cpu.reg_read(UC_ARM_REG_R0)
            issued_address = (cpu.reg_read(UC_ARM_REG_R3) + cpu.reg_read(UC_ARM_REG_R12)) & 0xFFFFFFFF
            issued_byte = cpu.reg_read(UC_ARM_REG_R2)
            assert status == read(cpu, cpu.reg_read(UC_ARM_REG_SP) + 16, 4) == 0
            assert (issued_address, issued_byte) == (REGISTER + fan - 4, expected_issue)
            assert rear_issues[-1] == (fan, expected_issue)
            if not sampled and index == 1 and fan == 6:
                for kind, value in enumerate((native, 0, 0, 12, 20, 0)):
                    policy.capture_sample(kind, 4, value)
                assert policy.sampled_group(4) == native
            if (index, fan) != (1, 6) or completed:
                policy.complete_issue(status, issued_address, issued_byte)
            execute(cpu, 0xE1090C, 0xE10940)
            start = 0xE10940
        if index in (2, 3, 4, 10) or (faults and index in (7, 8)):
            assert not clock_reads, (index, clock_reads)
        else:
            assert len(clock_reads) == 12, (index, clock_reads)
        assert rear_issues == [(fan, expected_issue) for fan in (4, 5, 6)], rear_issues
        rear_issues.clear()
        if sampled:
            assert bytes(cpu.mem_read(top - 4, 4)) == bytes([0xA5]) * 4
        # The old task is retired inside the fan-6 native activation after its store.
        if index != 1:
            execute(cpu, start, 0xE1542C, instruction_limit=80000)
    if sampled:
        assert bypassed_groups == (3 if faults else 4)
        print(f"disabled grouped passes {bypassed_groups}: one owner-word read each, zero state writes")
    print(f"recycled worker stack top {top:#x}, completed={completed}, faults={faults}, sampled={sampled}, {frame} bytes reserved, "
          f"lowest observed store {top - lowest_write} bytes below entry: issues on each rear fan {run.writes}")


def check_issue_completion(program: ArmProgram) -> None:
    """Check whether a rejected, missing or duplicated return changes the next output.

    Args:
        program: Compiled policy exercised with independent owner storage.
    """
    policy = BoundedHold(program)
    policy.reserve_worker_frame(0x30900)
    record = 0x192000
    descriptor = record + 0x30

    def stage(tick: int, demand: int, *, prior: int = 93, excluded: bool = False) -> int:
        """Present fan-4 operands, optionally latching a nonautomatic selection."""
        assert policy.begin_sampled(4)
        if excluded:
            policy.exclude()
        for kind, value in enumerate((demand, 0, 0, 12, 20, 0)):
            policy.capture_sample(kind, 0 if kind == 2 else record, value)
        return policy.select_sampled(tick, demand, record_id=record, descriptor_address=descriptor,
                                     mode=1, history=demand, register_offset=19, prior_register=prior,
                                     resolved_bank=0x30000, mapped_bank=0x30000)

    outcomes = (
        ("matching", (0, REGISTER, 93), 93),
        ("access error", (1, REGISTER, 93), 86),
        ("other channel", (0, REGISTER + 1, 93), 86),
        ("different byte", (0, REGISTER, 86), 86),
        ("wide return", (0, REGISTER, 0x15D), 86),
        ("no return", None, 86),
    )
    for label, reply, expected in outcomes:
        policy.initialize()
        assert policy.configure(5000) and stage(0, 93) == 93
        policy.complete_issue(0, REGISTER, 93)
        assert stage(1000, 86) == 93
        if reply is not None:
            policy.complete_issue(*reply)
            # A repeated success after rejection cannot revive the staged decision.
            policy.complete_issue(0, REGISTER, 93)
        issued = stage(2000, 86)
        assert issued == expected, (label, issued)
        print(f"completion {label}: following native 86 issued {issued}")

    # Identical operand values can follow manual or ordinary selection.
    # A latched exception must win even when every later sample looks ordinary.
    policy.initialize()
    assert policy.configure(5000) and stage(0, 93) == 93
    policy.complete_issue(0, REGISTER, 93)
    assert stage(1000, 86) == 93
    policy.complete_issue(0, REGISTER, 93)
    assert stage(2000, 86, excluded=True) == 86
    policy.complete_issue(0, REGISTER, 86)
    assert stage(3000, 79, prior=86) == 79

    policy.initialize()
    assert policy.applied_duration_ms() == 0
    assert policy.configure(750) and policy.applied_duration_ms() == 750
    assert stage(0, 93) == 93
    policy.complete_issue(0, REGISTER, 93)
    assert stage(1000, 86) == 93
    policy.complete_issue(0, REGISTER, 93)
    assert not policy.configure(5001) and policy.applied_duration_ms() == 750
    assert stage(1749, 86) == 93
    policy.complete_issue(0, REGISTER, 93)
    assert stage(1750, 86) == 86
    policy.complete_issue(0, REGISTER, 86)
    assert policy.configure(0) and policy.applied_duration_ms() == 0


if __name__ == "__main__":
    reference = Path(sys.argv[1]).read_bytes()
    with tempfile.TemporaryDirectory() as directory:
        program = compile_policy(Path(directory))
        check_issue_completion(program)
        for entry in (0x192000, 0x191EC0, 0x90004):
            measured = measure_worker(reference, entry, program)
            if entry != 0x90004:
                assert measure_worker(reference, entry, program, copy_issue_fields=True) == measured
            print(f"entry SP={entry:#x} mod 8={entry % 8}, depths={measured}, "
                  f"raw SP mod 8={(entry - measured[-1]) % 8}")

        for top in (0x1C2000, 0x1C1EC0):
            for completed in (False, True):
                for faults in (False, True):
                    for sampled in (False, True):
                        check_recycled_stack(reference, program, top, completed=completed, faults=faults, sampled=sampled)
