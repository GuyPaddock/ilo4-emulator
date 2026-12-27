"""Verify local service calls using object links and page comparisons. Record metadata only."""

from dataclasses import dataclass
import struct

from initial_task_services import page_descriptor
from provider_receive import Receive
from retry_lookup import local_slot, word

CLIENT = 0x23844000
WORKER = 0x2384A000


def directory_peer(cpu, name, server):
    table = bytes(cpu.mem_read(word(cpu, 0x20009C00), 102400))
    key = name.encode("ascii") + bytes(1)
    index, = (i for i in range(0, len(table), 100) if table.startswith(key, i))
    registration = struct.unpack_from("<I", table, index + 88)[0]
    assert word(cpu, registration) == 131
    endpoint = word(cpu, registration + 4)
    assert word(cpu, endpoint) & 63 == 2
    assert word(cpu, endpoint + 16) == server and word(cpu, server + 16) == endpoint
    return index // 100, endpoint


def posted(cpu):
    post = Receive.resolve(cpu, CLIENT, 122, 123)
    post.queued(cpu)
    index, endpoint = directory_peer(cpu, "secmgr_service", post.endpoint)
    return dict(event="service receive linked to directory", task=CLIENT, handle=122, record=post.record,
                retained=post.endpoint, index=index, endpoint=endpoint, cursor=word(cpu, post.record + 36))


@dataclass
class LocalExchange:
    tx: int
    rx: int
    reply: bool
    src: int
    dst: int
    length: int
    endpoint: int
    expected: dict

    @classmethod
    def capture(cls, cpu, prefix, local, reply, low, high):
        ns = word(cpu, CLIENT + 0x78)
        assert ns == word(cpu, WORKER + 0x78)
        reference = local_slot(cpu, ns, 120)
        assert word(cpu, reference) == 120 << 6 | 1 and word(cpu, reference + 16) == ns
        endpoint = word(cpu, reference + 32)
        peer = word(cpu, endpoint + 16)
        assert directory_peer(cpu, "secmgr_config", peer) == (216, endpoint)
        rx = local_slot(cpu, ns, 116)
        assert word(cpu, rx) == 116 << 6 | 5 and word(cpu, rx + 32) << 9 & 0xffffffff == WORKER
        tx = word(cpu, CLIENT + (0x124 if reply else 0x118))
        assert word(cpu, tx + 32) << 9 & 0xffffffff == CLIENT
        if reply:
            assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        else:
            assert word(cpu, peer + 12) == rx and word(cpu, rx + 40) == 127
        dst = word(cpu, (tx if reply else rx) + 36)
        pages = {}

        def span(offset, length):
            assert 0 <= offset < offset + length <= 1 << 25
            while length:
                desc = page_descriptor(cpu, prefix + (offset & ~4095))
                page = desc & ~4095
                assert desc & 4095 == 0xffe and low <= page <= high - 4096
                if page not in pages:
                    pages[page] = bytearray(cpu.mem_read(page, 4096))
                pos = offset % 4096
                part = min(length, 4096 - pos)
                yield memoryview(pages[page])[pos:pos + part]
                offset += part
                length -= part

        def read(offset, length):
            return b"".join(span(offset, length))

        def write(offset, data):
            for part in span(offset, len(data)):
                part[:] = data[:len(part)]
                data = data[len(part):]
            assert not data

        if not reply:
            assert struct.unpack("<4I", read(local, 16)) == (0, 256, 0, 0)
        kind, source, size, done = struct.unpack("<4I", read(local if reply else local + 16, 16))
        assert (kind, size, done) == ((145, 4616, 0) if reply else (65, 4620, 0))
        kind, target, capacity, done = struct.unpack("<4I", read(dst, 16))
        assert (kind, capacity, done) == (145 if reply else 4, size, 0)
        write(target, read(source, size))
        if reply:
            write(dst + 12, struct.pack("<I", size))
        else:
            write(dst, struct.pack("<12I", 0, 256, 0, 1, 17, target, size, size, 148, target + size, 0, 0))
        return cls(tx, rx, reply, local, dst, size, endpoint, pages)

    def finish(self, cpu):
        for page, expected in self.expected.items():
            assert cpu.mem_read(page, 4096) == expected
        src, dst = (self.rx, self.tx) if self.reply else (self.tx, self.rx)
        advance = 16 if self.reply else 32
        assert word(cpu, src + 36) == self.src + advance and word(cpu, dst + 36) == self.dst + advance
        if self.reply:
            assert word(cpu, src + 40) == word(cpu, dst + 40) == 0
            assert word(cpu, CLIENT + 0x118) == dst and word(cpu, CLIENT + 0x158) == 0
        else:
            assert word(cpu, src + 40) == dst and word(cpu, dst + 40) == src
            assert word(cpu, CLIENT + 0x124) == src and word(cpu, CLIENT + 0x158) == 21
        return dict(event="partition 19 local transfer", request=self.tx, receive=self.rx, reply=self.reply,
                    endpoint=self.endpoint, source=self.src, destination=self.dst, length=self.length, pages=len(self.expected))
