"""Check an 860-byte NetworkService call including the split receive buffer."""

from dataclasses import dataclass
import hashlib
import struct

from unicorn import UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from peer_buffer import MASK, span
from retry_lookup import word
from single_page_service import backing

SIZE = 860


@dataclass
class NetworkMessage:
    tx: int
    rx: int
    sender: int
    receiver: int
    source: int
    destination: int
    expected: dict
    mappings: dict
    faults: list
    payload: bytes
    split: int
    reply: bool = False

    @classmethod
    def capture(cls, cpu, task, tasks, low, high, operation, references):
        tx, rx, src, dst = (cpu.reg_read(reg) for reg in
                            (UC_ARM_REG_R7, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_R10))
        sender, receiver = ((word(cpu, rec + 32) << 9) & 0xFFFFFFFF for rec in (tx, rx))
        reply = operation == 66
        queued = operation == 59
        assert operation in (152, 59, 66)
        assert task == word(cpu, 0x203B5B4C)
        assert task == (receiver if queued else sender)
        assert tasks[sender if reply else receiver] == 2
        assert (receiver if reply else sender) in {client for client, _ in references}
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        assert src & MASK == word(cpu, tx + 36) and dst & MASK == word(cpu, rx + 36)
        assert src & ~MASK != dst & ~MASK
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

        if reply:
            (source, start, _), = pages(src, 16)
            (target, end, _), = pages(dst, 16)
            kind, pointer, length, used = struct.unpack_from("<4I", source, start)
            assert (kind, length, used) == (145, SIZE, 0)
            kind, output, length, used = struct.unpack_from("<4I", target, end)
            assert (kind, length, used) == (145, SIZE, 0)
            assert 0 < pointer <= MASK + 1 - SIZE and 0 < output <= MASK + 1 - SIZE
            origin = (src & ~MASK) + pointer
            result = (dst & ~MASK) + output
            (page, offset, _), = pages(origin, SIZE)
            assert page is not source and page is not target and origin > src + 16
            payload = bytes(page[offset:offset + SIZE])
            assert result >= dst + 16
            chunks = list(pages(result, SIZE))
            struct.pack_into("<I", target, end + 12, SIZE)
            pos = 0
            for buffer, at, n in chunks:
                buffer[at:at + n] = payload[pos:pos + n]
                pos += n
            faults = [(0x200A38A8, dst, UC_MEM_READ_UNMAPPED),
                      (0x200B2FE8, origin, UC_MEM_READ_UNMAPPED)]
            for _, offset, n in span(result, SIZE):
                if result // 4096 != dst // 4096:
                    faults.append((0x200B2FEC, result, UC_MEM_WRITE_UNMAPPED))
                result += n
            return cls(tx, rx, sender, receiver, src & MASK, dst & MASK, expected, mappings, faults,
                       payload, SIZE, True)
        (source, start, _), = pages(src, 48)
        (target, end, _), = pages(dst, 48)
        fields = struct.unpack_from("<12I", source, start)
        pointer = fields[5]
        assert fields == (0, 256, 0, 0, 65, pointer, SIZE, 0, 145, pointer - SIZE, SIZE, 0)
        fields = struct.unpack_from("<12I", target, end)
        output = fields[1]
        assert fields == (4, output, SIZE, 0, 20, 0, 0, 0, 148, 0, 0, 0)
        assert SIZE <= pointer <= MASK + 1 - SIZE and 0 < output <= MASK + 1 - SIZE
        origin = (src & ~MASK) + pointer
        result = (dst & ~MASK) + output
        chunks = list(pages(origin, SIZE))
        assert origin >= src + 48 + SIZE
        payload = b"".join(bytes(pg[pos:pos + n]) for pg, pos, n in chunks)
        first, second = pages(result, SIZE)
        assert first[0] is target and first[1] >= end + 48 and second[1] == 0
        split = first[2]
        struct.pack_into("<12I", target, end, 0, 256, 0, 1, 17, output, SIZE, SIZE, 148, output + SIZE, 0, 0)
        first[0][first[1]:] = payload[:split]
        second[0][:second[2]] = payload[split:]
        faults = [(0x200A38A8, dst, UC_MEM_READ_UNMAPPED),
                  (0x200B2FEC, result + split, UC_MEM_WRITE_UNMAPPED)]
        if origin // 4096 != src // 4096:
            faults.insert(1, (0x200B2FE8, origin, UC_MEM_READ_UNMAPPED))
        elif len(chunks) > 1:
            faults.insert(1, (0x200B2FE8, origin + chunks[0][2], UC_MEM_READ_UNMAPPED))
        if queued:
            faults.insert(0, (0x200A38A0, src, UC_MEM_READ_UNMAPPED))
        return cls(tx, rx, sender, receiver, src & MASK, dst & MASK, expected, mappings, faults, payload, split)

    def map_fault(self, cpu, address, access, size):
        assert size == 4 and self.faults
        assert self.faults.pop(0) == (cpu.reg_read(UC_ARM_REG_PC), address, access)
        return self.mappings[address & ~4095]

    def complete(self, cpu):
        assert not self.faults
        advance = 16 if self.reply else 32
        assert word(cpu, self.tx + 36) == self.source + advance
        assert word(cpu, self.rx + 36) == self.destination + advance
        if self.reply:
            assert word(cpu, self.tx + 40) == word(cpu, self.rx + 40) == 0
            assert word(cpu, self.receiver + 0x118) == self.rx and word(cpu, self.receiver + 0x158) == 0
        else:
            assert word(cpu, self.tx + 40) == self.rx and word(cpu, self.rx + 40) == self.tx
            assert word(cpu, self.sender + 0x124) == self.tx and word(cpu, self.sender + 0x158) == 21
        for physical, data in self.expected.items():
            assert cpu.mem_read(physical, 4096) == data
        return dict(event="NetworkService reply delivered" if self.reply else "NetworkService request delivered",
                    sender=self.sender, receiver=self.receiver,
                    tx=self.tx, rx=self.rx, source=self.source, destination=self.destination,
                    length=len(self.payload), first=self.split, pages=len(self.expected),
                    sha256=hashlib.sha256(self.payload).hexdigest())
