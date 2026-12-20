"""Observe a scheduled ROM service exchange without supplying any reply bytes."""

from dataclasses import dataclass
import hashlib
import struct

from unicorn import UC_HOOK_MEM_READ
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from retry_lookup import word
from single_page_service import ServiceCopy

LOCAL_MASK = (1 << 25) - 1


def expected_page(before: bytes, copy: ServiceCopy) -> bytes:
    """Allow the declared receive buffer and the completed descriptor's count only."""
    assert len(before) == 4096 and copy.reply and len(copy.payload) == copy.declared == 280
    assert copy.table // 4096 == copy.output // 4096
    offset = copy.output % 4096
    cursor = copy.table % 4096
    assert offset + copy.declared <= 4096 and cursor + 16 <= 4096
    assert cursor + 16 <= offset or offset + copy.declared <= cursor
    target = copy.output_address & LOCAL_MASK
    assert target % 4096 == offset and copy.destination % 4096 == cursor
    assert target // 4096 == copy.destination // 4096
    assert struct.unpack_from("<4I", before, cursor) == (145, target, copy.declared, 0)
    expected = bytearray(before)
    struct.pack_into("<I", expected, cursor + 12, copy.declared)
    expected[offset:offset + copy.declared] = copy.payload
    return bytes(expected)


@dataclass
class RomExchange:
    client: int
    server: int
    request: int
    receive: int
    client_cursor: int
    server_cursor: int
    receive_page: int
    transfer: ServiceCopy | None = None
    expected: bytes = b""
    completed: bool = False
    consumed: bool = False

    @classmethod
    def after_send(cls, cpu, paired, delivered):
        assert paired["event"] == "NVDIMM ROM request paired"
        assert delivered["event"] == "NVDIMM ROM request delivered"
        for key in ("task", "receive", "request", "length"):
            assert paired[key] == delivered[key]
        watch = cls(paired["task"], paired["worker"], paired["request"], paired["receive"],
                    delivered["source_cursor"], delivered["target_cursor"], paired["physical"])
        watch.check_pair(cpu)
        return watch

    def check_pair(self, cpu):
        assert self.client != self.server and self.request != self.receive
        for record, owner, other, cursor in (
            (self.request, self.client, self.receive, self.client_cursor),
            (self.receive, self.server, self.request, self.server_cursor),
        ):
            assert (word(cpu, record + 32) << 9) & 0xFFFFFFFF == owner
            assert word(cpu, record + 40) == other
            assert word(cpu, record + 36) == cursor
        assert word(cpu, self.client + 0x158) == 21
        assert word(cpu, self.client + 0x124) == self.request
        assert not word(cpu, self.client + 0x118)

    def capture(self, cpu, copy):
        assert self.transfer is None and not self.completed
        assert (copy.sender, copy.receiver) == (self.server, self.client)
        assert (copy.tx, copy.rx) == (self.receive, self.request)
        assert (copy.source, copy.destination) == (self.server_cursor, self.client_cursor)
        assert copy.table & ~4095 != self.receive_page
        self.expected = expected_page(bytes(cpu.mem_read(copy.table & ~4095, 4096)), copy)
        self.transfer = copy

    def complete(self, cpu, copy):
        assert copy is self.transfer and not self.completed
        assert cpu.mem_read(copy.table & ~4095, 4096) == self.expected
        self.completed = True
        return dict(event="ROM response page verified", client=self.client, server=self.server,
                    request=self.request, receive=self.receive, physical=copy.table & ~4095,
                    local=copy.output_address & LOCAL_MASK, prefix=copy.output_address & ~LOCAL_MASK,
                    client_cursor=copy.destination + 16, server_cursor=copy.source + 16,
                    length=len(copy.payload), sha256=hashlib.sha256(copy.payload).hexdigest())

    def observe_client(self, cpu, guest, prefix, events):
        copy = self.transfer
        assert self.completed and not self.consumed and copy is not None
        local = copy.output_address & LOCAL_MASK
        address = prefix + local
        physical = copy.output & ~4095
        assert page_descriptor(cpu, address & ~4095) == physical | 0xFFE
        assert cpu.mem_read(copy.output, copy.declared) == copy.payload

        def read(machine, access, pointer, size, value, data):
            if self.consumed:
                return
            index = pointer - address
            assert 0 <= index <= copy.declared - size and size in (1, 2, 4)
            assert machine.mem_read(address, copy.declared) == copy.payload
            self.consumed = True
            events.append(dict(event="ROM response read by client", task=self.client,
                               pc=machine.reg_read(UC_ARM_REG_PC), prefix=prefix, local=local,
                               physical=physical, offset=index, size=size,
                               value=int.from_bytes(copy.payload[index:index + size], "little"),
                               sha256=hashlib.sha256(copy.payload).hexdigest()))

        guest.hook_add(UC_HOOK_MEM_READ, read, begin=address, end=address + copy.declared - 1)
