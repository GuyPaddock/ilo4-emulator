"""Replay fan sleep and scanner receive timing on the initialized HEALTH caller."""

import struct

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5,
                               UC_ARM_REG_R6, UC_ARM_REG_R12, UC_ARM_REG_SP)

from child_association import enter_task_supervisor
from initial_task_services import page_descriptor, publish_current_request
from root_timer import deliver_clock_interrupt


def word(machine: Uc, address: int) -> int:
    """Read a guest or supervisor word."""
    return int.from_bytes(machine.mem_read(address, 4), "little")


def return_task_service(cpu: Uc, guest: Uc, buffers: dict[int, tuple[int, int]], operation: int,
                        until: int = 0) -> tuple[int, int]:
    """Run a synchronous stock service and transfer the return frame to user execution."""
    saved = cpu.context_save()
    _, pc, sp, lr, status = enter_task_supervisor(cpu, guest)
    code = pc & ~4095
    cpu.mem_map(code, 4096, 5)
    cpu.mem_write(code, bytes(guest.mem_read(code, 4096)))
    alias = 0
    if operation in (45, 46, 70, 94, 95, 179) and guest.reg_read(UC_ARM_REG_R3):
        local = guest.reg_read(UC_ARM_REG_R3) & ~4095
        physical, pointer = buffers[local]
        alias = 0xa000000 + local
        assert page_descriptor(cpu, alias) & ~4095 == physical
        assert cpu.mem_read(physical, 4096) == guest.mem_read(local, 4096)
        cpu.mem_map_ptr(alias, 4096, 3, pointer)
    elif operation == 92:
        local = guest.reg_read(UC_ARM_REG_R3) & ~4095
        alias = 0xa000000 + local
        physical = page_descriptor(cpu, alias) & ~4095
        page = bytes(guest.mem_read(local, 4096))
        assert bytes(cpu.mem_read(physical, 4096)) == page
        cpu.mem_map(alias, 4096, 1)
        cpu.mem_write(alias, page)
    try:
        cpu.emu_start(0x20001008, pc, count=20000)
        assert cpu.reg_read(UC_ARM_REG_PC) == pc and cpu.reg_read(UC_ARM_REG_CPSR) == status
        assert cpu.reg_read(UC_ARM_REG_SP) == sp and cpu.reg_read(UC_ARM_REG_LR) == lr
        result, value = cpu.reg_read(UC_ARM_REG_R0), cpu.reg_read(UC_ARM_REG_R3)
        for register in range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1):
            guest.reg_write(register, cpu.reg_read(register))
        guest.reg_write(UC_ARM_REG_CPSR, status)
        guest.reg_write(UC_ARM_REG_SP, sp)
        guest.reg_write(UC_ARM_REG_LR, lr)
    finally:
        if alias:
            cpu.mem_unmap(alias, 4096)
        cpu.mem_unmap(code, 4096)
        cpu.context_restore(saved)
    guest.emu_start(pc, until, count=20000)
    return result, value


def check_fan_sleep(cpu: Uc, guest: Uc, buffers: dict[int, tuple[int, int]], epoch: bool) -> list[dict[str, int | str]]:
    """Select the stock worker prologue and sleep tail on initialized HEALTH task storage."""
    task = word(cpu, 0x203b5b4c)
    # Select the prologue for its real configuration pointer, then the post-release tail.
    guest.emu_start(0x390d0, 0x390e4, count=10)
    assert guest.reg_read(UC_ARM_REG_PC) == 0x390e4
    rate = word(guest, guest.reg_read(UC_ARM_REG_R6) + 4)
    guest.emu_start(0x3944c, 0x39458, count=10)
    micros = guest.reg_read(UC_ARM_REG_R0)
    guest.emu_start(0x39458, 0x17a5194, count=2000)
    assert guest.reg_read(UC_ARM_REG_PC) == 0x17a5194
    seconds, fraction = struct.unpack("<II", guest.mem_read(guest.reg_read(UC_ARM_REG_R5), 8))
    assert rate == seconds == 2 and micros == 2000000 and fraction == 0
    tls = guest.reg_read(UC_ARM_REG_R4)
    clock = word(guest, 0x17d8010)
    assert clock == 6 and word(guest, tls + 244) == 0
    events = [dict(event="fan sleep request", owner=task, clock=clock, rate=rate,
                   microseconds=micros, seconds=seconds, fraction=fraction, boot_epoch=int(epoch))]
    guest.emu_start(0x17a5194, 0, count=2000)
    timer = 0
    for operation in (72, 67, 70):
        obj = guest.reg_read(UC_ARM_REG_R0)
        assert guest.reg_read(UC_ARM_REG_R1) == operation and obj == (timer if operation == 70 else clock)
        result, value = return_task_service(cpu, guest, buffers, operation)
        assert result == (118 if operation == 70 and not epoch else 0)
        event = dict(event="sleep supervisor return", object=obj, operation=operation, status=result)
        if operation == 72:
            assert value == 5
            event.update(clock_class=value)
        if operation == 67:
            timer = word(guest, tls + 244)
            assert timer == value == 45
            event.update(timer=timer)
        events.append(event)
    obj, op = guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)
    events.append(dict(event="next sleep service", object=obj, operation=op))
    if not epoch:
        assert (obj, op) == (4, 162)
        return events
    assert (obj, op) == (timer, 153)
    owner, _, _, _, _ = enter_task_supervisor(cpu, guest)
    assert owner == task
    cpu.emu_start(0x20001008, 0x200b0a00, count=20000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b0a00 and word(cpu, task + 0x158) == 21
    namespace = word(cpu, task + 0x78)
    record = word(cpu, namespace + 0x3c) + (timer - 1) * 64
    assert word(cpu, record) == timer << 6 | 7 and word(cpu, record + 48) == 0x200ef33c
    assert struct.unpack("<II", cpu.mem_read(record + 32, 8)) == (62, 0)
    events.append(dict(event="blocked sleep", owner=owner, timer=timer, state=21, deadline_seconds=62))
    events.extend(check_deadline(cpu, task, record, 2000000, "fan"))
    return events


def check_deadline(cpu: Uc, task: int, record: int, deadline_us: int, worker: str) -> list[dict[str, int | str]]:
    """Deliver board clock callbacks and inspect the wait owner after deferred expiry."""
    events = []
    for ticks in (*range(100000, deadline_us, 100000), deadline_us - 1, deadline_us):
        deliver_clock_interrupt(cpu, ticks)
        queued = word(cpu, 0x203b5b54)
        assert queued == (0x200ef360 if ticks == deadline_us else 0)
        assert word(cpu, task + 0x158) == 21
        if ticks >= deadline_us - 1:
            events.append(dict(event=f"{worker} deadline callback", counter=ticks, queued=queued, state=21))
    cpu.reg_write(UC_ARM_REG_R0, 0x203b5b54)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
    cpu.emu_start(0x2009ebc0, 0x11000, count=20000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and word(cpu, 0x203b5b54) == 0
    assert not word(cpu, record + 28) & 256
    state = word(cpu, task + 0x158)
    assert state == 0
    if worker == "fan":
        events.append(dict(event="sleep owner runnable", owner=task, state=state))
    else:
        events.append(dict(event="receive after deferred expiry", owner=task, state=state))
    return events


def dispatch_root_on_wait(cpu: Uc, task: int) -> tuple[int, int]:
    """Run the stock scheduler to the staged root entry while the caller waits."""
    head_before = word(cpu, word(cpu, 0x203b5b48))
    entry = word(cpu, head_before + 28)
    assert head_before != task and entry == 0x2009d6e0 and word(cpu, head_before + 0xac) == 255

    def stop_at_entry(machine: Uc, address: int, size: int, data: object) -> None:
        """Stop before root executes its staged initial entry a second time."""
        machine.emu_stop()

    hook = cpu.hook_add(UC_HOOK_CODE, stop_at_entry, begin=entry, end=entry)
    try:
        cpu.emu_start(0x200b0a00, entry, count=30000)
    finally:
        cpu.hook_del(hook)
    assert cpu.reg_read(UC_ARM_REG_PC) == entry and word(cpu, 0x203b5b4c) == head_before
    assert cpu.reg_read(UC_ARM_REG_SP) == word(cpu, head_before + 24)
    assert word(cpu, task + 0x158) == 21
    return head_before, entry


def check_scan_receive(cpu: Uc, guest: Uc, buffers: dict[int, tuple[int, int]], create_endpoint: bool) -> list[dict[str, int | str]]:
    """Enter the scanner's first receive on the initialized HEALTH caller."""
    task = word(cpu, 0x203b5b4c)
    tls = guest.reg_read(UC_ARM_REG_R4)
    clock = word(guest, 0x17d8010)
    assert clock == 6 and word(guest, tls + 244) == 0
    publish_current_request(cpu, task)
    events = []
    if create_endpoint:
        # Select HEALTH’s endpoint initializer on the same namespace used by the receive.
        guest.emu_start(0x15590, 0, count=2000)
        operation = guest.reg_read(UC_ARM_REG_R1)
        assert operation == 58
        status, value = return_task_service(cpu, guest, buffers, operation, 0x155a4)
        events.append(dict(event="scanner endpoint setup", operation=operation, status=status, value=value,
                           pc=guest.reg_read(UC_ARM_REG_PC), handle=word(guest, 0xc2ea8)))
        assert guest.reg_read(UC_ARM_REG_PC) == 0x155a4 and status == 0, events
    # Run the worker frame setup, omitting only the entry log call.
    guest.emu_start(0x10fe4, 0x11000, count=16)
    assert guest.reg_read(UC_ARM_REG_PC) == 0x11000
    guest.emu_start(0x11004, 0x1104c, count=1000)
    assert guest.reg_read(UC_ARM_REG_PC) == 0x1104c
    endpoint = guest.reg_read(UC_ARM_REG_R0)
    transfer = guest.reg_read(UC_ARM_REG_R1)
    interval = guest.reg_read(UC_ARM_REG_R2)
    assert word(guest, transfer + 8) == 4
    assert struct.unpack("<II", guest.mem_read(interval, 8)) == (1, 0)
    events.append(dict(event="scanner receive call", owner=task, endpoint=endpoint, seconds=1, bytes=4))
    guest.emu_start(0x1104c, 0, count=2000)
    for operation in (72, 67):
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (clock, operation)
        status, value = return_task_service(cpu, guest, buffers, operation)
        assert status == 0
        events.append(dict(event="receive clock service", operation=operation, value=value, status=status))
    assert word(guest, tls + 244) == value
    assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (4, 63)
    status, slot = return_task_service(cpu, guest, buffers, 63)
    events.append(dict(event="receive request allocation", status=status, slot=slot,
                       task_local_request=word(guest, tls + 268)))
    assert bool(endpoint) == create_endpoint and status == 0 and slot == word(guest, tls + 268)
    assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (1, 4)
    status, value = return_task_service(cpu, guest, buffers, 4, 0x11050)
    events.append(dict(event="receive endpoint service", status=status, value=value,
                       pc=guest.reg_read(UC_ARM_REG_PC), r0=guest.reg_read(UC_ARM_REG_R0),
                       r1=guest.reg_read(UC_ARM_REG_R1)))
    if create_endpoint:
        assert status == 0 and guest.reg_read(UC_ARM_REG_R1) == 153
        status, value = return_task_service(cpu, guest, buffers, 153)
        events.append(dict(event="receive initial poll", status=status, value=value,
                           object=guest.reg_read(UC_ARM_REG_R0), next_op=guest.reg_read(UC_ARM_REG_R1)))
        timer = word(guest, tls + 244)
        assert status == 225 and (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (timer, 70)
        status, _ = return_task_service(cpu, guest, buffers, 70)
        namespace = word(cpu, task + 0x78)
        record = word(cpu, namespace + 0x3c) + (timer - 1) * 64
        deadline = struct.unpack("<II", cpu.mem_read(record + 32, 8))
        assert status == 0 and deadline == (61, 0)
        events.append(dict(event="receive timer armed", timer=timer, deadline_seconds=deadline[0],
                           next_object=guest.reg_read(UC_ARM_REG_R0), next_op=guest.reg_read(UC_ARM_REG_R1)))
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (word(guest, tls + 240), 61)
        status, _ = return_task_service(cpu, guest, buffers, 61)
        events.append(dict(event="receive task-local service", status=status, next_object=guest.reg_read(UC_ARM_REG_R0),
                           next_op=guest.reg_read(UC_ARM_REG_R1)))
        assert status == 16 and (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (slot, 59)
        status, _ = return_task_service(cpu, guest, buffers, 59)
        events.append(dict(event="receive request service", status=status, next_object=guest.reg_read(UC_ARM_REG_R0),
                           next_op=guest.reg_read(UC_ARM_REG_R1)))
        assert status == 0 and (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (49, 153)
        owner, pc, _, _, _ = enter_task_supervisor(cpu, guest)
        assert owner == task
        cpu.emu_start(0x20001008, 0x200b0a00, count=20000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b0a00 and word(cpu, task + 0x158) == 21
        events.append(dict(event="scanner receive blocked", owner=owner, user_return=pc, state=21))
        head_before, entry = dispatch_root_on_wait(cpu, task)
        events.append(dict(event="dispatch on scanner wait", selected=head_before, entry=entry, selected_priority=255,
                           receiver_priority=word(cpu, task + 0xac), receiver_state=21))
        events.extend(check_deadline(cpu, task, record, 1000000, "scan"))
        assert word(cpu, 0x203b5b4c) == head_before
        events.append(dict(event="current task after receive expiry", selected=head_before,
                           ready_head=word(cpu, word(cpu, 0x203b5b48)), receiver_state=word(cpu, task + 0x158)))
    else:
        assert status == guest.reg_read(UC_ARM_REG_R0) == 16 and guest.reg_read(UC_ARM_REG_PC) == 0x11050
    return events
