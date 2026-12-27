"""Observe native multi-page hostService messages and validate the kernel stores."""

import hashlib
import struct

from unicorn import Uc, UC_HOOK_MEM_WRITE, UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from peer_buffer import MASK, span
from provider_clients import owner
from retry_lookup import word, local_slot
from single_page_service import backing

POWER = 0x23990000
HOST = 0x23607000
SEND = 4360
RETURN = 4364
CLIENTS = {0x2260B000: 143, POWER: 93, 0x22610000: 141, 0x247D3000: 64, 0x23568000: 89, 0x2471A000: 78, 0x23B43000: 114}


class HostMessage:
    """Derive expected pages from the live descriptor pair before the first copy."""

    def __init__(self, cpu: Uc, task: int, operation: int, low: int, high: int):
        self.reply = operation == 66
        self.tx, self.rx, src, dst = (cpu.reg_read(reg) for reg in (
            UC_ARM_REG_R7, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_R10))
        self.sender, self.receiver = owner(cpu, self.tx), owner(cpu, self.rx)
        assert operation in (152, 59, 66)
        assert cpu.reg_read(UC_ARM_REG_PC) == (0x200A38A0 if operation == 59 else 0x200A38A8)
        assert (self.sender if self.reply else self.receiver) == HOST
        client = self.receiver if self.reply else self.sender
        handle = CLIENTS[client]
        assert task == (self.receiver if operation == 59 else self.sender) == word(cpu, 0x203B5B4C)
        namespace = word(cpu, client + 0x78)
        self.reference = local_slot(cpu, namespace, handle)
        assert word(cpu, self.reference) == handle << 6 | 1 and word(cpu, self.reference + 16) == namespace
        self.endpoint = word(cpu, self.reference + 32)
        self.peer = word(cpu, self.endpoint + 16)
        assert word(cpu, self.endpoint) & 63 == word(cpu, self.peer) & 63 == 2
        assert word(cpu, self.peer + 16) == self.endpoint
        assert local_slot(cpu, word(cpu, HOST + 0x78), 153) == self.peer
        assert word(cpu, self.tx + 40) == self.rx and word(cpu, self.rx + 40) == self.tx
        self.source, self.destination = src & MASK, dst & MASK
        assert word(cpu, self.tx + 36) == self.source and word(cpu, self.rx + 36) == self.destination
        assert src & ~MASK != dst & ~MASK
        self.expected = {}
        self.pages = {}

        def chunks(address, length):
            assert 0 < (address & MASK) <= MASK + 1 - length
            for page, offset, count in span(address, length):
                if page not in self.pages:
                    physical = backing(cpu, page, 4096, low, high)
                    assert physical not in self.pages.values()
                    self.pages[page] = physical
                    self.expected[page] = bytearray(cpu.mem_read(physical, 4096))
                yield self.expected[page], offset, count

        length = RETURN if self.reply else SEND
        width = 16 if self.reply else 48
        (source, start, _), = chunks(src, width)
        (target, end, _), = chunks(dst, width)
        if self.reply:
            pointer, output = (struct.unpack_from("<I", buf, offset + 4)[0]
                               for buf, offset in ((source, start), (target, end)))
            for buf, offset, local in ((source, start, pointer), (target, end, output)):
                assert struct.unpack_from("<4I", buf, offset) == (145, local, length, 0)
        else:
            fields = struct.unpack_from("<12I", source, start)
            pointer = fields[5]
            assert fields == (0, 256, 0, 0, 65, pointer, SEND, 0, 145, pointer + SEND, RETURN, 0)
            assert pointer + SEND + RETURN <= MASK + 1
            fields = struct.unpack_from("<12I", target, end)
            output = fields[1]
            assert fields == (4, output, SEND, 0, 20, 0, 0, 0, 148, 0, 0, 0)
        assert 0 < pointer <= MASK + 1 - length and 0 < output <= MASK + 1 - length
        origin = (src & ~MASK) + pointer
        result = (dst & ~MASK) + output
        self.payload = b"".join(bytes(buf[pos:pos + n]) for buf, pos, n in chunks(origin, length))
        assert result + length <= dst or result >= dst + width
        self.split = []
        at = 0
        for buf, offset, count in chunks(result, length):
            self.split.append(count)
            buf[offset:offset + count] = self.payload[at:at + count]
            at += count
        if self.reply:
            struct.pack_into("<I", target, end + 12, length)
        else:
            struct.pack_into("<12I", target, end, 0, 256, 0, 1, 17, output, length, length, 148, output + length, 0, 0)
        self.origin, self.result, self.table = origin, result, dst
        self.stores = []
        self.hook = cpu.hook_add(UC_HOOK_MEM_WRITE, self.observe, begin=result, end=result + length - 1)

    def observe(self, cpu, access, address, size, value, data):
        self.stores.append((address - self.result, size, value))

    def map_fault(self, cpu, address, access, size):
        assert size == 4 and address % 4 == 0
        if access == UC_MEM_READ_UNMAPPED:
            assert address in (self.table, self.source + (self.origin & ~MASK)) or self.origin <= address < self.origin + len(self.payload)
        else:
            assert access == UC_MEM_WRITE_UNMAPPED and self.result <= address < self.result + len(self.payload)
        return self.pages[address & ~4095]

    def complete(self, cpu: Uc):
        cpu.hook_del(self.hook)
        for page, physical in self.pages.items():
            assert cpu.mem_read(physical, 4096) == self.expected[page], hex(page)
        assert self.stores == [(i, 4, struct.unpack_from("<I", self.payload, i)[0])
                               for i in range(0, len(self.payload), 4)]
        advance = 16 if self.reply else 32
        assert word(cpu, self.tx + 36) == self.source + advance
        assert word(cpu, self.rx + 36) == self.destination + advance
        if self.reply:
            assert word(cpu, self.tx + 40) == word(cpu, self.rx + 40) == 0
            assert word(cpu, self.receiver + 0x118) == self.rx and word(cpu, self.receiver + 0x158) == 0
        else:
            assert word(cpu, self.tx + 40) == self.rx and word(cpu, self.rx + 40) == self.tx
            assert word(cpu, self.sender + 0x124) == self.tx and word(cpu, self.sender + 0x158) == 21
        fields = dict(reference=self.reference, endpoint=self.endpoint, peer=self.peer,
                      command=struct.unpack_from("<I", self.payload)[0], capacity=RETURN)
        if self.reply:
            fields["status_words"] = list(struct.unpack_from("<2I", self.payload))
            del fields["command"]
        return dict(event="hostService payload copied", sender=self.sender, receiver=self.receiver,
                    tx=self.tx, rx=self.rx, source=self.source, destination=self.destination,
                    length=len(self.payload), stores=len(self.stores), split=self.split, pages=len(self.pages),
                    digest=hashlib.sha256(self.payload).hexdigest(), **fields)
