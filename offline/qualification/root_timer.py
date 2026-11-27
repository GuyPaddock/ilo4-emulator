"""Exercise the board clock callback and scheduler on root's stock timed wait."""

import struct

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R12, UC_ARM_REG_SP)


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
