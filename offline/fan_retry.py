"""Witness the fan's first power-manager retry across native peer dispatches."""

import ctypes

from unicorn import UC_HOOK_CODE, UC_MEM_READ_UNMAPPED, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R11

from health_route import stack_words
from initial_task_services import page_descriptor
from retry_lookup import local_slot, word
from root_timer import q32
from smif_transfer import Events


def begin(cpu: Uc, interface, task: int, wait: dict, index: int) -> None:
    """Use the timer armed by the guest to bound the existing busy-clock model."""
    assert wait["handle"] == 407 and wait["remaining_q32"] == 1 << 29
    timer = local_slot(cpu, word(cpu, task + 0x78), wait["handle"])
    assert word(cpu, timer) == 407 << 6 | 7
    deadline = q32(cpu, timer + 32)
    assert deadline == q32(cpu, 0x200EF3DC) + wait["remaining_q32"]
    assert not interface.device_limit
    interface.device_limit = deadline
    interface.retry_start = index
    interface.retry_fan = task
    interface.retry_deadline = deadline
    interface.retry_timer = timer


def after_turn(cpu: Uc, interface, task: int, turn: Events, events: Events) -> bool:
    """Check ownership on each turn, including the wake and the second wait."""
    fan = interface.retry_fan
    slot = local_slot(cpu, word(cpu, fan + 0x78), 87)
    assert word(cpu, slot) == 87 << 6 | 9
    assert (word(cpu, slot + 28), word(cpu, slot + 32)) == (1, fan)
    now = q32(cpu, 0x200EF3DC)
    assert now <= interface.retry_deadline
    if now < interface.retry_deadline:
        assert task != fan and word(cpu, fan + 0x158) == 21
        assert q32(cpu, interface.retry_timer + 32) == interface.retry_deadline
        return False
    interface.device_limit = 0
    if task != fan:
        return False
    done = turn[-1]["event"] == "native peer timer wait"
    events.append(dict(event="fan retry ownership", task=fan, slot=slot, depth=word(cpu, slot + 28),
                       owner=word(cpu, slot + 32), now=now, deadline=interface.retry_deadline,
                       timer=interface.retry_timer, blocked=done))
    if done:
        assert turn[-1]["handle"] == 407 and turn[-1]["remaining_q32"] == 1 << 29
        assert q32(cpu, interface.retry_timer + 32) == now + (1 << 29)
    return done


def observe(cpu: Uc, guest: Uc, task: int, partition: int, prefix: int, events: Events) -> None:
    """Capture live caller frames at the retry and lookup returns."""
    def capture(machine: Uc, pc: int, size: int, data: object) -> None:
        assert size == 4 and word(cpu, 0x203B5B4C) == task
        frames = stack_words(cpu, task, prefix, machine.reg_read(UC_ARM_REG_R11))
        events.append(dict(event="fan retry caller stack", task=task, partition=partition, pc=pc,
                           returns=[row[2] for row in frames], result=machine.reg_read(UC_ARM_REG_R0)))

    for site in (0x1881864, 0x18818BC):
        guest.hook_add(UC_HOOK_CODE, capture, begin=site, end=site)


def map_tsod(cpu: Uc, dram, base: int, pages: list, task: int, current: int, prefix: int,
             address: int, access: int, size: int) -> None:
    """Expose only the observed TSOD descriptor and source pages to the kernel copy."""
    assert task == 0x22A07000 and current == 0x24C05000 and prefix == 0xC000000
    pc = cpu.reg_read(UC_ARM_REG_PC)
    assert access == UC_MEM_READ_UNMAPPED
    if pc == 0x200A38A0:
        assert size == 4 and address - prefix in (0x1C8D60, 0x1C8D74, 0x1C8D80)
        assert word(cpu, task + 0x1EC) <= address - prefix <= word(cpu, task + 0x1F0) - 32
        expected = 0x22A08000
    else:
        expected = {(0x200B3074, 0x10F490, 4): 0x228E0000,
                    (0x200B2FAC, 0x110000, 1): 0x228E1000}[pc, address - prefix, size]
    page = address & ~4095
    assert page_descriptor(cpu, page) == expected | 0xFFE
    assert base <= expected <= base + ctypes.sizeof(dram) - 4096
    cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + expected - base)
    pages.append(page)
