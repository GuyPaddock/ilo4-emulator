"""Verify CHIF's queued BLACKBOX sends, including noncontiguous stack pages."""

from dataclasses import dataclass, field
import hashlib
import struct

from retry_lookup import word
from single_page_service import backing

MASK = 0x1FFFFFF


def chunks(address, length):
    assert 0 < length <= 4164 and address & MASK <= (1 << 25) - length
    while length:
        width = min(length, 4096 - address % 4096)
        yield address, width
        address += width
        length -= width


def read(cpu, address, length, low, high):
    return b"".join(cpu.mem_read(backing(cpu, start, size, low, high), size)
                    for start, size in chunks(address, length))


def header(cpu, task, address, low, high, events):
    """The first 12 bytes can end a page whose successor is physically lower."""
    local = address & MASK
    assert word(cpu, task + 0x1EC) <= local <= word(cpu, task + 0x1F0) - 48
    fields = struct.unpack("<8I", read(cpu, address, 32, low, high))
    assert fields[:5] == (0, 256, 0, 0, 65) and fields[6:] == (4164, 0)
    if address % 4096 > 4096 - 32:
        parts = list(chunks(address, 32))
        events.append(dict(event="CHIF split request", task=task, local=local,
                           physical=[backing(cpu, a, n, low, high) for a, n in parts],
                           lengths=[n for _, n in parts]))
    return fields


@dataclass
class QueuedLog:
    task: int
    tx: int
    endpoint: int
    base: int
    local: int
    payload: bytes
    pages: dict
    bounds: tuple
    rx: int = 0
    worker: int = 0
    reply: bytes = b""
    expected: dict = field(default_factory=dict)

    @classmethod
    def capture(cls, cpu, task, request, remote, prefix, low, high, events):
        assert word(cpu, remote + 12) == request and word(cpu, request + 60) == (remote + 12) | 1
        local = word(cpu, request + 36)
        fields = header(cpu, task, prefix + local, low, high, events)
        assert fields[5] == 0x9A3C7
        descriptor = read(cpu, prefix + local + 32, 16, low, high)
        assert struct.unpack("<4I", descriptor) == (145, 0x99B7F, 2120, 0)
        payload = read(cpu, prefix + fields[5], fields[6], low, high)
        spans = ((local, 48), (fields[5], fields[6]), (0x99B7F, 8))
        pages = {start & ~4095: backing(cpu, start & ~4095, 4096, low, high)
                 for ptr, length in spans for start, _ in chunks(prefix + ptr, length)}
        assert len(set(pages.values())) == len(pages)
        events.append(dict(event="CHIF log queued", task=task, request=request, remote=remote,
                           descriptor=local, digest=hashlib.sha256(payload).hexdigest()))
        queued = cls(task, request, remote, prefix, local, payload, pages, (low, high))
        return queued

    @classmethod
    def direct_reply(cls, cpu, task, tx, worker, rx, prefix, local, low, high):
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        assert word(cpu, task + 0x1EC) <= local <= word(cpu, task + 0x1F0) - 16
        assert local % 4096 > 4096 - 16
        pages = {a & ~4095: backing(cpu, a & ~4095, 4096, low, high)
                 for p, n in ((local, 16), (0x99B7F, 8)) for a, _ in chunks(prefix + p, n)}
        assert len(set(pages.values())) == len(pages) == 3
        return cls(task, tx, 0, prefix, local - 32, b"", pages, (low, high), rx, worker)

    def before_receive(self, cpu, record):
        assert word(cpu, self.endpoint + 12) == self.tx and word(cpu, self.tx + 60) == (self.endpoint + 12) | 1
        assert word(cpu, record) == (127 << 6) | 5
        self.expected = {p: bytes(cpu.mem_read(p, 4096)) for p in self.pages.values()}

    def map_client(self, cpu, address, operation):
        """Resolve a page only within the saved request and only for the matching operation."""
        page = address & ~4095
        assert operation in (59, 66)
        spans = ((self.local, 32), (0x9A3C4, 4167)) if operation == 59 else (
            (self.local + 32, 16), (0x99B7F, len(self.reply)))
        assert any(self.base + ptr <= address < self.base + ptr + n for ptr, n in spans)
        physical = backing(cpu, page, 4096, *self.bounds)
        assert self.pages[page] == physical
        return physical

    def delivered(self, cpu, worker, record, prefix, events):
        assert not self.rx and word(cpu, worker + 0x118) != record
        assert word(cpu, self.tx + 40) == record and word(cpu, record + 40) == self.tx
        assert (word(cpu, record + 32) << 9) & 0xFFFFFFFF == worker
        assert word(cpu, record + 36) == 0x160060 and word(cpu, self.tx + 36) == self.local + 32
        fields = struct.unpack("<8I", read(cpu, prefix + 0x160040, 32, *self.bounds))
        assert fields == (0, 256, 0, 1, 17, 0x1600E8, 4164, 4164)
        assert read(cpu, prefix + fields[5], fields[6], *self.bounds) == self.payload
        assert read(cpu, self.base + 0x9A3C7, 4164, *self.bounds) == self.payload
        for page, data in self.expected.items():
            assert cpu.mem_read(page, 4096) == data
        self.rx, self.worker = record, worker
        events.append(dict(event="CHIF queued log delivered", task=self.task, request=self.tx,
                           worker=worker, receive=record, length=fields[7],
                           digest=hashlib.sha256(self.payload).hexdigest()))

    def prepare_reply(self, cpu, worker, prefix):
        assert self.rx and worker == self.worker and not self.reply
        assert word(cpu, self.tx + 40) == self.rx and word(cpu, self.rx + 40) == self.tx
        kind, pointer, count, progress = struct.unpack("<4I", read(cpu, prefix + 0x160020, 16, *self.bounds))
        assert (kind, pointer, progress) == (145, 0x161134, 0) and count in (4, 8)
        self.reply = read(cpu, prefix + pointer, count, *self.bounds)
        desc = self.base + self.local + 32
        assert struct.unpack("<4I", read(cpu, desc, 16, *self.bounds)) == (145, 0x99B7F, 2120, 0)
        self.expected = {p: bytearray(cpu.mem_read(p, 4096)) for p in self.pages.values()}
        for start, data in ((desc + 12, struct.pack("<I", count)), (self.base + 0x99B7F, self.reply)):
            addr = backing(cpu, start, len(data), *self.bounds)
            self.expected[addr & ~4095][addr % 4096:addr % 4096 + len(data)] = data

    def complete(self, cpu, events):
        assert self.reply and not word(cpu, self.tx + 40) and not word(cpu, self.rx + 40)
        assert word(cpu, self.task + 0x118) == self.tx and not word(cpu, self.task + 0x158)
        for page, data in self.expected.items():
            assert cpu.mem_read(page, 4096) == data
        events.append(dict(event="CHIF queued log reply" if self.endpoint else "CHIF split direct reply", task=self.task, request=self.tx, worker=self.worker,
                           receive=self.rx, local=self.local + 32, count=len(self.reply),
                           lengths=[n for _, n in chunks(self.local + 32, 16)],
                           digest=hashlib.sha256(self.reply).hexdigest()))
        return len(self.reply)
