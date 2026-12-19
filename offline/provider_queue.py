"""Witness a native log reply to a resumed event client without supplying its result."""

from dataclasses import dataclass
import hashlib
import struct

from unicorn.arm_const import UC_ARM_REG_R9, UC_ARM_REG_R10

from provider_clients import owner, queued
from provider_receive import Receive
from retry_lookup import local_slot, word
from single_page_service import backing


@dataclass(frozen=True)
class LogReply:
    worker: int
    client: int
    tx: int
    rx: int
    descriptor: int
    output: int
    data: bytes
    expected: dict[int, bytes]

    @classmethod
    def capture(cls, cpu, worker, client, tx, rx, prefix, low, high):
        assert owner(cpu, tx) == worker and owner(cpu, rx) == client
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        assert word(cpu, client + 0x124) == word(cpu, client + 0x118) == rx
        assert word(cpu, client + 0x158) == 0
        src, dst = (cpu.reg_read(reg) for reg in (UC_ARM_REG_R9, UC_ARM_REG_R10))
        assert src == prefix + word(cpu, tx + 36) and dst & 0x1ffffff == word(cpu, rx + 36)
        table = backing(cpu, src, 16, low, high)
        descriptor = backing(cpu, dst, 16, low, high)
        kind, pointer, length, progress = struct.unpack("<4I", cpu.mem_read(table, 16))
        other, output, capacity, used = struct.unpack("<4I", cpu.mem_read(descriptor, 16))
        assert (other, capacity, used) == (145, 2120, 0)
        assert (kind, progress) == (145, 0) and length in (4, 8)
        assert pointer + length <= 1 << 25 and output + capacity <= 1 << 25
        source = backing(cpu, prefix + pointer, length, low, high)
        target = backing(cpu, (dst & ~0x1ffffff) + output, length, low, high)
        assert not {source >> 12, table >> 12} & {target >> 12, descriptor >> 12}
        assert target + length <= descriptor or descriptor + 16 <= target
        data = bytes(cpu.mem_read(source, length))
        pages = {page: bytearray(cpu.mem_read(page, 4096)) for page in {descriptor & ~4095, target & ~4095}}
        struct.pack_into("<I", pages[descriptor & ~4095], descriptor % 4096 + 12, length)
        pages[target & ~4095][target % 4096:target % 4096 + length] = data
        return cls(worker, client, tx, rx, descriptor, target, data, {k: bytes(v) for k, v in pages.items()})

    def complete(self, cpu, written):
        assert written == len(self.data)
        assert word(cpu, self.tx + 40) == word(cpu, self.rx + 40) == 0
        assert word(cpu, self.client + 0x118) == self.rx and word(cpu, self.client + 0x158) == 0
        for page, expected in self.expected.items():
            assert cpu.mem_read(page, 4096) == expected
        return dict(event="resumed client BLACKBOX reply", worker=self.worker, task=self.client,
                    request=self.rx, receive=self.tx, count=written, digest=hashlib.sha256(self.data).hexdigest(),
                    resume=word(cpu, self.client + 28))


def backlog(cpu, clients, tasks):
    """Match all outstanding external event calls to the posted receive and its wait tree."""
    bindings = [r for r in clients.bindings.values() if r["name"] == "iLOEvents"]
    worker, = {r["worker"] for r in bindings}
    post = clients.post[worker]
    assert post == Receive.resolve(cpu, worker, post.handle, post.service)
    assert {r["receive"] for r in bindings} == {post.record}
    assert {r["server"] for r in bindings} == {post.endpoint}
    senders = {r["task"] for r in bindings}
    assert clients.routes.keys() == clients.pending.keys()
    routed = {t for t, r in clients.routes.items() if r == post.record}
    assert routed <= senders
    pending = {clients.pending[t]: t for t in routed}
    assert len(pending) == len(routed)
    peer = word(cpu, post.record + 40)
    if peer == 127:
        post.queued(cpu)
        assert not pending
        active = 0
        peer = 0
    else:
        assert peer in pending and word(cpu, peer + 40) == post.record
        active = pending.pop(peer)
        assert owner(cpu, peer) == active and word(cpu, active + 0x158) == 21
        assert word(cpu, active + 0x124) == peer and word(cpu, active + 0x118) == 0
        if pending:
            tree = queued(cpu, post.endpoint, tasks)
            assert tree == pending
        else:
            assert word(cpu, post.endpoint + 12) == 0
    return dict(event="event backlog checked", worker=worker, receive=post.record, client=active,
                request=peer, waiting=len(pending))


def shared_binding(cpu, clients, task, handle):
    """An activated sibling can use a provider reference in its shared object table."""
    namespace = word(cpu, task + 0x78)
    if not 0 < handle <= word(cpu, namespace + 0x38):
        return None
    ref = local_slot(cpu, namespace, handle)
    if word(cpu, ref) != handle << 6 | 1 or word(cpu, ref + 16) != namespace:
        return None
    target = word(cpu, ref + 32)
    for row in clients.bindings.values():
        if row["endpoint"] != target or row["handle"] != handle or row["task"] == task:
            continue
        if word(cpu, row["task"] + 0x78) != namespace:
            continue
        server = row["server"]
        assert word(cpu, target + 16) == server and word(cpu, server + 16) == target
        return dict(row, event="client shares provider reference", task=task,
                    original_task=row["task"], reference=ref, namespace=namespace)


def refresh_listener(cpu, listener):
    """Keep the original xeplat descriptor and buffers stable across unrelated work on a shared page."""
    assert not listener.paired and not listener.waiting and not listener.sends
    before = listener.page
    after = bytes(cpu.mem_read(listener.physical, 4096))
    descriptor, buffer = listener.local % 4096, listener.buffer % 4096
    assert listener.local // 4096 == listener.buffer // 4096
    for start, length in ((descriptor, 48), (buffer, 52)):
        assert start + length <= 4096
        assert before[start:start + length] == after[start:start + length]
    from dataclasses import replace
    replace(listener, page=after).verify_posted_receive(cpu)
    listener.page = after
    return dict(event="idle xeplat receive checked", worker=listener.worker, receive=listener.request,
                descriptor=listener.local, buffer=listener.buffer, page=listener.physical,
                changed=sum(a != b for a, b in zip(before, after)),
                before=hashlib.sha256(before).hexdigest(), after=hashlib.sha256(after).hexdigest())


def filesystem_waiters(cpu, endpoint, listener, sends, tasks):
    """Validate all blocked senders against their latest submission, across request reuse."""
    server = word(cpu, endpoint + 16)
    assert word(cpu, server + 16) == endpoint
    paired = word(cpu, listener.request + 40)
    assert paired and word(cpu, paired + 40) == listener.request
    latest = {s.request: s for s in sends}
    assert latest[paired].task == owner(cpu, paired)
    current = sends[-1]
    waiting = queued(cpu, server, tasks)
    assert waiting[current.request] == current.task and paired not in waiting
    for request, client in waiting.items():
        send = latest[request]
        assert send.task == client and word(cpu, request + 36) == send.descriptor
        assert cpu.mem_read(send.physical, 4096) == send.page
    return dict(event="PJFS pending tree checked", client=current.task, request=current.request,
                paired=paired, worker=listener.worker, waiting=sorted(waiting))
