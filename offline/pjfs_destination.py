"""Observe a direct PJFS transfer whose data extends past the descriptor page."""

from dataclasses import dataclass
import struct

from unicorn import UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC

from pjfs_receive import ClientSend, WaitingReceive
from retry_lookup import word
from single_page_service import backing


@dataclass(frozen=True)
class SplitDestination:
    receiver: WaitingReceive
    sender: ClientSend
    address: int
    physical: int
    before: bytes
    first: int

    @classmethod
    def capture(cls, cpu, receiver, sender, mapped, address, access, width, low, high):
        assert access == UC_MEM_WRITE_UNMAPPED and width == 4
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200B301C
        assert word(cpu, 0x203B5B4C) == sender.task
        assert word(cpu, sender.request + 40) == receiver.request
        assert word(cpu, receiver.request + 40) == sender.request
        assert address % 4096 == 0 and address - 4096 in mapped
        assert address & 0x1FFFFFF == (receiver.descriptor & ~4095) + 4096
        assert backing(cpu, address - 4096, 4096, low, high) == receiver.physical
        physical = backing(cpu, address, 4096, low, high)
        assert physical not in (receiver.physical, sender.physical)
        data = struct.unpack_from("<4I", receiver.page, receiver.descriptor % 4096 + 48)
        kind, start, capacity, used = data
        assert (kind, capacity, used) == (81, 2048, 0)
        first = (address & 0x1FFFFFF) - start
        assert 0 < first <= len(sender.request_data) - width and len(sender.request_data) <= capacity
        assert cpu.mem_read(receiver.physical + start % 4096, first) == sender.request_data[:first]
        return cls(receiver, sender, address, physical, bytes(cpu.mem_read(physical, 4096)), first)

    def complete(self, cpu):
        """Compare both pages with the submitted buffers, including all untouched bytes."""
        rx, tx = self.receiver, self.sender
        expected = bytearray(rx.page + self.before)
        for index, kind, capacity, payload in ((0, 1, 72, tx.header), (1, 17, 512, tx.path),
                                               (3, 81, 2048, tx.request_data)):
            offset = rx.descriptor % 4096 + index * 16
            code, pointer, length, used = struct.unpack_from("<4I", expected, offset)
            assert (code, length, used) == (kind, capacity, 0)
            assert pointer // 4096 == rx.descriptor // 4096 and len(payload) <= capacity
            struct.pack_into("<I", expected, offset + 12, len(payload))
            expected[pointer % 4096:pointer % 4096 + len(payload)] = payload
        assert cpu.mem_read(rx.physical, 4096) == expected[:4096]
        assert cpu.mem_read(self.physical, 4096) == expected[4096:]
        assert word(cpu, rx.request + 40) == tx.request and word(cpu, tx.request + 40) == rx.request
        assert word(cpu, rx.request + 36) == rx.descriptor + 64 and word(cpu, tx.request + 36) == tx.descriptor + 64
        return dict(event="PJFS split destination verified", task=tx.task, worker=rx.worker,
                    request=tx.request, receive=rx.request, page=self.address, physical=self.physical,
                    first=self.first, second=len(tx.request_data) - self.first)
