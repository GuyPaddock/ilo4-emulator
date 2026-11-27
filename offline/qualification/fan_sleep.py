"""Replay the fan sleep tail using the initial HEALTH task as its service owner."""

import struct

from unicorn import Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5,
                               UC_ARM_REG_R6, UC_ARM_REG_R12, UC_ARM_REG_SP)

from child_association import enter_task_supervisor
from initial_task_services import page_descriptor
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
    for ticks in (*range(100000, 2000000, 100000), 1999999, 2000000):
        deliver_clock_interrupt(cpu, ticks)
        queued = word(cpu, 0x203b5b54)
        assert queued == (0x200ef360 if ticks == 2000000 else 0)
        assert word(cpu, task + 0x158) == 21
        if ticks >= 1999999:
            events.append(dict(event="fan deadline callback", counter=ticks, queued=queued, state=21))
    cpu.reg_write(UC_ARM_REG_R0, 0x203b5b54)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
    cpu.emu_start(0x2009ebc0, 0x11000, count=20000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and word(cpu, 0x203b5b54) == 0
    assert word(cpu, task + 0x158) == 0 and not word(cpu, record + 28) & 256
    events.append(dict(event="sleep owner runnable", owner=owner, state=0))
    return events
