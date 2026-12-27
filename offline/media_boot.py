"""Observe the scheduled embedded-media startup and model its boot-status read."""

import os

from unicorn import Uc, UC_HOOK_CODE, UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP

from initial_task_services import page_descriptor
from retry_lookup import word
from smif_transfer import Events

MEDIA = 0x227D6000
STATUS = 0x1F00074
SAMPLES = {"clear": 0, "set": 0x100}


def map_status(cpu: Uc, guest: Uc, page: int, prefix: int, address: int, access: int,
               width: int, events: Events) -> None:
    """Require the native MR80000 translation and reject unrelated device accesses."""
    def reject(machine: Uc, offset: int, size: int, value: int, data: object) -> None:
        raise AssertionError((machine.reg_read(UC_ARM_REG_PC), offset, size, value))

    if page == prefix + 0x1F14000:
        assert (access, width, address - prefix) == (UC_MEM_READ_UNMAPPED, 1, 0x1F14035)
        assert page_descriptor(cpu, page) == 0xD1000FF2
        assert os.environ["REPLAY_MEDIA"] == "clear"

        def board(machine: Uc, offset: int, size: int, data: object) -> int:
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert word(cpu, 0x203B5B4C) == MEDIA and (pc, offset, size) == (0x2EEB0, 0x35, 1)
            events.append(dict(event="modeled media board byte", task=MEDIA, pc=pc,
                               physical=0xD1000035, width=size, value=0))
            return 0

        guest.mmio_map(page, 4096, board, None, reject, None)
        return
    assert (access, width, address - prefix) == (UC_MEM_READ_UNMAPPED, 2, STATUS)
    assert page_descriptor(cpu, page) == 0x80000FF2
    sample = SAMPLES[os.environ["REPLAY_MEDIA"]]

    def read(machine: Uc, offset: int, size: int, data: object) -> int:
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert word(cpu, 0x203B5B4C) == MEDIA
        assert (offset, size) == (0x74, 2) and pc in (0x14E20, 0x23524)
        events.append(dict(event="modeled media boot status", task=MEDIA, pc=pc, local=STATUS,
                           physical=0x80000074, width=size, value=sample))
        return sample

    guest.mmio_map(page, 4096, read, None, reject, None)


def observe(cpu: Uc, guest: Uc, prefix: int, events: Events) -> None:
    """Record instruction entry separately from completion of each branch's calls."""
    def visit(machine: Uc, pc: int, size: int, data: object) -> None:
        assert word(cpu, 0x203B5B4C) == MEDIA and size == 4
        sp = machine.reg_read(UC_ARM_REG_SP)
        args = [machine.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)]
        if pc == 0x1BE30:
            assert args[1] + 4 == 0x1F10304 and page_descriptor(cpu, prefix + 0x1F10000) == 0xC0000FF2
            events.append(dict(event="media device read pending", task=MEDIA, pc=pc,
                               local=args[1] + 4, physical=0xC0000304, width=1))
            machine.emu_stop()
            return
        if pc == 0x14E24:
            assert args[:2] == [SAMPLES[os.environ["REPLAY_MEDIA"]], STATUS]
        if pc == 0x14E54:
            assert word(machine, prefix + sp) == 0x14FDC
            assert machine.mem_read(prefix + 0x78D48, 1) == b"\x01"
        if pc == 0x14E98:
            assert word(machine, prefix + sp + 4) == 0x15028
        events.append(dict(event="media boot instruction", task=MEDIA, pc=pc, sp=sp,
                           r0=args[0], r1=args[1], r2=args[2]))

    for pc in (0x14E08, 0x14E24, 0x14E2C, 0x14E54, 0x14E58, 0x14E5C, 0x14E64, 0x14E68,
               0x14E6C, 0x14E70, 0x14E74, 0x14E98, 0x14E9C, 0x2EE78, 0x2EE7C,
               0x2DC74, 0x2DCA8, 0x1BE30):
        guest.hook_add(UC_HOOK_CODE, visit, begin=pc, end=pc)
