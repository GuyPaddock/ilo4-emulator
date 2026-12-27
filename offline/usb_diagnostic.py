"""Observe the scheduled svcsILO USB diagnostic using synthetic read-only samples."""

import os

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP

from initial_task_services import page_descriptor
from retry_lookup import word

TASK = 0x240A9000
USB = 0x1F13000
SELECTOR = 0x1F02000
PHYSICAL = {USB: 0xC0010000, SELECTOR: 0x80200000}


class Diagnostic:
    def __init__(self, cpu, guest, prefix, events, selector):
        self.cpu = cpu
        self.prefix = prefix
        self.events = events
        samples = {"zero": (0, 0), "alt": (1, 1 << 31)}[os.environ["REPLAY_USB_DIAGNOSTIC"]]
        self.plan = [(0x19524, USB, samples[0]), (0x1952C, USB + 20, samples[1]),
                     (0x45874, SELECTOR + 0x70, selector)]
        self.stores = []
        self.entered = False
        assert selector == 0
        guest.hook_add(UC_HOOK_CODE, self.enter, begin=0x19510, end=0x19510)
        guest.hook_add(UC_HOOK_CODE, self.leave, begin=0x19578, end=0x19578)
        guest.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=prefix + 0x5C0B8, end=prefix + 0x5C0BF)

    def enter(self, guest, pc, size, data):
        assert not self.entered
        self.entered = True
        self.caller = guest.reg_read(UC_ARM_REG_LR)
        assert self.caller == 0x195F8
        self.sp = guest.reg_read(UC_ARM_REG_SP)
        self.saved = [guest.reg_read(r) for r in (UC_ARM_REG_R5, UC_ARM_REG_R6)]
        self.before = self.flags()
        guest.hook_add(UC_HOOK_CODE, self.returned, begin=self.caller, end=self.caller)

    def flags(self):
        descriptor = page_descriptor(self.cpu, self.prefix + 0x5C000)
        assert descriptor & 4095 == 0xFFE, hex(descriptor)
        return [word(self.cpu, (descriptor & ~4095) + offset) for offset in (0xB8, 0xBC)]

    def bind(self, guest, access, address, size):
        assert self.entered and access == UC_MEM_READ_UNMAPPED and size == 4
        assert (guest.reg_read(UC_ARM_REG_PC), address - self.prefix) == self.plan[0][:2]
        local = (address - self.prefix) & ~4095
        page = self.prefix + local
        assert page_descriptor(self.cpu, page) == PHYSICAL[local] | 0xFF2
        guest.mmio_map(page, 4096, self.read, local, self.reject, local)

    def read(self, guest, offset, size, local):
        assert word(self.cpu, 0x203B5B4C) == TASK
        pc = guest.reg_read(UC_ARM_REG_PC)
        expected, address, value = self.plan.pop(0)
        descriptor = page_descriptor(self.cpu, self.prefix + local)
        assert descriptor == PHYSICAL[local] | 0xFF2
        assert (pc, local + offset, size) == (expected, address, 4)
        self.events.append(dict(event="modeled svcsILO diagnostic read", task=TASK, pc=pc,
                                local=address, descriptor=descriptor, physical=PHYSICAL[local] + offset,
                                size=size, value=value))
        return value

    def reject(self, guest, offset, size, value, local):
        raise AssertionError(("unexpected diagnostic write", local, offset, size))

    def store(self, guest, access, address, size, value, data):
        if self.entered:
            self.stores.append((guest.reg_read(UC_ARM_REG_PC), address - self.prefix, size, value))

    def leave(self, guest, pc, size, data):
        assert self.entered and not self.plan
        self.after = self.flags()
        assert self.after == [self.before[0] & ~64, self.before[1] | 64]
        assert self.stores == [(0x19944, 0x5C0B8 + 4 * i, 4, v) for i, v in enumerate(self.after)]

    def returned(self, guest, pc, size, data):
        assert self.entered and self.sp == guest.reg_read(UC_ARM_REG_SP)
        assert self.saved == [guest.reg_read(r) for r in (UC_ARM_REG_R5, UC_ARM_REG_R6)]
        self.events.append(dict(event="svcsILO USB diagnostic returned", task=TASK, caller=pc,
                                before=self.before, after=self.after, stores=self.stores))
        self.entered = False
