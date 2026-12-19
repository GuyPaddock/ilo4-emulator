"""Observe client calls after native publication of iLOEvents and TM_SVC."""

from dataclasses import dataclass
import struct

from unicorn import UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from provider_receive import Receive, EventOffer
from retry_lookup import word, local_slot
from single_page_service import backing


def owner(cpu, request):
    return (word(cpu, request + 32) << 9) & 0xFFFFFFFF


def queued(cpu, server, tasks):
    """Follow each client request through the native pending tree, including backlinks."""
    stack = [(word(cpu, server + 12) & ~63, server + 12)]
    found = {}
    while stack:
        node, parent = stack.pop()
        assert node and node not in found
        client = owner(cpu, node)
        assert client in tasks and word(cpu, client + 0x124) == node
        assert word(cpu, client + 0x158) == 21 and not word(cpu, client + 0x118)
        assert word(cpu, node + 40) == word(cpu, client + 0x90) == 127
        assert word(cpu, node + 60) & ~3 == parent
        found[node] = client
        for offset in (52, 56):
            link = word(cpu, node + offset)
            if link:
                assert link & 63 == 52
                stack.append((link & ~63, node + 52))
    return found


@dataclass(frozen=True)
class EventReply:
    client: int
    worker: int
    tx: int
    rx: int
    source: int
    target: int
    value: int
    physical: int
    expected: bytes

    @classmethod
    def capture(cls, cpu, worker, clients, prefix, address, access, size, low, high):
        tx, rx, src, dst = (cpu.reg_read(r) for r in (UC_ARM_REG_R7, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_R10))
        client = owner(cpu, rx)
        assert owner(cpu, tx) == worker
        assert clients.pending[client] == rx and clients.post[worker].record == tx
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        assert word(cpu, client + 0x124) == word(cpu, client + 0x118) == rx and word(cpu, client + 0x158) == 0
        source, target = word(cpu, tx + 36), word(cpu, rx + 36)
        assert src == prefix + source and dst == address and dst & 0x1FFFFFF == target
        assert access == UC_MEM_READ_UNMAPPED and size == 4
        origin = backing(cpu, src, 16, low, high)
        output = backing(cpu, dst, 16, low, high)
        assert origin // 4096 != output // 4096
        kind, pointer, value, used = struct.unpack("<4I", cpu.mem_read(origin, 16))
        assert (kind, pointer, used) == (128, 0, 0)
        expected = bytearray(cpu.mem_read(output & ~4095, 4096))
        assert struct.unpack_from("<4I", expected, output % 4096) == (128, 0, 0, 0)
        struct.pack_into("<4I", expected, output % 4096, 128, 0, value, 1)
        return cls(client, worker, tx, rx, source, target, value, output & ~4095, bytes(expected))

    def complete(self, cpu):
        assert word(cpu, self.tx + 40) == word(cpu, self.rx + 40) == 0
        assert word(cpu, self.tx + 36) == self.source and word(cpu, self.rx + 36) == self.target
        assert cpu.mem_read(self.physical, 4096) == self.expected
        assert word(cpu, self.client + 0x118) == self.rx and word(cpu, self.client + 0x158) == 0
        return dict(event="provider client reply", task=self.worker, client=self.client,
                    request=self.rx, receive=self.tx, value=self.value, resume=word(cpu, self.client + 28))


class ProviderClients:
    """Retain binding identities independently of a task's current receive state."""

    def __init__(self, rows):
        self.bindings = {}
        self.post = {}
        for row in rows:
            if row["event"] == "client bound to queued provider receive":
                self.bindings[row["task"], row["handle"]] = row
        offer = rows[-4]
        assert offer["event"] == "provider event with endpoint transferred"
        self.pending = {offer["task"]: offer["tx"]}

    def observe_posts(self, posts):
        for post in posts.values():
            if any(p["receive"] == post.record and p["worker"] == post.task for p in self.bindings.values()):
                assert self.post.setdefault(post.task, post) == post

    def resolve(self, cpu, task, handle):
        if not handle or not any(t == task for t, h in self.bindings):
            return None
        ref = local_slot(cpu, word(cpu, task + 0x78), handle)
        if word(cpu, ref) == handle << 6 | 1:
            return next((r for (t, h), r in self.bindings.items()
                         if t == task and r["endpoint"] == word(cpu, ref + 32)), None)

    def sent(self, cpu, task, handle, request, tasks):
        row = self.resolve(cpu, task, handle)
        ns = word(cpu, task + 0x78)
        ref = local_slot(cpu, ns, handle)
        assert word(cpu, ref) == handle << 6 | 1 and word(cpu, ref + 16) == ns
        server, peer = row["server"], row["endpoint"]
        assert word(cpu, ref + 32) == peer and word(cpu, peer + 16) == server and word(cpu, server + 16) == peer
        assert word(cpu, server) & 63 == word(cpu, peer) & 63 == 2
        assert word(cpu, task + 0x158) == 21 and word(cpu, task + 0x124) == request and not word(cpu, task + 0x118)
        assert owner(cpu, request) == task
        link = word(cpu, request + 40)
        if link == 127:
            queue = queued(cpu, server, tasks)
            assert queue[request] == task
            depth = len(queue)
        else:
            assert link == row["receive"] and word(cpu, link + 40) == request
            assert owner(cpu, link) == row["worker"]
            depth = 0
        assert task not in self.pending
        self.pending[task] = request
        return dict(event="provider client send", name=row["name"], task=task, handle=handle, original=row["handle"], worker=row["worker"],
                    request=request, peer=link, server=server, depth=depth)


@dataclass(frozen=True)
class ReferenceCall:
    """Check the native copy of a task or endpoint reference with a 40-byte message."""

    sender: int
    post: Receive
    tx: int
    src: int
    dst: int
    source: int
    target: int
    original: bytes
    expected: bytes
    object_record: int
    object_link: int
    kind: int
    available: tuple[int, ...]

    @property
    def physical(self):
        return self.target & ~4095

    @classmethod
    def capture(cls, cpu, task, posts, prefix, address, access, size, low, high):
        from retry_lookup import namespace_slots
        tx, rx, src, dst = (cpu.reg_read(r) for r in (UC_ARM_REG_R7, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_R10))
        assert owner(cpu, tx) == task
        post, = [p for p in posts.values() if p.record == rx]
        assert post == Receive.resolve(cpu, post.task, post.handle, post.service)
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        assert src == prefix + word(cpu, tx + 36) and dst == address
        assert dst & 0x1FFFFFF == word(cpu, rx + 36)
        assert access == UC_MEM_READ_UNMAPPED and size == 4
        source = backing(cpu, src, 48, low, high)
        target = backing(cpu, dst, 48, low, high)
        assert source // 4096 != target // 4096
        original = bytes(cpu.mem_read(source & ~4095, 4096))
        expected = bytearray(cpu.mem_read(target & ~4095, 4096))
        start, end = source % 4096, target % 4096
        payload = word(cpu, source + 4)
        output = word(cpu, target + 4)
        handle = word(cpu, source + 20)
        assert struct.unpack_from("<12I", original, start) == (1, payload, 40, 0, 67, handle, 0, 0, 128, 0, 0, 0)
        fields = struct.unpack_from("<12I", expected, end)
        assert fields[:4] == (1, output, 40, 0)
        if fields[4] == 4:
            assert fields[6:8] == (22, 0)
            struct.pack_into("<4I", expected, end + 32, *fields[4:8])
            struct.pack_into("<I", expected, end + 16, 3)
            kind = 2
        else:
            assert fields[4:] == (67, 0, 0, 0, 128, 0, 0, 0)
            kind = 6
        assert payload // 4096 == (src & 0x1FFFFFF) // 4096 and payload % 4096 <= 4056
        assert output // 4096 == (dst & 0x1FFFFFF) // 4096 and output % 4096 <= 4056
        expected[output % 4096:output % 4096 + 40] = original[payload % 4096:payload % 4096 + 40]
        struct.pack_into("<I", expected, end + 12, 40)
        record = local_slot(cpu, word(cpu, task + 0x78), handle)
        assert word(cpu, record) == handle << 6 | kind
        free = tuple(h for h, r in namespace_slots(cpu, post.namespace) if word(cpu, r) == h << 6)
        return cls(task, post, tx, src - prefix, dst & 0x1FFFFFF, source, target, original, bytes(expected),
                   record, word(cpu, record + 16), kind, free)

    def complete(self, cpu):
        rx = self.post.record
        assert word(cpu, self.tx + 40) == rx and word(cpu, rx + 40) == self.tx
        assert word(cpu, self.tx + 36) == self.src + 32 and word(cpu, rx + 36) == self.dst + 32
        handle = word(cpu, self.target + 20)
        assert handle in self.available
        reference = local_slot(cpu, self.post.namespace, handle)
        assert word(cpu, reference) == handle << 6 | 1 and word(cpu, reference + 16) == self.post.namespace
        assert word(cpu, reference + 32) == self.object_record and word(cpu, self.object_record + 16) == self.object_link
        assert word(cpu, self.object_record) & 63 == self.kind
        expected = bytearray(self.expected)
        struct.pack_into("<3I", expected, self.target % 4096 + 20, handle, 0, 1)
        assert cpu.mem_read(self.source & ~4095, 4096) == self.original
        assert cpu.mem_read(self.physical, 4096) == expected
        return dict(event="provider client reference", kind=self.kind, task=self.sender, worker=self.post.task,
                    tx=self.tx, rx=rx, object_link=self.object_link, record=self.object_record, handle=handle,
                    reference=reference, service=self.post.endpoint)
