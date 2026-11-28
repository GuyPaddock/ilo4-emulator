"""Replay HEALTH's four timeout messages on private copies of their stock kernel pages."""

import struct

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_MODE_ARM, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_SP, UC_ARM_REG_SPSR, UC_CPU_ARM_926)

from initial_task_services import page_descriptor
from retry_lookup import word


class HealthDiagnostic:
    """Retain supervisor state across only the four message packets in the private HEALTH run."""

    def __init__(self, source: Uc, prefix: int) -> None:
        self.source = source
        self.prefix = prefix
        self.task = word(source, 0x203b5b4c)
        self.counts: list[int] = []
        self.entries = 0
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.ctl_set_cpu_model(UC_CPU_ARM_926)
        # Pages reached by the vector, task dispatch, diagnostic handler and user return
        # in the pinned 128 MiB boot fixture. Additional accesses stop the replay.
        pages = (0x20001000, 0x2001e000, 0x2009b000, 0x200a6000, 0x200a7000, 0x200ac000,
                 0x200ad000, 0x200b0000, 0x200b2000, 0x200b5000, 0x200bd000, 0x200be000,
                 0x200c2000, 0x200d4000, 0x203b5000, 0x203b6000, 0x227d4000, 0x227d6000,
                 0x22989000, self.task, 0x26349000, 0xa0003000)
        regions = list(source.mem_regions())
        for page in pages:
            permissions, = [perm for start, end, perm in regions if start <= page <= end - 4095]
            self.cpu.mem_map(page, 4096, permissions)
            self.cpu.mem_write(page, bytes(source.mem_read(page, 4096)))
        self.cpu.hook_add(UC_HOOK_CODE, self._enter_handler, begin=0x200ad398, end=0x200ad398)

    def _enter_handler(self, machine: Uc, pc: int, size: int, data: object) -> None:
        """Require an actual handler entry under the original HEALTH task binding."""
        assert word(machine, 0x203b5b4c) == self.task
        self.entries += 1

    def dispatch(self, guest: Uc) -> None:
        """Run the vector to user return and compare the complete private packet page."""
        cpu = self.cpu
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (4, 162)
        pointer = guest.reg_read(UC_ARM_REG_R3)
        page = self.prefix + (pointer & ~4095)
        offset = pointer % 4096
        before = bytes(guest.mem_read(page, 4096))
        kind, stream, message, length = struct.unpack_from("<4I", before, offset)
        assert (kind, stream) == (0x40001, 0xffffdffd)
        assert length == (71, 34, 24, 1)[len(self.counts)]
        message_page = self.prefix + (message & ~4095)
        assert page != message_page and message % 4096 + length <= 4096 and offset + 160 <= 4096
        assert page_descriptor(self.source, page) & 4095 == 0xffe
        assert page_descriptor(self.source, message_page) & 4095 in (0xffe, 0xaae)
        cpu.mem_map(page, 4096, 3)
        cpu.mem_write(page, before)
        cpu.mem_map(message_page, 4096, 1)
        cpu.mem_write(message_page, bytes(guest.mem_read(message_page, 4096)))
        reads: list[int] = []

        def read_message(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Record the bytes read from the caller's message page."""
            reads.extend(range(address, address + size))

        hook = cpu.hook_add(UC_HOOK_MEM_READ, read_message, begin=message_page, end=message_page + 4095)
        try:
            cpu.context_restore(guest.context_save())
            status = guest.reg_read(UC_ARM_REG_CPSR)
            resume = guest.reg_read(UC_ARM_REG_PC)
            assert status & 31 == 16 and resume == 0x1780a0c
            cpu.reg_write(UC_ARM_REG_CPSR, (status & ~0x3f) | 0x93)
            cpu.reg_write(UC_ARM_REG_SPSR, status)
            cpu.reg_write(UC_ARM_REG_LR, resume)
            cpu.emu_start(0x20001008, resume, count=20000)
            assert self.entries == len(self.counts) + 1 and word(cpu, 0x203b5b4c) == self.task
            assert cpu.reg_read(UC_ARM_REG_PC) == resume and cpu.reg_read(UC_ARM_REG_CPSR) == status
            assert cpu.reg_read(UC_ARM_REG_SP) == guest.reg_read(UC_ARM_REG_SP)
            assert cpu.reg_read(UC_ARM_REG_LR) == guest.reg_read(UC_ARM_REG_LR) and cpu.reg_read(UC_ARM_REG_R0) == 0
            assert reads == list(range(self.prefix + message, self.prefix + message + length))
            after = bytes(cpu.mem_read(page, 4096))
            expected = bytearray(before)
            struct.pack_into("<I", expected, offset + 156, length)
            assert after == expected
            guest.mem_write(page, after)
            guest.context_restore(cpu.context_save())
            self.counts.append(length)
        finally:
            cpu.hook_del(hook)
            cpu.mem_unmap(message_page, 4096)
            cpu.mem_unmap(page, 4096)
