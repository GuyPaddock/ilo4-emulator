"""Observe split stack descriptors during partition 33's local InetServer calls."""

import ctypes
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1

from initial_task_services import page_descriptor
from retry_lookup import word
from single_page_service import backing

LISTENER = 0x249DE000
BASE = 0x19C000
PREFIX = 0x1A000000
REQUESTS = {
    0x19CFEC: (1, 0x19D09C, 7),
    0x19CFE0: (65, 0x19D090, 32),
    0x19CFB8: (1, 0x19D068, 32),
    0x19CFB0: (65, 0x19D060, 32),
}


class ListenerTransfer:
    """Check the initial copy and confine descriptor updates to their observed spans."""

    def __init__(self, cpu: Uc, guest: Uc, dram, base: int, address: int,
                 sender: int, endpoint: int, mapped: dict[int, int]) -> None:
        self.receiver = word(cpu, sender + 40)
        assert (sender, self.receiver) == (0x249F3600, 0x26380440)
        assert word(cpu, self.receiver + 40) == sender and word(cpu, LISTENER + 0x124) == sender
        assert endpoint == 0x249F1B00 and word(cpu, endpoint) == 290 << 6 | 2
        assert word(cpu, word(cpu, endpoint + 16) + 16) == endpoint
        self.cursor = word(cpu, sender + 36)
        kind, source, length = REQUESTS[self.cursor]
        assert word(cpu, LISTENER + 0x1EC) <= self.cursor < source <= word(cpu, LISTENER + 0x1F0) - length
        assert struct.unpack("<4I", guest.mem_read(PREFIX + self.cursor, 16)) == (kind, source, length, 0)
        assert address == PREFIX + source == cpu.reg_read(UC_ARM_REG_R1)
        assert cpu.reg_read(UC_ARM_REG_LR) == 0x200A7558
        assert cpu.reg_read(UC_ARM_REG_PC) == (0x200B3034 if length == 7 else 0x200B2FE8)
        self.target = cpu.reg_read(UC_ARM_REG_R0)
        assert self.target == 0x20599290 and word(cpu, self.receiver + 36) == 0x20598F10
        assert struct.unpack("<4I", cpu.mem_read(0x20598F10, 16)) == (1, self.target, 32, 0)
        self.physical = []
        self.before = bytearray()
        for local in (BASE, BASE + 4096):
            page = PREFIX + local
            physical = backing(cpu, page, 4096, base, base + ctypes.sizeof(dram))
            assert physical == mapped[page] and page_descriptor(cpu, page) == physical | 0xFFE
            assert guest.mem_read(page, 4096) == cpu.mem_read(physical, 4096)
            self.physical.append(physical)
            self.before.extend(cpu.mem_read(physical, 4096))
        assert self.physical[0] != self.physical[1]
        self.original = self.before[source-BASE:source-BASE+length]
        self.copied = False
        self.stores = []
        self.updates = []
        self.writes = cpu.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=self.target, end=self.target + length - 1)
        self.done = cpu.hook_add(UC_HOOK_CODE, self.returned, begin=0x200A7558, end=0x200A7558)
        self.watch = cpu.hook_add(UC_HOOK_MEM_WRITE, self.update, begin=PREFIX + BASE, end=PREFIX + BASE + 8191)
        # The second page holds both a source buffer and writable reply fields.
        cpu.mem_map_ptr(PREFIX + BASE + 4096, 4096, 3, ctypes.addressof(dram) + self.physical[1] - base)

    def store(self, cpu, access, address, size, value, context):
        self.stores.append((cpu.reg_read(UC_ARM_REG_PC), address - self.target, size))

    def returned(self, cpu, pc, size, context):
        assert cpu.mem_read(self.target, len(self.original)) == self.original
        if len(self.original) == 7:
            assert self.stores == [(0x200B3038, 0, 4), (0x200B3058, 4, 1), (0x200B3060, 5, 1), (0x200B3068, 6, 1)]
        else:
            assert self.stores == [(0x200B2FEC if i < 16 else 0x200B2FF4, i, 4) for i in range(0, 32, 4)]
        self.copied = True
        cpu.hook_del(self.writes)
        cpu.hook_del(self.done)

    def update(self, cpu, access, address, size, value, context):
        assert size == 4 and address % 4 == 0
        self.updates.append(address - PREFIX)

    def finish(self, cpu: Uc) -> dict[str, int | str]:
        cpu.hook_del(self.watch)
        assert self.copied
        after = b"".join(cpu.mem_read(page, 4096) for page in self.physical)
        if self.cursor == 0x19CFEC:
            expected = [0x19CFFC, 0x19D000, 0x19D004, 0x19D008, 0x19D050, 0x19D054, 0x19D058]
            assert struct.unpack_from("<4I", after, 0xFFC) == (1, 0x19D11C, 16, 0)
        elif self.cursor == 0x19CFB8:
            expected = [0x19CFDC, 0x19CFE0, 0x19CFE4, 0x19D0E4, 0x19D0E8, 0x19CFF4]
            expected.extend(range(0x19D0EC, 0x19D1D0, 4))
            expected.extend(range(0x19CFF8, 0x19D008, 4))
            assert struct.unpack_from("<4I", after, 0xFF8) == (129, 0x19D0EC, 1024, 228)
        else:
            expected = [self.cursor + i for i in (20, 24, 28)]
        assert self.updates == expected
        for local in expected:
            offset = local - BASE
            self.before[offset:offset+4] = after[offset:offset+4]
        assert self.before == after
        return dict(event="beacon stack transfer", task=LISTENER, receiver=self.receiver, cursor=self.cursor,
                    length=len(self.original), stores=len(self.stores), updates=len(self.updates))
