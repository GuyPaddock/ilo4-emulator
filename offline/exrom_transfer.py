"""Bound the partition 18 memory transfer to a private, volatile emulator buffer."""

import hashlib
import struct

from unicorn import UC_HOOK_MEM_WRITE, UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R3, UC_ARM_REG_R10

from initial_task_services import page_descriptor
from peer_buffer import span
from retry_lookup import word
from single_page_service import backing

TASK = 0x23670000
BASE = 0x67FB0000
SIZE = 0x10000
LENGTH = 0xFE00


def attach(cpu, guest, prefix, page, address, access, size, events):
    assert word(cpu, 0x203B5B4C) == TASK
    assert page == prefix + 0x1F02000 and page_descriptor(cpu, page) == 0x80200FF2
    assert (address - page, access, size) == (0x54, UC_MEM_READ_UNMAPPED, 4)
    reads = []

    def read(machine, offset, width, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert machine.reg_read(UC_ARM_REG_R10) == LENGTH
        assert (pc, offset, width) == ((0x10194, 0x54, 4), (0x11E20, 0x70, 4))[len(reads)]
        reads.append(offset)
        events.append(dict(event="modeled EXROM read", task=TASK, physical=0x80200000 + offset,
                           pc=pc, width=width, value=0))
        return 0

    def write(machine, offset, width, value, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert reads == [0x54, 0x70] and (pc, offset, width, value) == (0x104B0, 0x54, 4, 0x07FB0085)
        reads.append(offset)
        events.append(dict(event="discarded EXROM store", task=TASK, physical=0x80200000 + offset,
                           pc=pc, width=width, value=value))

    guest.mmio_map(page, 4096, read, None, write, None)


class RegionCopy:
    """Capture the live operation 14 arguments and verify every destination word."""

    def __init__(self, cpu, guest, slot, prefix, low, high):
        assert word(cpu, 0x203B5B4C) == TASK
        assert word(cpu, slot) == 52 << 6 | 1 and word(cpu, slot + 16) == word(cpu, TASK + 0x78)
        self.target = word(cpu, slot + 32)
        assert word(cpu, self.target) & 63 == 4
        assert struct.unpack("<2I", cpu.mem_read(self.target + 24, 8)) == (BASE, BASE + SIZE - 1)
        args = backing(cpu, prefix + guest.reg_read(UC_ARM_REG_R3), 16, low, high)
        destination, source, length, flags = struct.unpack("<4I", cpu.mem_read(args, 16))
        assert (destination, source, length, flags) == (BASE, 0x24004, LENGTH, 0xB10)
        self.pages = {}
        chunks = []
        for page, offset, count in span(prefix + source, length):
            physical = backing(cpu, page, 4096, low, high)
            assert physical not in self.pages
            buf = bytes(cpu.mem_read(physical, 4096))
            self.pages[physical] = buf
            chunks.append(buf[offset:offset + count])
        self.payload = b"".join(chunks)
        self.count = 0
        # No alias to the ordinary DRAM model is implied by the runtime bounds.
        cpu.mem_map(BASE, SIZE, 3)
        self.hook = cpu.hook_add(UC_HOOK_MEM_WRITE, self.observe, begin=BASE, end=BASE + SIZE - 1)

    def observe(self, machine, access, address, size, value, data):
        assert (address, size) == (BASE + self.count * 4, 4)
        assert value == struct.unpack_from("<I", self.payload, address - BASE)[0]
        self.count += 1

    def complete(self, cpu):
        cpu.hook_del(self.hook)
        assert self.count * 4 == LENGTH
        assert cpu.mem_read(BASE, SIZE) == self.payload + bytes(SIZE - LENGTH)
        for physical, original in self.pages.items():
            assert cpu.mem_read(physical, 4096) == original
        return dict(event="EXROM volatile copy", task=TASK, target=self.target, source=0x24004,
                    destination=BASE, pages=len(self.pages), stores=self.count, length=LENGTH,
                    digest=hashlib.sha256(self.payload).hexdigest())
