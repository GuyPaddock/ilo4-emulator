"""Observe the paired DVI service transfer and the separate, volatile region fill."""

from dataclasses import dataclass
import struct

from unicorn import UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import (
    UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10,
)

from retry_lookup import word
from single_page_service import backing

SIZE = 2112
MASK = (1 << 25) - 1
BASE = 0x609BC000
LENGTH = 0x600000


def span(address, length):
    while length:
        page = address & ~4095
        offset = address - page
        count = min(length, 4096 - offset)
        yield page, offset, count
        address += count
        length -= count


@dataclass
class BufferCopy:
    tx: int
    rx: int
    sender: int
    receiver: int
    source: int
    destination: int
    reply: bool
    expected: dict
    mappings: dict
    faults: list
    split: int

    @classmethod
    def capture(cls, cpu, task, tasks, reply, low, high):
        tx, rx, src, dst = (cpu.reg_read(reg) for reg in
                            (UC_ARM_REG_R7, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_R10))
        sender, receiver = ((word(cpu, rec + 32) << 9) & 0xffffffff for rec in (tx, rx))
        assert sender == task and word(cpu, 0x203b5b4c) == sender
        assert (tasks[sender], tasks[receiver]) == ((23, 1) if reply else (1, 23))
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        assert src & MASK == word(cpu, tx + 36) and dst & MASK == word(cpu, rx + 36)
        assert src & ~MASK != dst & ~MASK
        if not reply:
            assert word(cpu, receiver + 0x118) == rx and word(cpu, receiver + 0x158) == 0

        mappings = {}
        expected = {}

        def pages(address, length):
            for page, offset, count in span(address, length):
                physical = backing(cpu, page, 4096, low, high)
                if page not in mappings:
                    assert physical not in expected
                    mappings[page] = physical
                    expected[physical] = bytearray(cpu.mem_read(physical, 4096))
                assert mappings[page] == physical
                yield expected[physical], offset, count

        width = 16 if reply else 48
        (source, start, _), = pages(src, width)
        (target, end, _), = pages(dst, width)
        if reply:
            kind, pointer, length, used = struct.unpack_from("<4I", source, start)
            assert (kind, length, used) == (145, SIZE, 0)
            kind, output, capacity, done = struct.unpack_from("<4I", target, end)
            assert (kind, capacity, done) == (145, SIZE, 0)
            struct.pack_into("<I", target, end + 12, length)
        else:
            fields = struct.unpack_from("<12I", source, start)
            pointer = fields[5]
            assert fields[:5] == (0, 256, 0, 0, 65) and fields[6:9] == (SIZE, 0, 145)
            assert fields[10:] == (SIZE, 0) and fields[9] + SIZE == pointer
            fields = struct.unpack_from("<12I", target, end)
            output = fields[1]
            assert fields == (4, output, SIZE, 0, 20, 0, 0, 0, 148, 0, 0, 0)
            struct.pack_into("<12I", target, end, 0, 256, 0, 1, 17, output, SIZE, SIZE,
                             148, output + SIZE, 0, 0)
        assert 0 < pointer <= MASK + 1 - SIZE and 0 < output <= MASK + 1 - SIZE
        origin = (src & ~MASK) + pointer
        result = (dst & ~MASK) + output
        (page, offset, length), = pages(origin, SIZE)
        assert page is not source and page is not target and origin > src + width
        data = page[offset:offset + length]
        first, second = pages(result, SIZE)
        assert first[0] is target and first[1] >= end + width and second[1] == 0
        split = first[2]
        first[0][first[1]:] = data[:split]
        second[0][:second[2]] = data[split:]
        faults = [(0x200A38A8, dst, UC_MEM_READ_UNMAPPED)]
        if reply:
            faults.insert(0, (0x200A38A0, src, UC_MEM_READ_UNMAPPED))
        faults.append((0x200B2FE8, origin, UC_MEM_READ_UNMAPPED))
        faults.append((0x200B2FEC, result + split, UC_MEM_WRITE_UNMAPPED))
        return cls(tx, rx, sender, receiver, src & MASK, dst & MASK, reply, expected, mappings, faults, split)

    def map_fault(self, cpu, address, access, size):
        assert size == 4 and self.faults
        assert self.faults.pop(0) == (cpu.reg_read(UC_ARM_REG_PC), address, access)
        return self.mappings[address & ~4095]

    def complete(self, cpu):
        assert not self.faults
        advance = 16 if self.reply else 32
        assert word(cpu, self.tx + 36) == self.source + advance
        assert word(cpu, self.rx + 36) == self.destination + advance
        assert word(cpu, self.tx + 40) == (0 if self.reply else self.rx)
        assert word(cpu, self.rx + 40) == (0 if self.reply else self.tx)
        for physical, data in self.expected.items():
            assert cpu.mem_read(physical, 4096) == data
        return dict(event="dlbuf transfer", sender=self.sender, receiver=self.receiver, tx=self.tx, rx=self.rx,
                    source=self.source, destination=self.destination, length=SIZE, first=self.split,
                    reply=self.reply, pages=len(self.expected))


def begin_clear(cpu, guest, prefix, task, slot):
    assert word(cpu, slot) == 88 << 6 | 1 and word(cpu, slot + 16) == word(cpu, task + 0x78)
    record = word(cpu, slot + 32)
    assert word(cpu, record) & 63 == 4
    bounds = struct.unpack("<2I", cpu.mem_read(record + 24, 8))
    assert bounds == (0x607BC000, 0x621BC000)
    packet = guest.reg_read(UC_ARM_REG_R3)
    assert word(cpu, task + 0x1EC) <= packet <= word(cpu, task + 0x1F0) - 12
    assert struct.unpack("<3I", guest.mem_read(prefix + packet, 12)) == (BASE, LENGTH, 0)
    assert bounds[0] <= BASE and BASE + LENGTH - 1 <= bounds[1]
    # Only the requested simulated memory is present. Keep it for later dispatches.
    assert all(end < BASE or start >= BASE + LENGTH for start, end, _ in cpu.mem_regions())
    cpu.mem_map(BASE, LENGTH, 3)
    cpu.mem_write(BASE, b"\xa5" * LENGTH)
    return record


def check_clear(cpu, task, record, target):
    assert cpu.reg_read(UC_ARM_REG_PC) == target and cpu.reg_read(UC_ARM_REG_R0) == 0
    assert word(cpu, 0x203b5b4c) == task and cpu.mem_read(BASE, LENGTH) == bytes(LENGTH)
    return dict(event="native volatile buffer clear", task=task, record=record, base=BASE,
                length=LENGTH, handle=88, operation=12, status=0)
