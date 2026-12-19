"""Exploratory RTC worker input. No wall clock or RTC interrupt source."""

import os

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC

RTC_SAMPLE = {"0": 0, "1": 1 << 24}[os.environ.get("REPLAY_RTC_BIT24", "0")]


def bind_selector(guest, page, prefix, task, events, sample, partition=4):
    assert sample in (0, 1 << 24) and page == prefix + 0x1f02000
    consumed = False

    def read(machine, offset, size, data):
        nonlocal consumed
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert (pc, offset, size) == ({4: 0x11704, 20: 0x21230}[partition], 0x70, 4) and not consumed, (pc, offset, size)
        consumed = True
        events.append(dict(event="modeled RTC selector" if partition == 4 else "shared selector read", task=task, pc=pc,
                           physical=0x80200070, value=sample))
        return sample

    def write(machine, offset, size, value, data):
        raise AssertionError(("unexpected RTC store", offset, size, value))

    def flags(machine, access, where, size, value, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert size == 4 and where == prefix + 0x20a08
        old = int.from_bytes(machine.mem_read(where, 4), "little")
        events.append(dict(event="RTC worker flags", task=task, pc=pc, before=old, after=value))

    guest.mmio_map(page, 4096, read, None, write, None)
    if partition == 4:
        guest.hook_add(UC_HOOK_MEM_WRITE, flags, begin=prefix + 0x20a08, end=prefix + 0x20a0b)
