"""Join two HEALTH synchronization calls to its fan constructor on one native namespace."""

import struct

from unicorn import UC_ERR_READ_UNMAPPED, UC_HOOK_CODE, UC_HOOK_MEM_READ_UNMAPPED, Uc, UcError
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R12,
                               UC_ARM_REG_SP)

from fan_sleep import check_deadline, dispatch_root_on_wait, return_task_service, word
from child_association import enter_task_supervisor
from initial_task_services import page_descriptor, publish_current_request


def check_fan_creation(cpu: Uc, guest: Uc, buffers: dict[int, tuple[int, int]], publish_platform: bool) -> list[dict[str, int | str]]:
    """Select native initializer slices and verify the activated child's first fan wait."""
    events: list[dict[str, int | str]] = []
    bias = 0xe150d0 - 0x390d0
    parent = word(cpu, 0x203b5b4c)
    parent_frame = guest.context_save()
    for site, slot in ((0xe40440, 0xc2e94), (0xe40460, 0xc8a6c)):
        guest.emu_start(site - bias, 0, count=10000)
        assert guest.reg_read(UC_ARM_REG_R1) == 93
        status, handle = return_task_service(cpu, guest, buffers, 93, site + 8 - bias)
        assert status == 0 and word(guest, slot) == handle
        events.append(dict(event="native semaphore publication", site=site - bias, slot=slot, handle=handle))
    guest.context_restore(parent_frame)
    if publish_platform:
        events.extend(check_platform_region(cpu, guest, buffers))
        guest.context_restore(parent_frame)
    fan_sem = word(guest, 0xc8a6c)
    assert fan_sem != word(guest, 0xc2e94)
    guest.emu_start(0xe1afac - bias, 0xe1afc4 - bias, count=16)
    assert guest.reg_read(UC_ARM_REG_PC) == 0xe1afc4 - bias and word(guest, 0x17d81dc) == 0
    guest.emu_start(0xe1afe4 - bias, 0, count=100000)
    publish_current_request(cpu, parent)
    task_handle = 0
    for op in (94, 94, 45, 34, 24, 35, 95, 92, 33, 46, 105, 179, 179, 52, 116, 57, 133, 141, 137, 54):
        target = guest.reg_read(UC_ARM_REG_R0)
        assert guest.reg_read(UC_ARM_REG_R1) == op
        if op == 92:
            assert bytes(guest.mem_read(guest.reg_read(UC_ARM_REG_R3), 4)) == b"fan\0"
        status, value = return_task_service(cpu, guest, buffers, op)
        assert status == 0
        events.append(dict(event="fan constructor service", operation=op, target=target, status=status, result=value))
        if op == 24:
            task_handle = value
        if op == 54:
            assert target == task_handle
    table = word(cpu, word(cpu, parent + 0x78) + 0x3c)
    child = word(cpu, table + (task_handle - 1) * 64 + 16)
    entry, sp, lr = (word(cpu, child + offset) for offset in (0x1c, 0x18, 0x14))
    lower, upper = struct.unpack("<II", cpu.mem_read(child + 0x1ec, 8))
    assert entry == 0x390d0 and upper - lower == 8192 and sp == upper - 4
    assert word(cpu, child + 0xac) == 127 and word(cpu, child + 0x158) == 0
    events.append(dict(event="activated fan task", owner=parent, task=child, handle=task_handle, priority=127,
                       entry=entry, sp=sp, stack_lower=lower, stack_upper=upper))
    # Selection is modeled. The stock scheduler tail restores the chosen task.
    cpu.mem_write(0x203b5b4c, struct.pack("<I", child))
    publish_current_request(cpu, child)
    frame = cpu.context_save()
    entry_page = entry & ~4095
    cpu.mem_map(entry_page, 4096, 5)
    cpu.mem_write(entry_page, bytes(guest.mem_read(entry_page, 4096)))
    try:
        # The schedule-root control records system mode and this scheduler stack/link pair.
        scheduler_sp, scheduler_lr = struct.unpack("<II", cpu.mem_read(0x200c2eb8, 8))
        assert (scheduler_sp, scheduler_lr) == (0x1803fa4, 0x2009f428)
        cpu.reg_write(UC_ARM_REG_CPSR, 0x1f)
        cpu.reg_write(UC_ARM_REG_SP, scheduler_sp)
        cpu.reg_write(UC_ARM_REG_LR, scheduler_lr)
        cpu.reg_write(UC_ARM_REG_R0, child)
        cpu.emu_start(0x200b0a0c, entry, count=2048)
        assert cpu.reg_read(UC_ARM_REG_PC) == entry
        assert cpu.reg_read(UC_ARM_REG_SP) == sp and cpu.reg_read(UC_ARM_REG_LR) == lr
        status = cpu.reg_read(UC_ARM_REG_CPSR)
        assert status & 31 == 16
        guest.reg_write(UC_ARM_REG_CPSR, status)
        for register in (*range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1), UC_ARM_REG_SP, UC_ARM_REG_LR):
            guest.reg_write(register, cpu.reg_read(register))
        events.append(dict(event="stock fan context return", entry=entry, sp=sp, lr=lr, cpsr=status))
    finally:
        cpu.mem_unmap(entry_page, 4096)
        cpu.context_restore(frame)
    guest.emu_start(entry, 0, count=100000)
    assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (5, 152)
    status, _ = return_task_service(cpu, guest, buffers, 152)
    assert status == 12
    events.append(dict(event="child startup service", target=5, operation=152, status=status))
    assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (fan_sem, 153)
    assert guest.reg_read(UC_ARM_REG_R2) == 0x39118
    events.append(dict(event="child fan wait requested", owner=child, target=fan_sem, operation=153, caller=0x39118))
    semaphore_record = table + (fan_sem - 1) * 64
    other_record = table + (word(guest, 0xc2e94) - 1) * 64
    before = struct.unpack("<16I", cpu.mem_read(semaphore_record, 64))
    service_before = bytes(cpu.mem_read(other_record, 64))
    status, _ = return_task_service(cpu, guest, buffers, 153, 0x39118)
    after = struct.unpack("<16I", cpu.mem_read(semaphore_record, 64))
    assert before[7:9] == (0, 0) and after[7:9] == (1, child)
    assert bytes(cpu.mem_read(other_record, 64)) == service_before
    for index, (old, new) in enumerate(zip(before, after, strict=True)):
        if old != new:
            events.append(dict(event="fan semaphore word changed", offset=index * 4, old=old, new=new))
    assert status == 0 and guest.reg_read(UC_ARM_REG_PC) == 0x39118
    events.append(dict(event="child fan wait returned", owner=child, target=fan_sem, status=status))
    # Continue from acquisition until the first missing platform input is actually consumed.
    accesses: list[tuple[int, int, int]] = []

    def record_missing_read(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> bool:
        """Record the unresolved input and leave the access unmapped."""
        accesses.append((machine.reg_read(UC_ARM_REG_PC), address, size))
        return False

    pass_sites: list[int] = []
    mode: list[int] = []

    def observe_pass(machine: Uc, pc: int, size: int, data: object) -> None:
        """Record the empty-table pass at stock thermal and output routines."""
        pass_sites.append(pc)
        if pc == 0x391c0:
            mode.append(word(machine, machine.reg_read(UC_ARM_REG_R6)))

    probes = []
    if publish_platform:
        for site in (0x9dd70, 0x391c0, 0x3942c, 0xe12c5c - bias, 0xe12304 - bias, 0xe1123c - bias,
                     0xe0ffdc - bias, 0xdfcd90 - bias):
            probes.append(guest.hook_add(UC_HOOK_CODE, observe_pass, begin=site, end=site))
    hook = guest.hook_add(UC_HOOK_MEM_READ_UNMAPPED, record_missing_read)
    try:
        guest.emu_start(0x39118, 0, count=20000)
    except UcError as error:
        if error.errno != UC_ERR_READ_UNMAPPED:
            raise
    finally:
        guest.hook_del(hook)
    if publish_platform:
        assert not accesses
        for _ in range(3):
            assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (5, 152)
            status, _ = return_task_service(cpu, guest, buffers, 152)
            assert status == 12
            events.append(dict(event="child pass service", handle=5, operation=152, status=status))
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (fan_sem, 88)
        assert word(cpu, semaphore_record + 32) == child
        status, _ = return_task_service(cpu, guest, buffers, 88, 0x39458)
        assert guest.reg_read(UC_ARM_REG_PC) == 0x39458
        assert status == 0 and word(cpu, semaphore_record + 32) == 0
        for probe in probes:
            guest.hook_del(probe)
        assert pass_sites == [0x391c0, 0x9dd70, 0x3942c] and mode == [2]
        events.append(dict(event="child empty-platform pass", mode=mode[0], count_read_pc=0x9dd70,
                           release_path_pc=0x3942c, pwm_dispatch_calls=0))
        micros = guest.reg_read(UC_ARM_REG_R0)
        assert micros == 2000000
        events.append(dict(event="child released semaphore and requested sleep", child=child, semaphore=fan_sem,
                           sleep_us=micros))
        guest.emu_start(0x39458, 0, count=10000)
        timer = 0
        for operation in (72, 67, 70):
            target = guest.reg_read(UC_ARM_REG_R0)
            assert guest.reg_read(UC_ARM_REG_R1) == operation
            assert target == (timer if operation == 70 else 6)
            if operation == 70:
                packet = guest.reg_read(UC_ARM_REG_R3)
                assert lower <= packet <= upper - 32
                physical, _ = buffers[packet & ~4095]
                assert page_descriptor(cpu, 0xa000000 + packet) & ~4095 == physical
                events.append(dict(event="child timer arguments", packet=packet, physical_page=physical))
            status, value = return_task_service(cpu, guest, buffers, operation)
            assert status == 0
            if operation == 67:
                timer = value
            events.append(dict(event="child sleep service", target=target, operation=operation, status=status, value=value))
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (timer, 153)
        owner, _, _, _, _ = enter_task_supervisor(cpu, guest)
        assert owner == child
        cpu.emu_start(0x20001008, 0x200b0a00, count=20000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b0a00 and word(cpu, child + 0x158) == 21
        timer_record = table + (timer - 1) * 64
        assert struct.unpack("<II", cpu.mem_read(timer_record + 32, 8)) == (62, 0)
        events.append(dict(event="constructed fan child asleep", child=child, timer=timer, deadline_seconds=62))
        buckets = word(cpu, 0x200c2e24)
        child_queue = buckets + 127 * 16
        assert bytes(cpu.mem_read(child_queue, 8)) == bytes(8)
        parked_frame = bytes(cpu.mem_read(child + 0x14, 12))
        root, root_pc = dispatch_root_on_wait(cpu, child)
        events.append(dict(event="dispatch during child sleep", selected=root, entry=root_pc,
                           priority=word(cpu, root + 0xac), child_priority=127, peers=0))
        events.extend(check_deadline(cpu, child, timer_record, micros, "fan"))
        assert struct.unpack("<II", cpu.mem_read(child_queue, 8)) == (child, child)
        assert struct.unpack("<III", cpu.mem_read(child + 0xa0, 12)) == (child_queue, 0, 0)
        assert bytes(cpu.mem_read(child + 0x14, 12)) == parked_frame
        resume_lr, resume_sp, resume_pc = struct.unpack("<III", parked_frame)
        assert word(cpu, 0x203b5b4c) == root and word(cpu, word(cpu, 0x203b5b48)) == root
        events.append(dict(event="fan child queue after expiry", child=child, current=root, priority=127,
                           peer_tasks_ahead=0, ready_in_bucket=1, saved_pc=resume_pc, saved_sp=resume_sp,
                           saved_lr=resume_lr))
        return events
    assert accesses == [(0x9dd70, 0x1f48, 2)]
    assert guest.reg_read(UC_ARM_REG_R3) == 0xd63f4 and word(guest, 0xd63f4) == 0
    assert word(cpu, semaphore_record + 32) == child
    events.append(dict(event="unresolved platform-table read", pc=accesses[0][0], address=accesses[0][1],
                       size=accesses[0][2], pointer_slot=0xd63f4, base=0, lock_owner=child))
    return events


def check_platform_region(cpu: Uc, guest: Uc, buffers: dict[int, tuple[int, int]]) -> list[dict[str, int | str]]:
    """Trace the native producer of the platform-table pointer to its first clock read."""
    slot = 0xd63f4
    assert word(guest, slot) == 0
    guest.emu_start(0x64480, 0, count=20000)
    assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (11, 7)
    status, base = return_task_service(cpu, guest, buffers, 7, 0x9b838)
    assert status == 0 and guest.reg_read(UC_ARM_REG_PC) == 0x9b838
    assert word(guest, slot) == base == 0x18f000
    descriptor = page_descriptor(cpu, 0xa000000 + base)
    assert descriptor & 3 == 2
    count_address = base + 0x1f48
    count_page = page_descriptor(cpu, 0xa000000 + count_address) & ~4095
    count = int.from_bytes(guest.mem_read(count_address, 2), "little")
    assert int.from_bytes(cpu.mem_read(count_page + (count_address & 4095), 2), "little") == count == 0
    guest.emu_start(0x9b838, 0x9b848, count=8)
    assert guest.reg_read(UC_ARM_REG_PC) == 0x9b848
    counter = guest.reg_read(UC_ARM_REG_R2)
    assert counter == 0x1f10098 and page_descriptor(cpu, 0xa000000 + counter) == 0
    assert not any(start <= counter <= end for start, end, _ in guest.mem_regions())
    return [dict(event="platform region published", handle=11, operation=7, status=status, slot=slot,
                 base=base, physical=descriptor & ~4095, first_count_address=count_address, first_count=count),
            dict(event="platform initialization needs clock mapping", pc=0x9b848, address=counter,
                 page_descriptor=0)]
