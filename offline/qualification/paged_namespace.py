"""Construct a paged INTEGRITY namespace from stock kernel routines."""

import struct

from unicorn import Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R8, UC_ARM_REG_SP)


def inline_pjfs_record(slot: int) -> int:
    """Locate a handle in the original contiguous PJFS fixture."""
    return 0x40400 + (slot - 1) * 64


class PagedNamespace:
    """Keep the stock inline records, page directory, and free list on one kernel machine."""

    def __init__(self, cpu: Uc, space: int, owner: int, pages: int, selector: int = 0, page_count: int = 5) -> None:
        """Supply fixture-owned storage and execute the layout calculation for the given selector."""
        self.cpu = cpu
        self.space = space
        self.pages = pages
        self.page_count = page_count
        self.stack = pages + (page_count + 1) * 4096
        cpu.mem_map(space, 4096, 3)
        cpu.mem_map(pages, self.stack - pages, 3)
        saved = cpu.context_save()
        try:
            cpu.reg_write(UC_ARM_REG_SP, self.stack - 256)
            cpu.reg_write(UC_ARM_REG_R6, selector)
            cpu.emu_start(0x2009a428, 0x2009a46c, count=32)
            offset = cpu.reg_read(UC_ARM_REG_R8)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009a46c and offset == {0: 448, 64: 704}[selector]
        finally:
            cpu.context_restore(saved)
        self._call(0x200a9ebc, space, owner, 4096 if selector == 64 else 0, offset)
        self.inline_count = (4096 - offset) // 64
        self.inline_base = space + offset
        assert cpu.mem_read(space + 0x3c, 8) == struct.pack("<II", self.inline_base, self.inline_count)
        # The original creator sets the indexed-space flag immediately after initialization.
        if selector == 64:
            try:
                cpu.reg_write(UC_ARM_REG_SP, self.stack - 256)
                cpu.reg_write(UC_ARM_REG_R6, space)
                cpu.reg_write(UC_ARM_REG_R8, offset)
                cpu.emu_start(0x2009a58c, 0x2009a5ac, count=16)
                assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009a5ac
                entries, base = struct.unpack("<II", cpu.mem_read(space + 0x158, 8))
                assert entries >= selector and base + entries * 4 == self.inline_base
                assert cpu.mem_read(space + 0x170, 4) == struct.pack("<I", 4096)
            finally:
                cpu.context_restore(saved)
        else:
            cpu.mem_write(space + 8, struct.pack("<I", 1))

    def _call(self, entry: int, *arguments: int) -> int:
        """Execute a kernel routine on a private stack and retain its nonstack memory effects."""
        cpu = self.cpu
        saved = cpu.context_save()
        try:
            for register, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), arguments):
                cpu.reg_write(register, value)
            cpu.reg_write(UC_ARM_REG_SP, self.stack - 256)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(entry, 0x11000, count=200000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
            return cpu.reg_read(UC_ARM_REG_R0)
        finally:
            cpu.context_restore(saved)

    def supply(self, index: int) -> None:
        """Link one of the fixture's physical pages into the stock reserve."""
        assert 0 <= index < self.page_count
        self._call(0x200a993c, self.space, self.pages + index * 4096)

    def grow(self, count: int) -> int:
        """Return the native result of growing the table to the requested slot count."""
        return self._call(0x200a9c78, self.space, count)

    def record(self, slot: int) -> int:
        """Resolve a local handle using the original inline-or-paged lookup."""
        return self._call(0x200a9e50, self.space, slot)

    def reserve_boot_slots(self, kernel: bytes, static_count: int, companion_slot: int) -> None:
        """Apply the existing launch fixture's reservation policy to the native free list."""
        free_list_layout = struct.unpack_from("<I", kernel, 0xa91cc)[0]
        for slot in range(1, static_count + 1):
            if slot != companion_slot:
                record = self.record(slot)
                self._call(0x2009f9bc, free_list_layout, self.space + 0x34, record)
                assert self.cpu.mem_read(record + 16, 8) == bytes(8)
        assert self.cpu.mem_read(self.space + 0x34, 4) == struct.pack("<I", self.record(companion_slot))
