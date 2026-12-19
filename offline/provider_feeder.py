"""Check the event worker's reply to a sender in its own address space."""

from dataclasses import dataclass
import struct

from provider_clients import owner
from provider_receive import Receive
from retry_lookup import word
from single_page_service import backing


@dataclass(frozen=True)
class LocalReply:
    """Snapshot the suspended client before the kernel executes the worker's reply."""

    post: Receive
    sender: int
    request: int
    cursor: int
    physical: int
    before: bytes
    response: tuple[int, int]

    @classmethod
    def capture(cls, cpu, post: Receive, prefix: int, low: int, high: int):
        assert post == Receive.resolve(cpu, post.task, post.handle, post.service)
        rx = post.record
        tx = word(cpu, rx + 40)
        assert tx not in (0, 127) and word(cpu, tx + 40) == rx
        sender = owner(cpu, tx)
        assert sender != post.task and word(cpu, sender + 0x78) == post.namespace
        assert word(cpu, sender + 0x158) == 21 and word(cpu, sender + 0x124) == tx
        assert word(cpu, sender + 0x118) == 0
        cursor = word(cpu, tx + 36)
        physical = backing(cpu, prefix + cursor, 16, low, high)
        page = bytes(cpu.mem_read(physical & ~4095, 4096))
        assert struct.unpack_from("<4I", page, physical % 4096) == (128, 0, 0, 0)
        reply = backing(cpu, prefix + word(cpu, rx + 36), 16, low, high)
        assert reply // 4096 != physical // 4096
        kind, pointer, value, used = struct.unpack("<4I", cpu.mem_read(reply, 16))
        assert (kind, used) == (128, 0)
        return cls(post, sender, tx, cursor, physical, page, (pointer, value))

    def complete(self, cpu):
        assert word(cpu, self.request + 40) == word(cpu, self.post.record + 40) == 0
        assert word(cpu, self.request + 36) == self.cursor
        assert word(cpu, self.sender + 0x158) == 0 and word(cpu, self.sender + 0x118) == self.request
        assert word(cpu, self.sender + 28) == 0x1780A28
        pointer, value = self.response
        expected = bytearray(self.before)
        struct.pack_into("<III", expected, self.physical % 4096 + 4, pointer, value, 1)
        assert cpu.mem_read(self.physical & ~4095, 4096) == expected
        return dict(event="local event reply", task=self.post.task, client=self.sender,
                    request=self.request, receive=self.post.record, cursor=self.cursor,
                    pointer=pointer, value=value, resume=word(cpu, self.sender + 28))
