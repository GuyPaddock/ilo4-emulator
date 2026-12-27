"""Observe short TASK_MONITOR calls without changing kernel replies or board state."""

import ctypes
import struct

from unicorn import UC_HOOK_CODE, UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R10

from provider_receive import Receive
from retry_lookup import local_slot, word
from single_page_service import backing

MONITOR = 0x240B5000
POSTS = {
    403: (0x240A6000, 68, 295, 268),
    404: (0x23617000, 67, 73, 12),
    405: (0x23614000, 84, 106, 4),
    406: (0x2384A000, 116, 117, 4620),
    407: (0x23844000, 122, 123, 16456),
    408: (0x227C9000, 94, 95, 4116),
    409: (0x23607000, 152, 153, 4360),
}


class MonitorCall:
    def __init__(self, cpu, prefix, handle, local, low, high):
        self.low, self.high = low, high
        self.handle = handle
        self.expected = {}
        self.visits = []
        assert word(cpu, 0x203B5B4C) == MONITOR and local == 0xACDC
        assert cpu.mem_read(word(cpu, MONITOR + 0xC4), word(cpu, MONITOR + 0xC8)) == b"TASK_MONITOR"
        assert word(cpu, MONITOR + 0x1EC) <= local <= word(cpu, MONITOR + 0x1F0) - 53
        self.tx = word(cpu, MONITOR + 0x118)
        assert word(cpu, self.tx + 32) << 9 & 0xFFFFFFFF == MONITOR
        slot = local_slot(cpu, word(cpu, MONITOR + 0x78), handle)
        assert word(cpu, slot) == handle << 6 | 1 and word(cpu, slot + 16) == word(cpu, MONITOR + 0x78)
        self.endpoint = word(cpu, slot + 32)
        worker, request, service, self.capacity = POSTS[handle]
        post = Receive.resolve(cpu, worker, request, service)
        assert word(cpu, self.endpoint) & 63 == 2
        assert word(cpu, self.endpoint + 16) == post.endpoint and word(cpu, post.endpoint + 16) == self.endpoint
        self.rx = post.record
        self.worker = worker
        assert word(cpu, post.endpoint + 12) & ~63 == self.rx and word(cpu, self.rx + 40) == 127
        self.receiver = word(cpu, self.rx + 36)
        self.local = local
        table = self.page(cpu, prefix + local, 32)
        assert struct.unpack("<8I", table) == (0, 1536, 0, 0, 129, local + 40, 13, 0)
        self.payload = bytes(self.page(cpu, prefix + local + 40, 13))
        self.hook = cpu.hook_add(UC_HOOK_CODE, self.observe, begin=0x200A38A8, end=0x200A38A8)

    def page(self, cpu, address, length):
        physical = backing(cpu, address, length, self.low, self.high)
        base = physical & ~4095
        if base not in self.expected:
            self.expected[base] = bytearray(cpu.mem_read(base, 4096))
        offset = physical % 4096
        return memoryview(self.expected[base])[offset:offset + length]

    def observe(self, cpu, pc, size, data):
        assert cpu.reg_read(UC_ARM_REG_R6) == self.rx and cpu.reg_read(UC_ARM_REG_R7) == self.tx
        assert word(cpu, self.tx + 40) == self.rx and word(cpu, self.rx + 40) == self.tx
        address = cpu.reg_read(UC_ARM_REG_R10)
        assert address & 0x1FFFFFF == self.receiver + 16 * len(self.visits)
        self.visits.append(address)
        if len(self.visits) == 1:
            dst = self.page(cpu, address, 48)
            kind, target, capacity, done = struct.unpack_from("<4I", dst)
            assert (kind, capacity, done) == (4, self.capacity, 0)
            assert 0 < target <= (1 << 25) - capacity
            self.target = (address & ~0x1FFFFFF) + target
            self.copied = min(capacity, len(self.payload))
            self.page(cpu, self.target, self.copied)[:] = self.payload[:self.copied]
            struct.pack_into("<12I", dst, 0, 0, 1536, 0, 1, 17, target, self.copied, 13, 148, target + self.copied, capacity - self.copied, 0)
        else:
            assert self.visits == [address - 16, address]

    def map_page(self, cpu, address, access, size, dram, kernel_pages):
        if access == UC_MEM_READ_UNMAPPED:
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x200A38A8 and size == 4
            assert self.visits == [address]
        else:
            assert access == UC_MEM_WRITE_UNMAPPED and self.target <= address <= self.target + self.copied - size
        physical = backing(cpu, address, size, self.low, self.high) & ~4095
        assert physical in self.expected
        page = address & ~4095
        cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + physical - self.low)
        kernel_pages.append(page)

    def finish(self, cpu):
        cpu.hook_del(self.hook)
        assert len(self.visits) == 2
        assert cpu.reg_read(UC_ARM_REG_R0) == 0 and word(cpu, 0x203B5B4C) == MONITOR
        assert word(cpu, self.tx + 36) == self.local + 32 and word(cpu, self.rx + 36) == self.receiver + 32
        assert word(cpu, self.tx + 40) == word(cpu, self.rx + 40) == 0
        assert word(cpu, self.worker + 0x158) == 0 and word(cpu, MONITOR + 0x118) == self.tx
        for page, expected in self.expected.items():
            assert cpu.mem_read(page, 4096) == expected
        return dict(event="monitor call completed", task=MONITOR, handle=self.handle, request=self.tx,
                    endpoint=self.endpoint, receive=self.rx, worker=self.worker, capacity=self.capacity,
                    copied=self.copied, declared=13, pages=len(self.expected))
