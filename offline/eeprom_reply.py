"""Observe the delayed, two-page I²C service reply and its client's return."""

from dataclasses import dataclass
import struct

from unicorn import UC_HOOK_CODE, UC_MEM_READ_UNMAPPED
from unicorn.arm_const import (
    UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_SP,
)

from check_provider_i2c import check_payload
from retry_lookup import word
from single_page_service import backing, ServiceCopy


@dataclass(frozen=True)
class EepromReply:
    server: int
    client: int
    sender: int
    receiver: int
    transfer: ServiceCopy | None = None
    original: bytes = b""

    @classmethod
    def before(cls, cpu, tasks, server, sender):
        receiver = word(cpu, sender + 40)
        assert receiver not in (0, 127) and word(cpu, receiver + 40) == sender
        assert (word(cpu, sender + 32) << 9) & 0xFFFFFFFF == server
        client = (word(cpu, receiver + 32) << 9) & 0xFFFFFFFF
        assert (tasks[server], tasks[client]) == (9, 25)
        assert word(cpu, client + 0x124) == receiver and word(cpu, client + 0x158) == 21
        assert not word(cpu, client + 0x118)
        return cls(server, client, sender, receiver)

    def capture(self, cpu, prefix, address, access, size, low, high):
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200A38A8
        assert access == UC_MEM_READ_UNMAPPED and size == 4 and self.transfer is None
        assert cpu.reg_read(UC_ARM_REG_R6) == self.receiver and cpu.reg_read(UC_ARM_REG_R7) == self.sender
        assert word(cpu, self.sender + 40) == self.receiver and word(cpu, self.receiver + 40) == self.sender
        assert word(cpu, self.client + 0x118) == self.receiver and word(cpu, self.client + 0x158) == 0
        assert cpu.reg_read(UC_ARM_REG_R10) == address
        assert address & 0x1FFFFFF == word(cpu, self.receiver + 36)
        src = cpu.reg_read(UC_ARM_REG_R9)
        assert src == prefix + word(cpu, self.sender + 36)
        origin = backing(cpu, src, 16, low, high)
        table = backing(cpu, address, 16, low, high)
        kind, pointer, length, used = struct.unpack("<4I", cpu.mem_read(origin, 16))
        code, target, capacity, done = struct.unpack("<4I", cpu.mem_read(table, 16))
        assert (kind, length, used) == (code, capacity, done) == (145, 1032, 0)
        assert pointer + length <= 1 << 25 and target + length + 1116 <= 1 << 25
        payload = backing(cpu, prefix + pointer, length, low, high)
        destination = (address & ~0x1FFFFFF) + target
        output = backing(cpu, destination, length + 1116, low, high)
        assert table + 16 <= output and table // 4096 == output // 4096
        assert len({origin // 4096, payload // 4096, table // 4096}) == 3
        check_payload(cpu.mem_read(output + length, 1116))
        copy = ServiceCopy(self.sender, self.receiver, self.server, self.client, src & 0x1FFFFFF,
                           address & 0x1FFFFFF, table, bytes(cpu.mem_read(payload, length)),
                           output, True, length, destination, None)
        return EepromReply(self.server, self.client, self.sender, self.receiver, copy,
                           bytes(cpu.mem_read(table & ~4095, 4096)))

    def complete(self, cpu):
        copy = self.transfer
        assert copy is not None
        result = copy.complete(cpu)
        expected = bytearray(self.original)
        start = copy.output % 4096
        expected[start:start + len(copy.payload)] = copy.payload
        struct.pack_into("<I", expected, copy.table % 4096 + 12, len(copy.payload))
        assert cpu.mem_read(copy.table & ~4095, 4096) == expected
        result.update(status_word=struct.unpack_from("<I", copy.payload)[0],
                      reply_address=copy.output_address & 0x1FFFFFF, request_offset=expected[start + 1032 + 20])
        return result


def observe_cache_client(guest, prefix, task, events):
    def observe(cpu, pc, size, data):
        row = dict(event="EEPROM cache client instruction", task=task, pc=pc, r0=cpu.reg_read(UC_ARM_REG_R0),
                   remaining=cpu.reg_read(UC_ARM_REG_R10))
        if pc == 0x24D1C:
            reply = cpu.reg_read(UC_ARM_REG_SP) + 24
            row.update(reply=reply, status_word=word(cpu, prefix + reply))
        events.append(row)

    for site in (0x24D1C, 0x17530, 0x1752C):
        guest.hook_add(UC_HOOK_CODE, observe, begin=site, end=site)
