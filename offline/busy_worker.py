"""Modeled interrupt delivery while the listener peer and USB parent are runnable."""

import os

from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC,
                               UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R12, UC_ARM_REG_SP, UC_ARM_REG_SPSR)

from check_busy_poll import GRID_US
from retry_lookup import local_slot, word
from root_timer import deliver_clock_interrupt, q32, queue_running_clock

PEER = 0x25753000
USB = 0x234B9000
FAN = 0x229EE000
POLL = 0x2264B000
MODE = os.environ["REPLAY_BUSY_WORKER"]
assert MODE in ("frozen", "tick", "grid")
REGS = (*range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1), UC_ARM_REG_SP, UC_ARM_REG_LR,
        UC_ARM_REG_PC, UC_ARM_REG_CPSR)
CLOCK = "modeled runnable clock sample"


def snapshot(machine):
    return (tuple(map(machine.reg_read, REGS)), machine.cpr_read(15, 0, 13, 0, 0, 0, False))


def sample(cpu, guest, task, prefix, base, events):
    """Queue work using the board callback. Leave dispatch to the next real kernel call."""
    assert word(cpu, 0x203B5B4C) == task and word(cpu, 0x203B5B54) == 0
    assert task in (PEER, USB) and word(cpu, task + 0x158) == 0
    assert base == int.from_bytes(cpu.mem_read(0xC0000098, 8), "little")
    timer = local_slot(cpu, word(cpu, FAN + 0x78), 407)
    assert timer == 0x229F2840 and word(cpu, timer) == 407 << 6 | 7
    assert word(cpu, timer + 12) == word(cpu, FAN + 0x124) != 0 and word(cpu, FAN + 0x158) == 21
    target = q32(cpu, timer + 32)
    before = q32(cpu, 0x200EF3DC)
    deadline = q32(cpu, 0x200EF3C8)
    assert before < deadline <= target
    kernel = snapshot(cpu), cpu.reg_read(UC_ARM_REG_SPSR)
    application = snapshot(guest)
    assert kernel[0][1] == application[1] == prefix
    counter = base
    if MODE == "tick":
        counter = queue_running_clock(cpu)
    elif MODE == "grid":
        # The same upper bound and upward rounding as the existing busy peripheral model.
        delay = min(GRID_US, ((target - before) * 1000000 + (1 << 32) - 1) >> 32)
        assert 0 < delay <= GRID_US
        counter += delay
        context = cpu.context_save()
        try:
            cpu.reg_write(UC_ARM_REG_CPSR, 0x93)
            cpu.cpr_write(15, 0, 13, 0, 0, 0, False, 0)
            deliver_clock_interrupt(cpu, counter)
        finally:
            cpu.context_restore(context)
    assert (snapshot(cpu), cpu.reg_read(UC_ARM_REG_SPSR)) == kernel and snapshot(guest) == application
    assert word(cpu, 0x203B5B4C) == task and word(cpu, FAN + 0x158) == 21
    now = q32(cpu, 0x200EF3DC)
    queued = word(cpu, 0x203B5B54)
    if MODE == "frozen":
        assert before == now and queued == 0
    else:
        assert deadline <= now and queued == 0x200EF360
    events.append(dict(event=CLOCK, task=task, mode=MODE, prefix=prefix, pc=guest.reg_read(UC_ARM_REG_PC),
                       base=base, counter=counter, before=before, now=now, deadline=deadline,
                       timer=timer, target=target, queued=queued))
    return counter


def continue_peer(cpu, guest, task, prefix, index, budget, traps, counter, events):
    assert task == PEER and budget == 40000000 and not traps
    assert (index, guest.reg_read(UC_ARM_REG_PC)) in (
        (14, 0x19D93B0), (11, 0x19DCD6C), (11, 0x19D931C), (11, 0x19D9414), (17, 0x19DC5BC))
    counter = sample(cpu, guest, task, prefix, counter, events)
    guest.emu_start(guest.reg_read(UC_ARM_REG_PC), 0, count=budget)
    assert traps == [2] and guest.reg_read(UC_ARM_REG_PC) == 0x1780A0C
    assert guest.reg_read(UC_ARM_REG_R0) == 6 and guest.reg_read(UC_ARM_REG_R1) == 69
    assert word(cpu, 0x203B5B54) == events[-1]["queued"]
    events.append(dict(event="peer reached supervisor call", task=task, index=index, budget=budget,
                       handle=6, operation=69, resume=guest.reg_read(UC_ARM_REG_PC)))
    return counter


def metadata(rows):
    omit = {"words", "value", "before", "after", "path", "digest", "sha256", "payload_hex", "reply_hex"}
    return [{k: v for k, v in row.items() if k not in omit or (k == "before" and row["event"] == CLOCK)} for row in rows]


def done(rows):
    last = rows[-1]
    if MODE == "frozen":
        return last["event"] == "initial task supervisor reply" and last["operation"] == 69
    task, handle = (POLL, 55) if MODE == "tick" else (FAN, 407)
    return last["event"] == "native peer timer wait" and (last["task"], last["handle"]) == (task, handle)
