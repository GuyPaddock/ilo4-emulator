"""Constrain the two observed board-register paths to the exploratory replay."""

import os

from unicorn import Uc, UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from retry_lookup import word
from smif_transfer import Events

LOGGER = 0x2407F000
PARENT = 0x240BC000
PAGES = {LOGGER: (0x1F02000, 0x80200000), PARENT: (0x1F03000, 0x802F0000)}


def map_registers(cpu: Uc, guest: Uc, task: int, page: int, prefix: int, access: int, events: Events) -> None:
    """Observe native writes without applying any device effects."""
    local, physical = PAGES[task]
    assert access == UC_MEM_WRITE_UNMAPPED and page == prefix + local
    assert page_descriptor(cpu, page) == physical | 0xFF2
    sample = {"zero": 0, "high": 0xFFFFFFFF}[os.environ["REPLAY_PERSTAT"]]

    def read(machine: Uc, offset: int, width: int, data: object) -> int:
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert word(cpu, 0x203B5B4C) == task == LOGGER
        assert (pc, offset, width) == (0x10CA4, 0x78, 4)
        events.append(dict(event="modeled PERSTAT read", task=task, pc=pc,
                           physical=physical + offset, value=sample))
        return sample

    def write(machine: Uc, offset: int, width: int, value: int, data: object) -> None:
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert word(cpu, 0x203B5B4C) == task
        if task == PARENT:
            assert (pc, offset, width) == (0x206CC, 0x2C, 4)
            event = "discarded late board store"
        else:
            assert (pc, offset, width) in ((0x10C9C, 0x7C, 2), (0x10CA8, 0x78, 2))
            event = "discarded PERSTAT store"
        events.append(dict(event=event, task=task, pc=pc, physical=physical + offset, value=value))

    guest.mmio_map(page, 4096, read, None, write, None)
