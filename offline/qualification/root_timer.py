"""Exercise the board clock callback and scheduler on root's stock timed wait."""

import struct
from collections.abc import Callable

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R12, UC_ARM_REG_SP, UC_ARM_REG_SPSR)

from retry_lookup import word


def deliver_clock_interrupt(cpu: Uc, counter: int) -> None:
    """Deliver the modeled board counter at a stock callback boundary."""
    saved = cpu.context_save()
    cpu.mem_write(0xc0000098, struct.pack("<Q", counter))
    cpu.reg_write(UC_ARM_REG_R0, 0x10200)
    cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.emu_start(0x2001e8a8, 0x11000, count=100000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
    cpu.context_restore(saved)


def q32(cpu: Uc, address: int) -> int:
    """Read the native seconds and fraction at a clock or timer record."""
    seconds, fraction = struct.unpack("<II", cpu.mem_read(address, 8))
    return seconds << 32 | fraction


def queue_next_clock_deadline(cpu: Uc, deliver: Callable[[Uc, int], None]) -> int:
    """Find the first counter tick at which the native callback queues work."""
    active = word(cpu, 0x203b5b4c)
    assert word(cpu, 0x203b5b54) == 0 and word(cpu, 0x200ef3c0) == 0x200ef3c8
    now, = struct.unpack("<Q", cpu.mem_read(0xc0000098, 8))
    deliver(cpu, now)
    deadline = q32(cpu, 0x200ef3c8)
    interval_q32 = deadline - q32(cpu, 0x200ef3dc)
    assert interval_q32 > 0 and word(cpu, 0x203b5b54) == 0
    estimate = now + ((interval_q32 * 1000000 + (1 << 32) - 1) >> 32)
    # Converting the difference between two Q32 values can miss the native tick by one count.
    before = max(now, estimate - 2)
    deliver(cpu, before)
    assert q32(cpu, 0x200ef3dc) < deadline and word(cpu, 0x203b5b54) == 0
    for tick in range(before + 1, estimate + 2):
        deliver(cpu, tick)
        queued = word(cpu, 0x203b5b54)
        assert word(cpu, 0x203b5b4c) == active
        if queued:
            assert queued == 0x200ef360 and q32(cpu, 0x200ef3dc) >= deadline
            return tick
        assert q32(cpu, 0x200ef3dc) < deadline
    raise AssertionError("Native deadline fell outside the clock conversion bracket")


def run_platform_retry_clock(cpu: Uc, root: int, inet_server: int, health: int,
                             health_timer: int, application_tasks: set[int]) -> list[dict[str, int | str]]:
    """Run the stock kernel tasks and deliver modeled interrupts up to the HEALTH retry deadline."""
    assert word(cpu, 0x203b5b4c) == root and cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 31
    health_frame = struct.unpack("<2I", cpu.mem_read(health + 24, 8))
    health_deadline = q32(cpu, health_timer + 32)
    assert health_deadline - q32(cpu, 0x200ef3dc) == 1 << 29
    assert word(cpu, health + 0x158) == 21

    # Execute a bounded portion of Initial before the first modeled interrupt.
    # The instruction budget describes the replay, independently of board time.
    first_pc = cpu.reg_read(UC_ARM_REG_PC)
    cpu.emu_start(first_pc, 0, count=800_000)
    assert word(cpu, 0x203b5b4c) == root and cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 31
    events: list[dict[str, int | str]] = [
        dict(event="cold kernel Initial advanced before modeled clock interrupt", task=root,
             entry=first_pc, pc=cpu.reg_read(UC_ARM_REG_PC), instructions=800_000)
    ]
    tail = 0x200b0b0c
    for turn in range(128):
        active = word(cpu, 0x203b5b4c)
        entry = cpu.reg_read(UC_ARM_REG_PC)
        assert cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 31
        label = bytes(cpu.mem_read(word(cpu, active + 0xc4), word(cpu, active + 0xc8)))
        if turn == 0 or label == b"Idle":
            assert (active == root and turn == 0) or (entry == 0x200b72fc and word(cpu, active + 0x90) == 0)
            deadline = q32(cpu, word(cpu, 0x200ef3c0))
            assert deadline <= health_deadline
            counter = queue_next_clock_deadline(cpu, deliver_clock_interrupt)
            events.append(dict(event="modeled cold platform clock interrupt", task=active, pc=entry,
                               deadline_q32=deadline, board_counter=counter))
            cpu.reg_write(UC_ARM_REG_R0, active)
            start = 0x200b0a00
        else:
            assert active in (root, inet_server) and entry == word(cpu, active + 28)
            start = entry

        def stop_on_switch(machine: Uc, pc: int, size: int, data: object) -> None:
            """Stop at the stock return boundary when the scheduler has selected another task."""
            if word(machine, 0x203b5b4c) != active:
                machine.emu_stop()

        hook = cpu.hook_add(UC_HOOK_CODE, stop_on_switch, begin=tail, end=tail)
        try:
            cpu.emu_start(start, 0, count=200_000)
        finally:
            cpu.hook_del(hook)
        assert cpu.reg_read(UC_ARM_REG_PC) == tail and word(cpu, 0x203b5b54) == 0
        selected = word(cpu, 0x203b5b4c)
        stack, resume = struct.unpack("<2I", cpu.mem_read(selected + 24, 8))
        mode = cpu.reg_read(UC_ARM_REG_SPSR) & 31
        assert selected != active and word(cpu, selected + 0x158) == 0
        assert cpu.reg_read(UC_ARM_REG_LR) == resume and mode == (16 if selected in application_tasks else 31)
        cpu.emu_start(tail, resume, count=1)
        assert (cpu.reg_read(UC_ARM_REG_PC), cpu.reg_read(UC_ARM_REG_SP)) == (resume, stack)
        events.append(dict(event="native cold kernel task switch", task=active, state=word(cpu, active + 0x158),
                           selected=selected, priority=word(cpu, selected + 0x90), pc=resume, stack=stack, mode=mode))
        assert struct.unpack("<2I", cpu.mem_read(health + 24, 8)) == health_frame
        if mode == 16:
            assert deadline == health_deadline and word(cpu, health + 0x158) == 0
            events.append(dict(event="cold HEALTH retry timer made task runnable", task=health, selected=selected,
                               timer=health_timer, deadline_q32=health_deadline, board_counter=counter))
            return events
        assert word(cpu, health + 0x158) == 21
    raise AssertionError("Cold platform clock did not resume the application tasks")


def check_root_timer_delivery(cpu: Uc, initial: int, manager: int, idle: int, stepped: bool,
                              events: list[dict[str, int | str]]) -> None:
    """Verify the deadline on a persistent Idle context with two counter update schedules."""
    def word(address: int) -> int:
        return int.from_bytes(cpu.mem_read(address, 4), "little")

    # The callback reads frame offset 28. Supply a modeled zero argument on the scratch page.
    frame = 0x10200
    assert word(frame + 28) == 0
    initial_sp, resume = struct.unpack("<II", cpu.mem_read(initial + 24, 8))
    assert (initial_sp, resume) == (0x206ba9f0, 0x20090af8)
    assert word(0x200ef320) == 0x200043c8 and word(0x200ef324) == 0x2001e8d0
    assert (word(0x200ef3dc), word(0x200ef3e0)) == (60, 0)
    counters = (*range(1000, 125000, 1000), 124999, 125000) if stepped else (124999, 125000)
    events.append(dict(phase="counter schedule", callbacks=len(counters), first=counters[0]))
    for counter in counters:
        assert word(0x203b5b4c) == idle and cpu.reg_read(UC_ARM_REG_PC) == 0x200b72fc
        deliver_clock_interrupt(cpu, counter)
        at_deadline = counter == 125000
        queued = word(0x203b5b54)
        assert queued == (0x200ef360 if at_deadline else 0)
        assert word(initial + 0x158) == 21 and word(manager + 0x158) == 21
        if counter >= 124999:
            seconds, fraction = struct.unpack("<II", cpu.mem_read(0x200ef3dc, 8))
            assert seconds == 60 and fraction == (0x20000000 if at_deadline else 0x1fffef39)
            events.append(dict(phase="callback returned", counter=counter, seconds=seconds,
                               fraction=fraction, queued=queued, root_state=21))
        if word(0x203b5b34):
            # Model interrupt exit at Idle entry. The saved Idle frame still matches that PC and SP.
            assert struct.unpack("<II", cpu.mem_read(idle + 24, 8)) == (
                cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_PC))
            cpu.reg_write(UC_ARM_REG_R0, idle)
            cpu.emu_start(0x200b0a00, resume if at_deadline else 0x200b72fc, count=100000)
        assert word(0x203b5b54) == 0
        assert word(0x203b5b4c) == (initial if at_deadline else idle)
        assert cpu.reg_read(UC_ARM_REG_PC) == (resume if at_deadline else 0x200b72fc)
    assert word(initial + 0x158) == 0 and cpu.reg_read(UC_ARM_REG_SP) == initial_sp
    events.append(dict(phase="root timer resumed", task=initial, pc=resume, sp=initial_sp))
    cpu.emu_start(resume, 0x200833c8, count=50000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200833c8 and cpu.reg_read(UC_ARM_REG_R0) == 0
    cpu.emu_start(0x200833c8, 0x200833c4, count=1000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200833c4 and word(0x203b5b4c) == initial
    assert bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R0), 8)) == struct.pack("<II", 0, 0x20000000)
    events.append(dict(phase="wait returned and requested again", status=0, high=0, low=0x20000000))


def check_repeated_root_waits(cpu: Uc, initial: int, idle: int, events: list[dict[str, int | str]]) -> None:
    """Deliver all remaining deadlines until root leaves the retry loop and reads board RAM."""
    def stop_on_return(machine: Uc, address: int, size: int, data: object) -> None:
        """Stop on the caller even when Unicorn has cached a block spanning its continuation."""
        machine.emu_stop()

    cpu.mem_map(0x200c4000, 4096, 3)
    for cycle in range(2, 81):
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200833c4
        cpu.emu_start(0x200833c4, 0x200b72fc, count=1000000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b72fc
        assert cpu.mem_read(0x203b5b4c, 4) == struct.pack("<I", idle)
        assert cpu.mem_read(initial + 0x158, 4) == struct.pack("<I", 21)
        counter = cycle * 125000
        deliver_clock_interrupt(cpu, counter)
        assert cpu.mem_read(0x203b5b54, 4) == struct.pack("<I", 0x200ef360)
        cpu.reg_write(UC_ARM_REG_R0, idle)
        hook = cpu.hook_add(UC_HOOK_CODE, stop_on_return, begin=0x200833c8, end=0x200833c8)
        try:
            cpu.emu_start(0x200b0a00, 0x200833c8, count=100000)
        finally:
            cpu.hook_del(hook)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200833c8 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(0x203b5b4c, 4) == struct.pack("<I", initial)
        if cycle in (2, 40, 80):
            events.append(dict(phase="wait completed", cycle=cycle, counter=counter, status=0))
        target = 0x200833c4 if cycle < 80 else 0x20035234
        cpu.emu_start(0x200833c8, target, count=100000)
        assert cpu.reg_read(UC_ARM_REG_PC) == target
    destination, source, length = (cpu.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
    assert (destination, source, length) == (0x201129c0, 0x20000000, 28)
    events.append(dict(phase="board data copy requested", pc=0x20035234, source=source,
                       destination=destination, length=length))


def check_retry_deadline(cpu: Uc, waiters: dict[int, tuple[int, int]],
                         remaining_q32: int) -> list[dict[str, int | str]]:
    """Deliver two modeled timer callbacks and check the stock deferred-work boundary."""
    events: list[dict[str, int | str]] = []
    saved = cpu.context_save()
    registers = (*range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1), UC_ARM_REG_PC,
                 UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_CPSR)
    interrupted = tuple(cpu.reg_read(register) for register in registers)
    prefix = cpu.cpr_read(15, 0, 13, 0, 0, 0, False)
    assert interrupted[-1] & 31 == 16 and prefix != 0
    counter, = struct.unpack("<Q", cpu.mem_read(0xc0000098, 8))
    ticks, remainder = divmod(remaining_q32 * 1000000, 1 << 32)
    assert ticks > 0 and remainder == 0
    deadline = counter + ticks
    try:
        cpu.reg_write(UC_ARM_REG_CPSR, 0x93)
        cpu.cpr_write(15, 0, 13, 0, 0, 0, False, 0)
        for counter, expected_queue in ((deadline - 1, 0), (deadline, 0x200ef360)):
            deliver_clock_interrupt(cpu, counter)
            queued, = struct.unpack("<I", cpu.mem_read(0x203b5b54, 4))
            assert queued == expected_queue
            for task, frame in waiters.items():
                assert cpu.mem_read(task + 0x158, 4) == struct.pack("<I", 21)
                assert struct.unpack("<II", cpu.mem_read(task + 24, 8)) == frame
            events.append(dict(event="modeled retry clock callback", counter=counter, queued=queued,
                               waiting=len(waiters)))
    finally:
        cpu.context_restore(saved)
    assert tuple(cpu.reg_read(register) for register in registers) == interrupted
    assert cpu.cpr_read(15, 0, 13, 0, 0, 0, False) == prefix
    return events


def resume_from_idle(cpu: Uc, health: int, reporter: int, counter: int) -> dict[str, int | str]:
    """Deliver a modeled clock callback at Idle entry and execute the native interrupt-exit dispatch."""
    def word(address: int) -> int:
        return int.from_bytes(cpu.mem_read(address, 4), "little")

    idle = word(0x203b5b4c)
    frame = struct.unpack("<II", cpu.mem_read(idle + 24, 8))
    assert bytes(cpu.mem_read(word(idle + 0xc4), word(idle + 0xc8))) == b"Idle"
    assert word(idle + 0x90) == 0 and frame == (cpu.reg_read(UC_ARM_REG_SP), 0x200b72fc)
    assert cpu.reg_read(UC_ARM_REG_PC) == frame[1] and cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 31
    for tick, expected in ((counter - 1, 0), (counter, 0x200ef360)):
        deliver_clock_interrupt(cpu, tick)
        assert word(0x203b5b54) == expected and word(0x203b5b4c) == idle
        assert word(health + 0x158) == word(reporter + 0x158) == 21
        assert (cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_PC)) == frame
    assert word(0x203b5b34)
    cpu.reg_write(UC_ARM_REG_R0, idle)
    tail = 0x200b0b0c
    def stop_at_user_return(machine: Uc, pc: int, size: int, data: object) -> None:
        """Stop at the exception return even if its translated block spans the target."""
        if word(0x203b5b4c) != idle and machine.reg_read(UC_ARM_REG_SPSR) & 31 == 16:
            machine.emu_stop()

    hook = cpu.hook_add(UC_HOOK_CODE, stop_at_user_return, begin=tail, end=tail)
    try:
        cpu.emu_start(0x200b0a00, 0, count=300000)
    finally:
        cpu.hook_del(hook)
    assert cpu.reg_read(UC_ARM_REG_PC) == tail and word(0x203b5b54) == 0
    selected = word(0x203b5b4c)
    assert selected != idle and word(selected + 0x158) == word(health + 0x158) == 0
    assert word(reporter + 0x158) == 21 and word(selected + 0x90) == 127
    saved_sp, entry = struct.unpack("<II", cpu.mem_read(selected + 24, 8))
    assert cpu.reg_read(UC_ARM_REG_LR) == entry
    cpu.emu_start(tail, entry, count=1)
    assert cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 16
    assert (cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_PC)) == (saved_sp, entry)
    return dict(event="Idle timer dispatch restored user context", idle=idle, reporter=reporter,
                health=health, selected=selected, pc=entry, stack=saved_sp, board_counter=counter)
