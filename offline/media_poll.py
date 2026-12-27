"""Observe the first media command and supply independent, synthetic byte samples."""

import os

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R2

from initial_task_services import page_descriptor
from retry_lookup import word

MEDIA = 0x227D6000
PAGE = 0x1F10000
PHYSICAL = 0xC0000000


def bind(cpu, guest, prefix, events):
    """Expose two byte reads, one discarded store and, on the clear branch, the clock."""
    poll = {"clear": 0, "wait": 2}[os.environ["REPLAY_MEDIA_POLL"]]
    plan = [(0x1BE30, 0x304, 1), (0x1BE40, 0x304, 1), (0x1B9A4, 0x304, 1)]
    if not poll:
        plan.extend([(0x4EE68, 0x98, 4), (0x4EE6C, 0x9C, 4)])

    def verify(machine, offset, size):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert word(cpu, 0x203B5B4C) == MEDIA
        assert page_descriptor(cpu, prefix + PAGE) == PHYSICAL | 0xFF2
        assert plan and plan.pop(0) == (pc, offset, size)
        return pc

    def read(machine, offset, size, data):
        pc = verify(machine, offset, size)
        if size == 1:
            value = {0x1BE30: 4, 0x1B9A4: poll}[pc]
            label = "synthetic media sample"
        else:
            value = word(cpu, PHYSICAL + offset)
            label = "media board clock word"
        events.append(dict(event=label, task=MEDIA, pc=pc, physical=PHYSICAL + offset,
                           width=size, value=value))
        return value

    def discard(machine, offset, size, value, data):
        pc = verify(machine, offset, size)
        assert pc == 0x1BE40 and value == 0
        events.append(dict(event="discarded media byte store", task=MEDIA, pc=pc,
                           physical=PHYSICAL + offset, width=size, value=value))

    def pending(machine, pc, size, data):
        assert not poll and not plan and size == 4
        assert word(cpu, 0x203B5B4C) == MEDIA
        assert page_descriptor(cpu, prefix + PAGE) == PHYSICAL | 0xFF2
        assert machine.reg_read(UC_ARM_REG_R2) == PAGE + 0x300
        events.append(dict(event="next media byte pending", task=MEDIA, pc=pc, local=PAGE + 0x304,
                           physical=PHYSICAL + 0x304, width=1))
        machine.emu_stop()

    guest.mmio_map(prefix + PAGE, 4096, read, None, discard, None)
    guest.hook_add(UC_HOOK_CODE, pending, begin=0x1B92C, end=0x1B92C)
