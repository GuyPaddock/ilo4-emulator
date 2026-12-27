"""Validate new queue regions and PJFS work after the native SyslogTask wait."""

from dataclasses import dataclass
import struct

from unicorn import Uc

from initial_task_services import page_descriptor
from retry_lookup import word, local_slot
from startup_region import SenderPacket, StartupRegion


def returned(events, operation, handle):
    return any(r["event"] == "initial task supervisor reply" and r["operation"] == operation
               and r["status"] == 0 and r["r3"] == handle for r in events)


def queue_region(cpu, task, prefix, source, view, events, low, high):
    """Recognize an allocated page and a distinct, still unbound task-local view."""
    namespace = word(cpu, task + 0x78)
    assert source != view and returned(events, 19, source)
    physical = local_slot(cpu, namespace, source)
    virtual = local_slot(cpu, namespace, view)
    address = word(cpu, virtual + 24)
    assert 4096 <= address <= (1 << 25) - 4096
    assert low <= word(cpu, physical + 24) <= high - 4096
    return StartupRegion.before_map(cpu, namespace, physical, virtual, prefix, (source, view), address)


def referenced_queue_region(cpu: Uc, task: int, prefix: int, source: int, reference: int,
                            events: list[dict], low: int, high: int) -> StartupRegion:
    """Check a single-reference view whose identifier is separate from its local slot."""
    namespace = word(cpu, task + 0x78)
    slot = local_slot(cpu, namespace, reference)
    assert word(cpu, slot) == reference << 6 | 1 and word(cpu, slot + 16) == namespace
    target = word(cpu, slot + 32)
    assert low <= target <= high - 64 and target % 64 == 0
    identifier = word(cpu, target)
    assert identifier & 63 == 4
    view = identifier >> 6
    assert word(cpu, target + 4) == slot
    assert word(cpu, slot + 36) == word(cpu, slot + 40) == slot
    assert word(cpu, target + 48) == word(cpu, target + 60) == 0

    assert returned(events, 19, source) and source != reference
    physical = local_slot(cpu, namespace, source)
    assert word(cpu, physical + 52) == 0
    assert low <= word(cpu, physical + 24) <= high - 4096
    address = word(cpu, target + 24)
    assert 4096 <= address <= (1 << 25) - 4096
    return StartupRegion.before_map(cpu, namespace, physical, target, prefix, (source, view), address)


@dataclass(frozen=True)
class QueueRegistration:
    name: str
    physical: int
    before: bytes
    source: int
    mutex: int
    ready: int
    packet: SenderPacket

    @classmethod
    def capture(cls, cpu, guest, task, prefix, local, region, pages, events):
        region.verify_mapping(cpu)
        namespace = word(cpu, task + 0x78)
        assert region.owner == namespace
        assert 0 < local <= (1 << 25) - 80 and local % 4096 <= 4096 - 80
        page = prefix + (local & ~4095)
        pte = page_descriptor(cpu, page)
        assert pte == pages[page] and pte & 4095 == 0xffe
        physical = pte & ~4095
        assert physical != region.physical
        before = bytes(cpu.mem_read(physical, 4096))
        assert guest.mem_read(page, 4096) == before
        rows = list(struct.iter_unpack("<4I", before[local % 4096:local % 4096 + 80]))
        assert [(kind, done) for kind, _, _, done in rows] == [(1, 0), (3, 0), (3, 0), (67, 0), (128, 0)]
        assert rows[-1] == (128, 0, 0, 0)
        source, mutex, ready = (row[1] for row in rows[1:4])
        assert local_slot(cpu, namespace, source) == region.source
        assert len({source, mutex, ready}) == 3
        for op, handle in ((93, mutex), (85, ready)):
            assert returned(events, op, handle)
            assert word(cpu, local_slot(cpu, namespace, handle)) == handle << 6 | 9
        length = rows[0][2]
        stack = (word(cpu, task + 0x1ec), word(cpu, task + 0x1f0))
        packet = SenderPacket.capture(guest, prefix, local, stack, length)
        leader, tail = b"reglink name=", b" passwd=MessageQueue\0"
        assert packet.payload.startswith(leader) and packet.payload.endswith(tail)
        name = packet.payload[len(leader):-len(tail)]
        assert name and all(32 < c < 127 for c in name)
        return cls(name.decode("ascii"), physical, before, source, mutex, ready, packet)

    def submitted(self, task, local):
        return dict(event="service queue registration submitted", task=task, descriptor=local, name=self.name,
                    source=self.source, mutex=self.mutex, ready=self.ready)


def repost_label(client, path, command, partition):
    """Match a repost to the original captured command, rather than deducing the caller from the opcode."""
    header = struct.unpack("<18I", client.header)
    assert header[0] == command and header[15] == len(path) and path == client.path
    assert header[17] == client.capacity + len(client.request_data)
    assert not path or (path.startswith(b"i:/vol0") and path.endswith(b"\0") and b"\0" not in path[:-1])
    return f"partition {partition} command {command}"


def waiting_for_repost(cpu, endpoint, listener, sends, tasks):
    """A caller can queue between a native reply and the worker's next receive."""
    from provider_clients import queued

    server = word(cpu, endpoint + 16)
    assert word(cpu, server + 16) == endpoint
    assert not word(cpu, listener.request + 40) and not word(cpu, listener.worker + 0x158)
    latest = {s.request: s for s in sends}
    waiting = queued(cpu, server, tasks)
    current = sends[-1]
    assert waiting[current.request] == current.task
    for request, client in waiting.items():
        send = latest[request]
        assert send.task == client and word(cpu, request + 36) == send.descriptor
        assert cpu.mem_read(send.physical, 4096) == send.page
    return dict(event="PJFS awaiting worker repost", client=current.task, request=current.request,
                paired=0, worker=listener.worker, waiting=sorted(waiting))


@dataclass(frozen=True)
class ShortEvent:
    """Single 40-byte descriptor observed when the worker reposts a receive."""

    src: int
    dst: int
    source: int
    target: int
    tx: int
    rx: int
    client: int
    worker: int
    origin: bytes
    before: bytes

    @classmethod
    def capture(cls, cpu, clients, post, src, dst, access, size, low, high, direct_handle=None):
        from unicorn import UC_MEM_READ_UNMAPPED
        from unicorn.arm_const import UC_ARM_REG_R7, UC_ARM_REG_R6
        from provider_clients import owner
        from single_page_service import backing

        assert access == UC_MEM_READ_UNMAPPED and size == 4
        tx, rx = cpu.reg_read(UC_ARM_REG_R7), cpu.reg_read(UC_ARM_REG_R6)
        client = owner(cpu, tx)
        assert owner(cpu, rx) == post.task and post.record == rx
        if direct_handle is not None:
            assert client == word(cpu, 0x203B5B4C) and client not in clients.pending
            bound = clients.resolve(cpu, client, direct_handle)
            assert bound["receive"] == rx and bound["server"] == post.endpoint
        else:
            assert clients.pending[client] == tx and clients.routes[client] == rx
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        assert word(cpu, tx + 36) == src % (1 << 25) and word(cpu, rx + 36) == dst % (1 << 25)
        source = backing(cpu, src, 16, low, high)
        target = backing(cpu, dst, 32, low, high)
        assert source // 4096 != target // 4096
        origin = bytes(cpu.mem_read(source & ~4095, 4096))
        before = bytes(cpu.mem_read(target & ~4095, 4096))
        for address, page, descriptor, kind in ((src, origin, source, 129), (dst, before, target, 1)):
            row = struct.unpack_from("<4I", page, descriptor % 4096)
            assert row == (kind, row[1], 40, 0)
            assert row[1] // 4096 == address % (1 << 25) // 4096 and row[1] % 4096 <= 4056
        return cls(src, dst, source, target, tx, rx, client, post.task, origin, before)

    def complete(self, cpu):
        assert word(cpu, self.tx + 40) == word(cpu, self.rx + 40) == 0
        assert word(cpu, self.tx + 36) == self.src % (1 << 25) + 16
        assert word(cpu, self.rx + 36) == self.dst % (1 << 25) + 16
        assert word(cpu, self.client + 0x118) == self.tx and not word(cpu, self.client + 0x158)
        assert cpu.mem_read(self.source & ~4095, 4096) == self.origin
        source = struct.unpack_from("<I", self.origin, self.source % 4096 + 4)[0] % 4096
        output = struct.unpack_from("<I", self.before, self.target % 4096 + 4)[0] % 4096
        expected = bytearray(self.before)
        expected[output:output+40] = self.origin[source:source+40]
        struct.pack_into("<I", expected, self.target % 4096 + 12, 40)
        assert cpu.mem_read(self.target & ~4095, 4096) == expected
        return dict(event="single descriptor event transfer", task=self.worker, client=self.client,
                    request=self.tx, receive=self.rx, count=40, saved_r0=word(cpu, self.client))
