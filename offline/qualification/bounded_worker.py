"""Run one bounded ARM worker through three rear fans, cache reissue and a concurrent HEALTH scan."""

import hashlib
import struct
import sys
import tempfile
from pathlib import Path

from unicorn import (UC_ARCH_ARM, UC_ERR_READ_UNMAPPED, UC_HOOK_CODE, UC_HOOK_INTR,
                     UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MODE_ARM, Uc, UcError)
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R12, UC_ARM_REG_SP,
)

from bounded_arm import ArmProgram, BoundedHold, compile_policy
from bounded_output import EXCLUDED_SELECTIONS, RAW_OPERAND
from curve_output import ZONE_RECORDS, captured_pieces
from fault_reactions import make_reaction_fixture
from integration import CHANNEL, FLAGS, GROUP, HISTORY, REGISTER, TABLE, OutputPasses, execute, read, store
from rear_fan_handover import CHANNELS, configure_rear_channels, rear_report
from report_task import HEALTH_BIAS, make_report_machine, substitute
from stock_tail import FAN_BANK_SLOT, IMAGE_HASH
from scan_history import Scan, run_scans
from sampled_issue import CEILING_ADDRESS, OPERANDS, SampledFields, check_sampled_issue


def record_fields(cpu: Uc, record: int) -> tuple[int, int, bytes]:
    """Read the group duty, ceiling and register descriptor consumed by the worker adapter."""
    return read(cpu, record + GROUP), read(cpu, record + 0x61), bytes(cpu.mem_read(record + 0x30, 16))


def initialize_service_semaphores(cpu: Uc) -> None:
    """Exercise the two stock startup calls with distinct synthetic kernel results.

    Args:
        cpu: HEALTH fixture with its INTEGRITY wrapper text mapped.
    """
    saved = cpu.context_save()
    cpu.reg_write(UC_ARM_REG_SP, 0xB0000)
    created: list[int] = []

    def kernel_result(machine: Uc, pc: int, size: int, data: object) -> None:
        """Return handles at the system-call boundary and keep stock's copy-out intact."""
        assert machine.reg_read(UC_ARM_REG_R0) == 1 and machine.reg_read(UC_ARM_REG_R1) == 93
        caller = machine.reg_read(UC_ARM_REG_R2)
        created.append(caller)
        machine.reg_write(UC_ARM_REG_R3, {0xE40448: 103, 0xE40468: 107}[caller])
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_PC, pc + 4)

    def skip_trace(machine: Uc, pc: int, size: int, data: object) -> None:
        """Skip one startup trace between allocations."""
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_PC, pc + 4)

    kernel = cpu.hook_add(UC_HOOK_CODE, kernel_result, begin=0x255CA6C, end=0x255CA6C)
    trace = cpu.hook_add(UC_HOOK_CODE, skip_trace, begin=0xE4045C, end=0xE4045C)
    try:
        execute(cpu, 0xE40440, 0xE40468)
        assert created == [0xE40448, 0xE40468]
        assert (read(cpu, 0xC2E94, 4), read(cpu, 0xC8A6C, 4)) == (103, 107)
    finally:
        cpu.hook_del(kernel)
        cpu.hook_del(trace)
        cpu.context_restore(saved)


def run_ceiling_service(cpu: Uc, image: bytes, record: int, maximum: int) -> None:
    """Run an ordinary HEALTH ceiling request while fan 4 is suspended.

    Args:
        cpu: Pinned reference CPU with the fan task already past its native wait.
        image: Verified reference ELF supplying the stock C library.
        record: Expected fan-4 table entry, used only to verify the setter's effect.
        maximum: Raw ceiling byte requested in the synthetic service message.
    """
    saved = cpu.context_save()
    library = HEALTH_BIAS + 0x17A0000
    cpu.mem_map(library, 0x34000)
    cpu.mem_write(library, image[0x40170:0x40170 + 0x33B84])
    request, reply, length = 0xB1000, 0xB1800, 0xB2000
    args = b"\0".join((b"fan", b"p", b"3", b"max", str(maximum).encode("ascii")))
    cpu.mem_write(request, struct.pack("<I", 6) + args + bytes(2))
    store(cpu, reply, 0xA5A5A5A5, 4)
    store(cpu, 0x14DD8C, 1, 4)  # Initialized platform options, as in the report fixture.
    for reg, value in ((UC_ARM_REG_SP, 0xB0000), (UC_ARM_REG_LR, 0x50000),
                       (UC_ARM_REG_R0, request), (UC_ARM_REG_R1, reply), (UC_ARM_REG_R2, length)):
        cpu.reg_write(reg, value)
    calls: list[tuple[int, int]] = []
    stores: list[tuple[int, int]] = []

    def service_return(machine: Uc, pc: int, size: int, data: object) -> None:
        """Supply only the kernel wait/release result and record the requested handle."""
        calls.append((machine.reg_read(UC_ARM_REG_LR), machine.reg_read(UC_ARM_REG_R0)))
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    def observe_store(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Record the instruction that changes the selected channel ceiling."""
        stores.append((machine.reg_read(UC_ARM_REG_PC), value))

    def skip_trace(machine: Uc, pc: int, size: int, data: object) -> None:
        """Supply only trace output and timing at the original service call sites."""
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_PC, pc + 4)

    hooks = [cpu.hook_add(UC_HOOK_CODE, skip_trace, begin=site, end=site)
             for site in (0xE04CC0, 0xE04974, 0xE049EC, 0xE050F4, 0xE04D00, 0xE050F0)]
    hooks.extend(cpu.hook_add(UC_HOOK_CODE, service_return, begin=site, end=site)
                 for site in (0x255D190, 0x255DB54))
    hooks.append(cpu.hook_add(UC_HOOK_MEM_WRITE, observe_store, begin=record + 0x61, end=record + 0x61))
    try:
        execute(cpu, 0xE04C28, 0x50000, instruction_limit=40000)
        assert calls == [(0xE04CE4, 103), (0xE050DC, 103)], calls
        assert stores == [(0xE19E98, maximum)] and read(cpu, reply, 4) == 0
        assert cpu.reg_read(UC_ARM_REG_SP) == 0xB0000
    finally:
        for hook in hooks:
            cpu.hook_del(hook)
        cpu.context_restore(saved)
        cpu.mem_unmap(library, 0x34000)


def platform_mapping(image: bytes, partition: int, handle: int) -> tuple[int, int]:
    """Resolve the pinned ELF's local object entry and verify its named backing segment."""
    if hashlib.sha256(image).hexdigest() != IMAGE_HASH:
        raise ValueError("unsupported boot table")
    boot_offset, boot_address = 0x16596FC, 0x3D85000
    translate = boot_offset - boot_address
    count, partitions = struct.unpack_from("<II", image, boot_offset)
    assert partition < count
    _, region_count, regions, _, object_count, objects = struct.unpack_from(
        "<6I", image, translate + partitions + 64 * partition)
    assert 1 <= handle <= object_count
    kind, owner, index = struct.unpack_from("<3I", image, translate + objects + 32 * (handle - 1))
    assert kind == 3 and owner == partition and index < region_count
    base, length, segment = struct.unpack_from("<3I", image, translate + regions + 32 * index + 8)
    program_headers, section_headers = struct.unpack_from("<II", image, 28)
    program_stride, _, section_stride, _, string_index = struct.unpack_from("<5H", image, 42)
    ptype, _, address, _, filesz, memsz = struct.unpack_from("<6I", image, program_headers + program_stride * segment)
    name, stype, _, section_address, _, section_size = struct.unpack_from("<6I", image, section_headers + 141 * section_stride)
    strings = struct.unpack_from("<I", image, section_headers + string_index * section_stride + 16)[0]
    assert image[strings + name:].split(b"\0", 1)[0] == b"platdef_health"
    assert (ptype, stype, filesz, address, memsz) == (1, 8, 0, section_address, section_size)
    assert segment == 140 and length == memsz == 0x30000
    return base, length


def check_chif_initializer(image: bytes) -> None:
    """Follow the direct CHIF constructor call into its own task entry and base publisher."""
    if hashlib.sha256(image).hexdigest() != IMAGE_HASH:
        raise ValueError("unsupported reference ELF")
    bias = 0x1074000 - 0x10000
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0x10000, 0x200000)
    cpu.mem_write(0x10000, image[0x495F94:0x51553C])
    cpu.mem_write(0x90000, image[0x51553C:0x518E78])
    cpu.mem_map(0x1780000, 0x5000)
    cpu.mem_write(0x1780000, image[0x3B970:0x4015C])
    cpu.mem_map(0x17D8000, 4096)
    cpu.reg_write(UC_ARM_REG_SP, 0x200000)
    cpu.reg_write(UC_ARM_REG_R6, 0x180000)
    cpu.mem_write(0x180000, b"chif\0")
    for call in (0x10DCCEC, 0x10DCCF8):
        substitute(cpu, call - bias, 0)
    execute(cpu, 0x10744EC - bias, 0x10DCD38 - bias)
    entry = cpu.reg_read(UC_ARM_REG_R1)
    name = read(cpu, cpu.reg_read(UC_ARM_REG_SP), 4)
    assert bytes(cpu.mem_read(name, 18)) == b"platdef_init_task\0" and entry == 0x78AC4
    # Start the requested child in the same address space. Supply readiness and
    # the mapping result, then observe the two stores performed by native code.
    cpu.reg_write(UC_ARM_REG_SP, 0x1F0000)
    substitute(cpu, 0x10DCAE8 - bias, 0)
    queries: list[tuple[int, int]] = []
    writes: list[tuple[int, int]] = []
    mapping, length = platform_mapping(image, 11, 14)
    assert mapping == 0x127000

    def query(machine: Uc, interrupt: int, data: object) -> None:
        """Return a synthetic mapping at the INTEGRITY kernel boundary."""
        assert interrupt == 2
        queries.append((machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)))
        machine.reg_write(UC_ARM_REG_R3, mapping)
        machine.reg_write(UC_ARM_REG_R5, length)
        machine.reg_write(UC_ARM_REG_R0, 0)

    def publish(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Record the actual CHIF virtual addresses written by the publisher."""
        assert size == 4
        writes.append((address, value))

    cpu.hook_add(UC_HOOK_INTR, query)
    cpu.hook_add(UC_HOOK_MEM_WRITE, publish, begin=0x96704, end=0x9670B)
    execute(cpu, entry, 0x10DCB00 - bias)
    assert queries == [(14, 7)] and writes == [(0x96704, mapping), (0x96708, mapping)]
    print("CHIF direct constructor: platdef_init_task entry=0x78ac4, object=14, "
          f"published boot-table base {mapping:#x} to CHIF virtual slots 0x96704 and 0x96708")


def check_reload_waits(image: bytes, failed_handle: int | None, halt_returns: bool = False) -> None:
    """Check whether reload reaches its loader after each possible failed wait."""
    cpu = make_report_machine(image)
    task = 104
    cpu.reg_write(UC_ARM_REG_R4, 0x195000)
    store(cpu, 0x1950E4, task, 4)
    for literal, handle in zip((0xE45824, 0xE45858, 0xE4587C), (101, 102, 103), strict=True):
        store(cpu, read(cpu, literal - HEALTH_BIAS, 4), handle, 4)
    # Select the reload branch that reaches the platform loader directly.
    substitute(cpu, 0xE45584 - HEALTH_BIAS, 0)
    for diagnostic in (0xE773D4, 0xE773F0):
        substitute(cpu, diagnostic - HEALTH_BIAS, 0)
    events: list[tuple[int, int]] = []
    loader = 0xE4573C - HEALTH_BIAS

    def service(machine: Uc, interrupt: int, data: object) -> None:
        """Supply wait results and stop at the self-halt unless its failure is being tested."""
        op, handle = (machine.reg_read(reg) for reg in (UC_ARM_REG_R1, UC_ARM_REG_R0))
        assert interrupt == 2 and op in (153, 55)
        events.append((op, handle))
        if op == 55 and not halt_returns:
            machine.emu_stop()
        machine.reg_write(UC_ARM_REG_R0, int(op == 55 or handle == failed_handle))

    cpu.hook_add(UC_HOOK_INTR, service)
    cpu.emu_start(0xE45560 - HEALTH_BIAS, loader, count=3000)
    reached_loader = cpu.reg_read(UC_ARM_REG_PC) == loader
    expected = []
    for handle in (101, 102, 103):
        expected.append((153, handle))
        if handle == failed_handle:
            expected.append((55, task))
            if not halt_returns:
                break
    assert events == expected and reached_loader == (failed_handle is None or halt_returns), (events, reached_loader)
    print(f"reload failed wait={failed_handle}, self-halt returns={halt_returns}: "
          f"kernel requests={events}, reached loader={reached_loader}")


def check_record_publication(image: bytes) -> None:
    """Exercise stock base publication, indexed append and lookup with nonzero record bases."""
    cpu = make_reaction_fixture(image, False).cpu
    arena_slot = read(cpu, 0xE79BD0, 4)
    table_slot = read(cpu, 0xE79BC8, 4)
    group_offset = read(cpu, 0xE7A9C0, 4)
    end = 0xA0000
    for base, offset, source in ((0x60000, 0x3600, 0xE78110), (0x70000, 0x5400, 0xE78260)):
        # Begin after the mapping service. Supply its result, then execute both
        # native publication stores. No task or service is scheduled in between.
        stack = 0x90000
        cpu.reg_write(UC_ARM_REG_SP, stack)
        if source == 0xE78110:
            store(cpu, stack, base, 4)
            execute(cpu, source, 0xE78124)
        else:
            store(cpu, read(cpu, 0xE78424, 4), base, 4)
            execute(cpu, source, 0xE78278)
        assert (read(cpu, arena_slot, 4), read(cpu, table_slot, 4)) == (base, base)
        group = base + group_offset
        store(cpu, group, 8, 2)
        store(cpu, group + 2, 3, 2)
        cpu.reg_write(UC_ARM_REG_LR, end)
        cpu.reg_write(UC_ARM_REG_R0, group)
        cpu.reg_write(UC_ARM_REG_R1, base + offset)
        execute(cpu, 0xE79030, end)
        assert read(cpu, group + 2, 2) == 4 and read(cpu, base + 11 * 4, 4) == offset
        cpu.reg_write(UC_ARM_REG_R0, 3)
        cpu.reg_write(UC_ARM_REG_LR, end)
        execute(cpu, 0xE79FB0, end)
        assert cpu.reg_read(UC_ARM_REG_R0) == base + offset
        print(f"stock publication {source:#x}: base={base:#x}, fan 4 slot=11, "
              f"stored offset={offset:#x}, resolved record={base + offset:#x}")


def check_mapping_failure(image: bytes, entry: int, status: int) -> None:
    """Check what an initializer publishes if the kernel query fails with stale result words."""
    cpu = make_reaction_fixture(image, False).cpu
    # The successful startup route also reads a two-word platform value.
    cpu.mem_map(read(cpu, 0xE77A14, 4) & ~0xFFF, 4096)
    old_base = 0x60000
    returned_base, length = platform_mapping(image, 8, 11)
    assert returned_base == 0x18F000
    slots = (read(cpu, 0xE79BD0, 4), read(cpu, 0xE79BC8, 4))
    flag = read(cpu, 0xE78384, 4)
    queries: list[tuple[int, int]] = []
    publications: list[tuple[int, int]] = []

    def query(machine: Uc, interrupt: int, data: object) -> None:
        """Provide only the kernel return status and output registers."""
        assert interrupt == 2
        queries.append((machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)))
        machine.reg_write(UC_ARM_REG_R0, status)
        machine.reg_write(UC_ARM_REG_R3, returned_base)
        machine.reg_write(UC_ARM_REG_R5, length)

    def publish(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Record both base stores in order, including a store of zero."""
        assert size == 4
        publications.append((address, value))

    for slot in slots:
        store(cpu, slot, old_base, 4)
        cpu.hook_add(UC_HOOK_MEM_WRITE, publish, begin=slot, end=slot + 3)
    store(cpu, flag, 1)
    cpu.hook_add(UC_HOOK_INTR, query)
    cpu.reg_write(UC_ARM_REG_R0, 11)
    cpu.reg_write(UC_ARM_REG_LR, 0xA0000)
    execute(cpu, entry, 0xA0000)
    assert queries == [(11, 7)], queries
    initial = entry == 0xE780D0
    expected_base = (old_base if initial else 0) if status else returned_base
    assert publications == ([] if initial and status else [(slot, expected_base) for slot in slots])
    assert tuple(read(cpu, slot, 4) for slot in slots) == (expected_base,) * 2
    expected_flag = int(not (initial and status))
    assert read(cpu, flag) == expected_flag
    result = cpu.reg_read(UC_ARM_REG_R0)
    assert result == ((status or 1) if initial else (6 if status else 0))
    print(f"publisher {entry:#x} query status={status}: {len(publications)} base writes, "
          f"final base={expected_base:#x}, flag={expected_flag}, return={result}")


def check_native_record_reads(image: bytes, program: ArmProgram) -> None:
    """Compare ordinary stock loads and issued bytes for two different channel records."""
    reference_reads: list[tuple[int, int, int, int]] = []
    reference_operands: tuple[int, ...] = ()
    for changed in (False, True):
        run = make_reaction_fixture(image, False)
        cpu = run.cpu
        store(cpu, CHANNEL + GROUP, 86)
        store(cpu, REGISTER, 93)
        if changed:
            store(cpu, CHANNEL + 0x3F, 1)
        reads: list[tuple[int, int, int, int]] = []

        def observe(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Collect the address, width and value of every native load from the channel."""
            reads.append((machine.reg_read(UC_ARM_REG_PC), address - CHANNEL, size,
                          read(machine, address, size)))

        cpu.hook_add(UC_HOOK_MEM_READ, observe, begin=CHANNEL, end=CHANNEL + 0x8F)
        cpu.reg_write(UC_ARM_REG_R6, 3)
        execute(cpu, 0xE10004, RAW_OPERAND)
        operands = tuple(cpu.reg_read(reg) for reg in
                         (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R12))
        execute(cpu, RAW_OPERAND, 0xE10940)
        assert run.writes == [86] and read(cpu, cpu.reg_read(UC_ARM_REG_SP) + 16, 4) == 0
        hold = BoundedHold(program)
        assert hold.configure(5000) and hold.issue(4, 0, 93) == 93
        hold.begin(4)
        group, ceiling, descriptor = record_fields(cpu, CHANNEL)
        _, demand, prior, bank, offset = operands
        selected = hold.select(1000, demand, mode=1, history=read(cpu, HISTORY, 4), group=group,
                               ceiling=ceiling, descriptor=descriptor, register_offset=offset,
                               prior_register=prior, resolved_bank=bank, mapped_bank=bank, record_id=4)
        if changed:
            assert reads == reference_reads and operands == reference_operands
            assert selected == 86
        else:
            assert selected == 93
            reference_reads, reference_operands = reads, operands
    consumed = {byte for _, offset, width, _ in reference_reads for byte in range(offset, offset + width)}
    assert {GROUP, 0x61} <= consumed and 0x3F not in consumed
    print(f"ordinary fan 4: native descriptor offsets {sorted(b - 0x30 for b in consumed if 0x30 <= b < 0x40)}; "
          "changing offset 15 preserved native loads, byte operands and issue 86, changed policy 93 to 86")
    print("ordinary group and ceiling read sites:",
          [(hex(pc), hex(offset)) for pc, offset, _, _ in reference_reads if offset in (GROUP, 0x61)])


def check_record_lifetime(image: bytes, program: ArmProgram) -> None:
    """Compare issue-time and dispatch-time record reads after retirement or a ceiling change."""
    for retired in (False, True):
        run = make_reaction_fixture(image, False)
        cpu = run.cpu
        store(cpu, CHANNEL + GROUP, 86)
        store(cpu, REGISTER, 93)
        cpu.reg_write(UC_ARM_REG_R6, 3)
        execute(cpu, 0xE10004, 0xE10908)
        group, ceiling, descriptor = record_fields(cpu, CHANNEL)
        execute(cpu, 0xE10908, RAW_OPERAND)
        demand = cpu.reg_read(UC_ARM_REG_R1)
        previous = cpu.reg_read(UC_ARM_REG_R2)
        assert (group, ceiling, demand, previous) == (86, 0, 86, 93)
        if retired:
            replacement = 0x2D000
            cpu.mem_write(replacement, bytes(cpu.mem_read(CHANNEL, 0x90)))
            store(cpu, TABLE + 3 * 4, replacement, 4)
            cpu.mem_unmap(CHANNEL, 4096)
            try:
                record_fields(cpu, CHANNEL)
            except UcError as error:
                assert error.errno == UC_ERR_READ_UNMAPPED, error
            else:
                raise AssertionError("worker read a withdrawn record")
        else:
            store(cpu, CHANNEL + 0x61, 90)
        # Resume the original instructions without any operand substitution.
        execute(cpu, RAW_OPERAND, 0xE10940)
        assert run.writes == [86]
        assert read(cpu, cpu.reg_read(UC_ARM_REG_SP) + 16, 4) == 0
        if retired:
            print("withdrawn record: ordinary stock dispatch issued 86 successfully; adapter read unmapped")
            continue
        choices = []
        for limit in (ceiling, record_fields(cpu, CHANNEL)[1]):
            hold = BoundedHold(program)
            assert hold.configure(5000) and hold.issue(4, 0, 93) == 93
            hold.begin(4)
            choices.append(hold.select(1000, demand, mode=1, history=demand, group=group, ceiling=limit,
                                       descriptor=descriptor, register_offset=19, prior_register=previous,
                                       record_id=4))
        assert choices == [93, 86], choices
        print("late ceiling 90: stock issued 86; early record snapshot selected 93; current ceiling selected 86")


def check_worker(image: bytes, program: ArmProgram, enabled: bool | None, pulse: bool,
                 *, include_front: bool = False, wait_failures: bool = False, sampled: bool = False) -> None:
    """Interrupt fan 4's raw-byte decision, then compare all three channels after recovery.

    Args:
        image: Pinned stock application ELF.
        program: Standalone ARM policy.
        enabled: None for an unmodified reference, otherwise the owner-side setting.
        pulse: Resume after both fault entry and exit, or while the fault remains active.
        include_front: Exercise all six archived registers under a common downward and upward request.
        wait_failures: Supply failed waits during both falling and rising demand.
        sampled: Obtain issue fields from the current worker frame’s register samples.
    """
    worker = BoundedHold(program)
    if enabled:
        assert worker.configure(5000)
    records = (0x192000, 0x192400, 0x192800)
    channel = 0
    tick = 0
    dispatch_stack = 0
    samples: SampledFields | None = None
    discarded_samples: list[int] = []
    original_record = 0
    selected = False
    suspended = None
    stores: list[tuple[int, int]] = []
    messages: list[tuple[int, int]] = []
    reports: list[tuple[int, ...]] = []
    scope_misses: list[int] = []
    stop_writes: list[tuple[int, int]] = []
    register_reads: list[int] = []
    eligible = False
    has_fan_semaphore = False
    bypassed: list[int] = []

    def observe(machine: Uc, pc: int, size: int, data: object) -> None:
        """Bind scalar policy calls to one native ordinary-dispatch activation."""
        nonlocal channel, dispatch_stack, selected, original_record, eligible, has_fan_semaphore
        nonlocal samples
        if pc in OPERANDS or pc == CEILING_ADDRESS:
            if eligible and samples is not None and not samples.capture(machine, pc):
                discarded_samples.append(pc)
        elif pc == 0xE15118:
            has_fan_semaphore = machine.reg_read(UC_ARM_REG_R0) == 0
            if not has_fan_semaphore:
                worker.invalidate()
                eligible = False
        elif pc == 0xE15448:
            has_fan_semaphore = False
            eligible = False
        elif pc == 0xE151C4:
            if machine.reg_read(UC_ARM_REG_R0) != 1:
                worker.invalidate()
                eligible = False
        elif pc == 0xE0F0C4:
            if machine.reg_read(UC_ARM_REG_LR) in (0xE15144, 0xE151EC):
                worker.invalidate()
                eligible = False
        elif pc == 0xE10004:
            channel = machine.reg_read(UC_ARM_REG_R6) + 1
            dispatch_stack = 0
            original_record = 0
            selected = False
            eligible = has_fan_semaphore and (worker.begin_sampled(channel) if sampled else worker.begin(channel))
            samples = SampledFields(machine.reg_read(UC_ARM_REG_SP), worker) if sampled and eligible else None
        elif pc == 0xE10010:
            original_record = machine.reg_read(UC_ARM_REG_R0)
        elif pc in EXCLUDED_SELECTIONS:
            eligible = False
            selected = False
        elif pc == 0xE10908:
            dispatch_stack = machine.reg_read(UC_ARM_REG_SP)
        elif pc == 0xE1090C:
            if selected and read(machine, dispatch_stack + 16, 4) == 0:
                worker.finish()
            dispatch_stack = 0
            selected = False
            eligible = False
        elif pc == RAW_OPERAND:
            # Both callers reach the same ARM helper. The reference dispatcher and
            # the byte helper saved 32 and 24 bytes respectively. The unrelated
            # cache reissue also reaches this instruction while fan 4 is suspended.
            if (not dispatch_stack or machine.reg_read(UC_ARM_REG_SP) + 56 != dispatch_stack
                    or machine.reg_read(UC_ARM_REG_LR) != 0xE0FC00):
                scope_misses.append(machine.reg_read(UC_ARM_REG_R1))
                return
            if not eligible:
                bypassed.append(machine.reg_read(UC_ARM_REG_R1))
                return
            assert 4 <= channel <= 6
            index = channel - 4
            record = original_record
            resolved_bank = machine.reg_read(UC_ARM_REG_R3)
            mapped_bank = read(machine, FAN_BANK_SLOT, 4)
            operand = machine.reg_read(UC_ARM_REG_R1)
            descriptor_ptr = machine.reg_read(UC_ARM_REG_R0)
            if sampled:
                duty = worker.select_sampled(tick, operand, record_id=record, descriptor_address=descriptor_ptr,
                                             mode=read(machine, 0xC0A7C, 4), history=read(machine, HISTORY + 4 * index, 4),
                                             register_offset=machine.reg_read(UC_ARM_REG_R12), resolved_bank=resolved_bank,
                                             mapped_bank=mapped_bank, prior_register=machine.reg_read(UC_ARM_REG_R2))
            else:
                if operand > 255 or not worker.can_sample_record(record, descriptor_ptr, resolved_bank, mapped_bank):
                    worker.exclude()
                    return
                group, ceiling, descriptor = record_fields(machine, record)
                duty = worker.select(tick, operand, mode=read(machine, 0xC0A7C, 4),
                                     history=read(machine, HISTORY + 4 * index, 4),
                                     group=group, ceiling=ceiling, descriptor=descriptor,
                                     register_offset=machine.reg_read(UC_ARM_REG_R12), resolved_bank=resolved_bank,
                                     mapped_bank=read(machine, FAN_BANK_SLOT, 4),
                                     prior_register=machine.reg_read(UC_ARM_REG_R2), record_id=record)
            if duty != operand:
                machine.reg_write(UC_ARM_REG_R1, duty)
            selected = True

    def record_store(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Record actual register stores, including the cache writer's stores."""
        assert size == 1
        stores.append((4 + address - REGISTER, value))

    def record_message(machine: Uc, pc: int, size: int, data: object) -> None:
        """Capture the native notification for comparison with the requested duty."""
        messages.append((machine.reg_read(UC_ARM_REG_R2) + 1, read(machine, machine.reg_read(UC_ARM_REG_R3) + 2, 2)))

    def record_read(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Count only reads the native register routine performs on the three rear channels."""
        assert size == 1 and machine.reg_read(UC_ARM_REG_PC) == 0xDFCD00
        register_reads.append(4 + address - REGISTER)

    def setup(cpu: Uc) -> None:
        """Install archived descriptors and observers before the first worker pass."""
        configure_rear_channels(cpu, captured_pieces(), include_front=include_front)
        for index, (source, target) in enumerate(zip(CHANNELS, records)):
            cpu.mem_write(target, bytes(cpu.mem_read(source, 0x90)))
            store(cpu, TABLE + (index + 3) * 4, target, 4)
        first_register = REGISTER - 3 if include_front else REGISTER
        cpu.hook_add(UC_HOOK_MEM_WRITE, record_store, begin=first_register, end=REGISTER + 2)
        cpu.hook_add(UC_HOOK_MEM_READ, record_read, begin=first_register, end=REGISTER + 2)
        cpu.hook_add(UC_HOOK_CODE, record_message, begin=0xE109D4, end=0xE109D4)
        if enabled is not None:
            sample_sites = (*OPERANDS, CEILING_ADDRESS) if sampled else ()
            for pc in (*sample_sites, 0xE15118, 0xE15448, 0xE151C4, 0xE0F0C4, 0xE10004, 0xE10010, 0xE10908, 0xE1090C,
                       RAW_OPERAND, *EXCLUDED_SELECTIONS):
                cpu.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)

    def release(cpu: Uc) -> None:
        """Run the native release call after the fixture's omitted logging."""
        def return_success(machine: Uc, pc: int, size: int, data: object) -> None:
            """Model the release service without affecting other workers."""
            machine.reg_write(UC_ARM_REG_R0, 0)
            machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

        service = cpu.hook_add(UC_HOOK_CODE, return_success, begin=0x255DB54, end=0x255DB54)
        execute(cpu, 0xE15440, 0xE1544C)
        cpu.hook_del(service)

    def pass_until(cpu: Uc, milliseconds: int, pci3: int, stop: int = 0xE1542C,
                   *, wait_status: int = 0) -> None:
        """Drive the grouped worker from captured curve inputs to the specified boundary."""
        nonlocal tick
        tick = milliseconds
        def wait_result(machine: Uc, pc: int, size: int, data: object) -> None:
            """Supply only the wait result before stock continues its normal loop."""
            if wait_failures and milliseconds in (8000, 15000, 17000):
                assert machine.reg_read(UC_ARM_REG_R0) == 107
            machine.reg_write(UC_ARM_REG_R0, wait_status)
            machine.reg_write(UC_ARM_REG_PC, pc + 4)

        cpu.reg_write(UC_ARM_REG_SP, 0x90000)
        wait = cpu.hook_add(UC_HOOK_CODE, wait_result, begin=0xE15114, end=0xE15114)
        execute(cpu, 0xE150D0, 0xE15414)
        cpu.hook_del(wait)
        store(cpu, ZONE_RECORDS[0] + 0x82, pci3 * 100, 2)
        store(cpu, ZONE_RECORDS[1] + 0x82, 3100, 2)
        execute(cpu, 0xE15420, stop, instruction_limit=80000)
        if stop == 0xE1542C:
            release(cpu)

    def reissue(cpu: Uc, fan: int) -> None:
        """Schedule the stock cache-reissue body on a separate synthetic stack."""
        saved = cpu.context_save()
        cpu.reg_write(UC_ARM_REG_SP, 0xB0000)
        cpu.reg_write(UC_ARM_REG_R5, fan - 1)
        execute(cpu, 0xE152A8, 0xE152D8)
        assert read(cpu, 0xB0004, 4) == 0
        cpu.context_restore(saved)

    def stop_and_resume(cpu: Uc) -> None:
        """Enter native stopped mode with auxiliary duty identical to the saved hold."""
        pass_until(cpu, 6200, 28)
        saved = cpu.context_save()
        for record in records:
            store(cpu, record + FLAGS, 0x2002, 2)
            store(cpu, record + 0x64, 93)
        store(cpu, 0xC0A7C, 2, 4)
        store(cpu, read(cpu, 0xE15320, 4), 0, 4)

        def grant_wait(machine: Uc, pc: int, size: int, data: object) -> None:
            """Supply a successful native fan-semaphore wait in this isolated worker."""
            machine.reg_write(UC_ARM_REG_R0, 0)
            machine.reg_write(UC_ARM_REG_PC, pc + 4)

        wait = cpu.hook_add(UC_HOOK_CODE, grant_wait, begin=0xE15114, end=0xE15114)
        start = len(stores)
        execute(cpu, 0xE150D0, 0xE152E8)
        stop_writes.extend(stores[start:])
        assert rear_report(cpu) == (0, 0, 0)
        assert tuple(read(cpu, HISTORY + 4 * i, 4) for i in range(3)) == (86,) * 3
        cpu.hook_del(wait)
        cpu.context_restore(saved)
        for record in records:
            store(cpu, record + FLAGS, 2, 2)
        store(cpu, 0xC0A7C, 1, 4)
        # Supply the two available sensor records as in the initial group
        # fixture. Physical sensor reacquisition is outside this transaction.
        present = read(cpu, 0xE12568, 4)
        for index in range(2):
            store(cpu, present + 20 * index + 8, 1, 4)
        for instant, temperature in ((6300, 28), (6400, 29), (6500, 28)):
            pass_until(cpu, instant, temperature)
        # A pending clear in automatic mode runs before the worker's mode
        # switch. Execute that native path, observing the cache and mode after it.
        saved = cpu.context_save()
        wait = cpu.hook_add(UC_HOOK_CODE, grant_wait, begin=0xE15114, end=0xE15114)
        pending = read(cpu, 0xE15320, 4) + 0x24
        store(cpu, pending, 1, 4)
        execute(cpu, 0xE150D0, 0xE15414)
        assert rear_report(cpu) == (0, 0, 0) and read(cpu, 0xC0A7C, 4) == 1
        cpu.hook_del(wait)
        cpu.context_restore(saved)
        for index in range(2):
            store(cpu, present + 20 * index + 8, 1, 4)
        pass_until(cpu, 6600, 28)
        pass_until(cpu, 6700, 29)
        pass_until(cpu, 6800, 28)
        # Replace only fan 5's physical record, leaving its descriptor, all
        # numeric input fields and the addressed hardware register identical.
        replacement = 0x19D000
        cpu.mem_write(replacement, bytes(cpu.mem_read(records[1], 0x90)))
        store(cpu, TABLE + 4 * 4, replacement, 4)
        pass_until(cpu, 6900, 28)
        # The native fixture can still read this record outside HEALTH object 11.
        # A matching descriptor and a second ordinary pass must not enable a hold.
        outside = 0x2D000
        cpu.mem_write(outside, bytes(cpu.mem_read(replacement, 0x90)))
        store(cpu, TABLE + 4 * 4, outside, 4)
        pass_until(cpu, 7000, 29)
        pass_until(cpu, 7100, 28)

    def after_scan(run: OutputPasses, scan: Scan) -> None:
        """Resume the same worker frame on the chosen side of the recovery scan."""
        nonlocal suspended, tick
        cpu = run.cpu
        scan_frame = cpu.context_save()
        phase = scan.completed_scans - 2
        if phase == 0:
            setup(cpu)
            cpu.reg_write(UC_ARM_REG_SP, 0x90000)
            pass_until(cpu, 0, 29)
            pass_until(cpu, 1000, 28)
            pass_until(cpu, 2000, 28, RAW_OPERAND)
            suspended = cpu.context_save()
            reissue(cpu, 4)
            reissue(cpu, 5)
        elif suspended is not None:
            reports.append(rear_report(cpu))
            if not pulse or phase == 2:
                cpu.context_restore(suspended)
                tick = 2000 + 500 * phase
                execute(cpu, RAW_OPERAND, 0xE1542C, instruction_limit=80000)
                release(cpu)
                suspended = None
        else:
            cpu.reg_write(UC_ARM_REG_SP, 0x90000)
            pass_until(cpu, 3000 + 100 * phase, 28)
            if phase == 3:
                reissue(cpu, 4)
                pass_until(cpu, 3500, 28)
                pass_until(cpu, 6000, 28)
                pass_until(cpu, 6100, 29)
                stop_and_resume(cpu)
        cpu.context_restore(scan_frame)

    if wait_failures:
        def retry(run: OutputPasses, scan: Scan) -> None:
            """Check failed waits with a pending hold and after reacquisition."""
            cpu = run.cpu
            setup(cpu)
            initialize_service_semaphores(cpu)
            isolated = 0x19D000
            cpu.mem_write(isolated, bytes(cpu.mem_read(records[2], 0x90)))
            store(cpu, TABLE + 5 * 4, isolated, 4)
            retired: list[int] = []

            def retire(machine: Uc, pc: int, size: int, data: object) -> None:
                """Withdraw fan 6's old record after the final native descriptor read."""
                if tick in (2000, 12000) and machine.reg_read(UC_ARM_REG_R0) == isolated + 0x30:
                    machine.mem_write(records[2], bytes(machine.mem_read(isolated, 0x90)))
                    store(machine, TABLE + 5 * 4, records[2], 4)
                    machine.mem_unmap(isolated, 4096)
                    retired.append(tick)

            cpu.hook_add(UC_HOOK_CODE, retire, begin=0xDFCD24, end=0xDFCD24)
            for index, (temp, status) in enumerate(((29, 0), (28, 0), (28, 1), (27, 0),
                                                     (29, 0), (28, 0), (30, 1), (29, 0))):
                pass_until(cpu, 1000 * index, temp, wait_status=status)
            assert retired == [2000]
            # Let the native max setter finish after fan 4 has selected its byte
            # but immediately before the hardware store. The two tasks share RAM.
            ceiling_reads: list[int] = []

            def observe_ceiling(machine: Uc, access: int, address: int, size: int,
                                value: int, data: object) -> None:
                """Record the worker instructions that actually consumed fan 4's limit."""
                ceiling_reads.append(machine.reg_read(UC_ARM_REG_PC))

            cpu.hook_add(UC_HOOK_MEM_READ, observe_ceiling, begin=records[0] + 0x61, end=records[0] + 0x61)
            pass_until(cpu, 8000, 28, 0xDFCD90)
            assert cpu.reg_read(UC_ARM_REG_R2) == (93 if enabled else 86)
            run_ceiling_service(cpu, image, records[0], 90)
            assert read(cpu, records[0] + 0x61) == 90
            execute(cpu, 0xDFCD90, 0xE1542C, instruction_limit=80000)
            release(cpu)
            assert ceiling_reads == [0xE1040C], ceiling_reads
            pass_until(cpu, 9000, 28)
            pass_until(cpu, 10000, 30)
            assert ceiling_reads == [0xE1040C, 0xE1040C, 0xE10424, 0xE1040C, 0xE10424, 0xE10480], ceiling_reads

            if sampled:
                # Reseed the isolated record, then retire it during a successful pass.
                # Keep the register bank unchanged across both the withdrawal and restart.
                cpu.mem_map(isolated, 4096)
                cpu.mem_write(isolated, bytes(cpu.mem_read(records[2], 0x90)))
                store(cpu, TABLE + 5 * 4, isolated, 4)
                pass_until(cpu, 11000, 30)
                pass_until(cpu, 12000, 29)
                pass_until(cpu, 13000, 29)
                assert retired == [2000, 12000]

            # Stock already selected 90. A newly stored limit of 80 can only
            # influence the next evaluation. Repeat immediately before the limit load.
            for instant, stop, maximum in ((15000, 0xDFCD90, 80), (17000, 0xE1040C, 75)):
                pass_until(cpu, instant, 30, stop)
                before = len(stores)
                run_ceiling_service(cpu, image, records[0], maximum)
                assert len(stores) == before
                execute(cpu, stop, 0xE1542C, instruction_limit=80000)
                release(cpu)
                if instant == 15000:
                    pass_until(cpu, 16000, 30)

        run_scans(image, (1,), after_scan=retry)
        demands = (93, 86, 86, 79, 93, 86, 100, 93)
        expected = (93, 93, 86, 79, 93, 93, 100, 93) if enabled else demands
        late = 93 if enabled else 86
        tail = [(4, late), (5, late), (6, late), (4, 86), (5, late), (6, late),
                (4, 90), (5, 100), (6, 100)]
        withdrawal: list[tuple[int, int]] = []
        if sampled:
            withdrawal = [(4, 90), (5, 100), (6, 100), (4, 90), (5, 100), (6, 100),
                          (4, 90), (5, 100), (6, 93)]
        service_writes = [(4, duty) if fan == 4 else (fan, 100)
                          for duty in (90, 80, 75) for fan in (4, 5, 6)]
        assert stores[-9:] == messages[-9:] == service_writes
        assert stores[:-9] == [(fan, duty) for duty in expected for fan in (4, 5, 6)] + tail + withdrawal, stores
        notifications = [(fan, duty) for duty in (*demands, 86, 86) for fan in (4, 5, 6)] + tail[-3:]
        if sampled:
            notifications += [(fan, 90 if fan == 4 else duty) for duty in (100, 93, 93) for fan in (4, 5, 6)]
            print("sampled successful wait: fan 6 issued 100 before and during same-bank withdrawal, "
                  "then 93 on the replacement; fan 5 kept its own 100")
        assert messages[:-9] == notifications
        assert register_reads == [fan for fan, duty in stores]
        print("limit 80 returned after selection: issued 90 then 80; limit 75 returned before sampling: issued 75 on that pass")
        print(f"wait failures enabled={enabled}: rear channel issues {expected}; fan 6 record withdrawn "
              f"during failed wait's output; all 24 notifications native")
        print(f"HEALTH handler returned success setting ceiling 90 before register store (service handle 103, fan handle 107): fan 4 issued {late}, 86, 90; native notifications 86, 86, 90")
        return
    if include_front:
        def exercise_six_fans(run: OutputPasses, scan: Scan) -> None:
            """Give every fan the same inputs and compare dispatch against channel eligibility."""
            cpu = run.cpu
            setup(cpu)
            cpu.reg_write(UC_ARM_REG_SP, 0x90000)
            isolated = 0x19D000
            cpu.mem_write(isolated, bytes(cpu.mem_read(records[0], 0x90)))
            store(cpu, TABLE + 3 * 4, isolated, 4)
            for instant, temperature in ((0, 29), (1000, 28), (2000, 30)):
                pass_until(cpu, instant, temperature)
            old_bank = read(cpu, FAN_BANK_SLOT, 4)
            new_bank = 0x31000
            # Identical bytes make the old register value an insufficient identity check.
            cpu.mem_write(new_bank + 16, bytes([100] * 6))
            remapped_stores: list[tuple[int, int]] = []

            def remap(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
                """Replace the mapping after stock selected fan 4's old bank."""
                store(machine, FAN_BANK_SLOT, new_bank, 4)

            def retire_after_last_load(machine: Uc, pc: int, size: int, data: object) -> None:
                """Retire only fan 4's old record after its last native descriptor load."""
                if machine.reg_read(UC_ARM_REG_R0) == isolated + 0x30:
                    assert read(machine, FAN_BANK_SLOT, 4) == new_bank
                    machine.mem_write(records[0], bytes(machine.mem_read(isolated, 0x90)))
                    store(machine, TABLE + 3 * 4, records[0], 4)
                    machine.mem_unmap(isolated, 4096)

            cpu.hook_add(UC_HOOK_CODE, retire_after_last_load, begin=0xDFCD24, end=0xDFCD24)

            def capture(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
                """Record the address and duty of every write to either bank."""
                remapped_stores.append((address, value))

            cpu.hook_add(UC_HOOK_MEM_READ, remap, begin=old_bank + 19, end=old_bank + 19)
            for bank in (old_bank, new_bank):
                cpu.hook_add(UC_HOOK_MEM_WRITE, capture, begin=bank + 16, end=bank + 21)
            pass_until(cpu, 3000, 29)
            pass_until(cpu, 4000, 28)
            expected = [(old_bank + offset, 93) for offset in range(16, 20)]
            expected.extend((new_bank + offset, 93) for offset in (20, 21))
            expected.extend((new_bank + offset, 93 if enabled and offset >= 20 else 86)
                            for offset in range(16, 22))
            assert remapped_stores == expected, remapped_stores

        run_scans(image, (1,), after_scan=exercise_six_fans)
        demands = (93, 86, 100)
        issued = [(fan, 93 if enabled and fan >= 4 and duty == 86 else duty)
                  for duty in demands for fan in range(1, 7)]
        assert stores == issued + [(fan, 93) for fan in range(1, 5)], stores
        assert messages == [(fan, duty) for duty in (*demands, 93, 86) for fan in range(1, 7)], messages
        assert register_reads == [fan for fan, duty in issued] + list(range(1, 5))
        print(f"six fans enabled={enabled}: decrease={tuple(value for fan, value in stores[6:12])}, "
              f"rise={stores[17][1]} on all six; remap and fan 4 record withdrawal: native 93 on both banks, "
              f"next rear outputs={(86, 93, 93) if enabled else (86,) * 3}")
        return
    run_scans(image, (1, 0, 1, 1), after_scan=after_scan)
    held = 93 if enabled else 86
    later = (held, 86, held) if pulse else (held, 160, 160)
    recovered = (held, 86, held if pulse else 86)
    rows = [(93,) * 3, (held,) * 3, later]
    if not pulse:
        rows.append(recovered)
    rows.extend([recovered, (86, 86, recovered[2]), (86,) * 3, (93,) * 3])
    expected = [(4 + index, duty) for row in rows for index, duty in enumerate(row)]
    expected[6:6] = [(4, 86), (5, 86)]
    expected.insert(-9, (4, 86))
    restart = [(held,) * 3, (93,) * 3, (86,) * 3, (93,) * 3, (held,) * 3, (86,) * 3]
    restart.extend([(93,) * 3, (held,) * 3, (held, 86, held)])
    restart.extend([(93,) * 3, (held, 86, held)])
    expected.extend((4 + i, value) for row in restart for i, value in enumerate(row))
    assert stores == expected, (pulse, enabled, stores, expected)
    native_rows = [(93,) * 3, (86,) * 3, (86, 86, 86) if pulse else (86, 160, 160)]
    native_rows.extend([(86,) * 3] * (3 if pulse else 4))
    native_rows.append((93,) * 3)
    native_rows.extend([(86,) * 3, (86,) * 3, (93,) * 3, (86,) * 3, (86,) * 3])
    native_rows.extend([(93,) * 3, (86,) * 3, (86,) * 3])
    native_rows.extend([(93,) * 3, (86,) * 3])
    assert messages == [(4 + i, value) for row in native_rows for i, value in enumerate(row)]
    assert reports == [(86, 86, 86)] * (2 if pulse else 1)
    assert scope_misses == ([] if enabled is None else [86] * 3 + [93] * 3)
    assert stop_writes == [(4, 93), (5, 93), (6, 93)]
    # The interruption puts two reissue reads between fan 4's original read
    # and its store. The set of register accesses is otherwise unchanged.
    expected_reads = [fan for fan, duty in expected]
    expected_reads[6:9] = [4, 4, 5]
    assert register_reads == expected_reads
    assert suspended is None
    if enabled:
        assert bypassed == ([] if pulse else [160, 160]), bypassed
    if sampled:
        assert len(discarded_samples) == 6, discarded_samples
        print(f"sampled worker: {len(discarded_samples)} out-of-frame sample sites ignored")
    print(f"pulse={pulse} enabled={enabled}: interrupted={later}, recovered={recovered}, "
          f"after reissue={(86, 86, recovered[2])}, expiry={(86,) * 3}, stop/resume=93/86, "
          f"auto clear=86, relocated and out-of-range fan 5={(held, 86, held)}; {len(stores)} register read/write pairs")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("worker qualification requires enabled assertions")
    reference = Path(sys.argv[1]).read_bytes()
    with tempfile.TemporaryDirectory() as directory:
        policy = compile_policy(Path(directory))
        assert platform_mapping(reference, 24, 11) == (0x1AA000, 0x30000)
        print("boot backing: HEALTH 11, CHIF 14 and BMC 11 select segment 140, platdef_health, 192 KiB")
        base, length = platform_mapping(reference, 8, 11)
        last = base + length - 0x62
        guard = BoundedHold(policy)
        for address in (base, last):
            assert guard.can_sample_record(address, address + 0x30, 1, 1)
            assert not guard.can_sample_record(address, address + 0x31, 1, 1)
        for resolved, mapped in ((0, 0), (0, 1), (1, 0), (1, 2)):
            assert not guard.can_sample_record(base, base + 0x30, resolved, mapped)
        for address in (0, base - 1, last + 1, base + length, 0xFFFFFFF0, 0xFFFFFFFF):
            assert not guard.can_sample_record(address, (address + 0x30) & 0xFFFFFFFF, 1, 1)
        print(f"ARM record guard: accepted inclusive range {base:#x}..{last:#x}, rejected overflow and wrong descriptor")
        check_record_publication(reference)
        check_chif_initializer(reference)
        check_reload_waits(reference, None)
        for handle in (101, 102, 103):
            check_reload_waits(reference, handle)
        check_reload_waits(reference, 102, halt_returns=True)
        for entry in (0xE780D0, 0xE78238):
            for status in (0, 1):
                check_mapping_failure(reference, entry, status)
        check_sampled_issue(reference, policy)
        check_native_record_reads(reference, policy)
        check_record_lifetime(reference, policy)
        for transient in (False, True):
            for setting in (None, False, True):
                check_worker(reference, policy, setting, transient)
        for transient in (False, True):
            check_worker(reference, policy, True, transient, sampled=True)
        for setting in (None, False, True):
            check_worker(reference, policy, setting, False, include_front=True)
            check_worker(reference, policy, setting, False, wait_failures=True)
        check_worker(reference, policy, True, False, include_front=True, sampled=True)
        check_worker(reference, policy, True, False, wait_failures=True, sampled=True)
