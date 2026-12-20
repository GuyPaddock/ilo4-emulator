"""Observe the stock SMIF service queue and copies between independently mapped tasks."""

import ctypes
from dataclasses import dataclass, field
from hashlib import sha256
import json
import struct

from unicorn import Uc, UC_HOOK_CODE, UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from chif_handler import finish, registration
from chif_transfer import MASK, chunks, read
from chif_whea import report_layout
from initial_task_services import page_descriptor
from provider_clients import owner, queued
from provider_receive import Receive
from retry_lookup import local_slot, word
from single_page_service import backing

Bounds = tuple[int, int]
Events = list[dict]
REQUEST = 3148
REPLY = 392


@dataclass
class Pages:
    """Hold physical ownership by local page, independent of the current FCSE prefix."""

    bounds: Bounds
    frames: dict[int, int] = field(default_factory=dict)

    def capture(self, cpu: Uc, prefix: int, start: int, length: int) -> None:
        assert 0 < start < start + length <= MASK + 1
        for address, _ in chunks(start, length):
            page = address & ~4095
            frame = backing(cpu, prefix + page, 4096, *self.bounds)
            assert self.frames.setdefault(page, frame) == frame
        assert len(set(self.frames.values())) == len(self.frames)

    def verify(self, cpu: Uc, prefix: int) -> None:
        assert not prefix & MASK
        for page, frame in self.frames.items():
            assert backing(cpu, prefix + page, 4096, *self.bounds) == frame

    def data(self, cpu: Uc, start: int, length: int) -> bytes:
        return b"".join(cpu.mem_read(self.frames[a & ~4095] + a % 4096, n)
                        for a, n in chunks(start, length))

    def expected(self, cpu: Uc, writes: list[tuple[int, bytes]]) -> dict[int, bytearray]:
        """Construct full-page expectations without performing any guest stores."""
        result = {frame: cpu.mem_read(frame, 4096) for frame in self.frames.values()}
        for local, data in writes:
            for address, n in chunks(local, len(data)):
                index = address % 4096
                frame = self.frames[address & ~4095]
                result[frame][index:index+n] = data[address-local:address-local+n]
        return result


def compare_pages(cpu: Uc, expected: dict[int, bytearray]) -> None:
    for frame, page in expected.items():
        actual = cpu.mem_read(frame, 4096)
        if actual != page:
            changed = [i for i, (a, b) in enumerate(zip(actual, page, strict=True)) if a != b]
            raise AssertionError((hex(frame), changed[:16]))


@dataclass
class Call:
    task: int
    handle: int
    local: int
    body: int
    output: int
    pages: Pages
    request: bytes
    name: str
    tx: int = 0
    reply: bytes = b""

    @classmethod
    def capture(cls, cpu: Uc, guest: Uc, prefix: int, task: int, handle: int, bounds: Bounds) -> "Call":
        local = guest.reg_read(UC_ARM_REG_R3)
        pages = Pages(bounds)
        pages.capture(cpu, prefix, local, 48)
        fields = struct.unpack("<12I", pages.data(cpu, local, 48))
        assert fields[:5] == (0, 256, 0, 0, 65) and fields[6:9] == (REQUEST, 0, 145)
        assert fields[10:] == (REPLY, 0)
        body, output = fields[5], fields[9]
        spans = sorted(((local, 48), (body, REQUEST), (output, REPLY)))
        bottom, top = struct.unpack("<II", cpu.mem_read(task + 0x1EC, 8))
        for i, (start, length) in enumerate(spans):
            assert bottom <= start and start + length <= (top if i == 2 else spans[i+1][0])
            pages.capture(cpu, prefix, start, length)
        payload = pages.data(cpu, body, REQUEST)
        assert struct.unpack_from("<I", payload)[0] == 2
        label, sep, _ = payload[16:48].partition(b"\0")
        assert sep and label
        return cls(task, handle, local, body, output, pages, payload, label.decode("ascii"))

    def context(self) -> dict:
        return dict(task=self.task, handle=self.handle, request=self.tx, name=self.name)

    def cursor(self, cpu: Uc, receiver: int) -> None:
        assert owner(cpu, self.tx) == self.task and word(cpu, self.task + 0x124) == self.tx
        assert word(cpu, self.tx + 40) == receiver and word(cpu, receiver + 40) == self.tx
        assert word(cpu, self.tx + 36) == self.local + 32


class Smif:
    """Retain posted receive, waiting calls and the one in-service call across switches."""

    def __init__(self, cpu: Uc, events: Events, low: int, high: int) -> None:
        self.start = len(events)
        self.bounds = low, high
        record, = [e for e in events if e["event"] == "SMIF directory record verified"]
        post, = [e for e in events if e["event"] == "SMIF receive posted"]
        self.worker = post["task"]
        self.receive = Receive.resolve(cpu, self.worker, 301, 304)
        self.receive.queued(cpu)
        assert registration(cpu, self.worker) == record
        assert self.receive.endpoint == post["peer"] == record["peer"]
        assert self.receive.record == post["request"]
        self.endpoint = record["endpoint"]
        self.table = post["descriptor"]
        self.buffer = post["buffer"]
        self.rx = self.receive.record
        self.server = self.receive.endpoint
        self.active: Call | None = None
        self.pending: dict[int, Call] = {}
        self.sending: Call | None = None
        self.destination = Pages(self.bounds)
        self.expected: dict[int, bytearray] = {}
        self.queue = None
        self.returned: dict[int, Call] = {}

    def prepare(self, cpu: Uc, guest: Uc, prefix: int, task: int, handle: int, op: int, events: Events) -> None:
        if op == 152 and handle != 5:
            namespace = word(cpu, task + 0x78)
            slot = local_slot(cpu, namespace, handle)
            if word(cpu, slot) != handle << 6 | 1 or word(cpu, slot + 32) != self.endpoint:
                return
            assert word(cpu, slot + 16) == namespace and word(cpu, self.endpoint + 16) == self.server
            assert self.sending is None and task not in self.returned
            call = Call.capture(cpu, guest, prefix, task, handle, self.bounds)
            self.sending = call
            events.append(dict(event="SMIF command submitted", task=task, handle=handle, name=call.name,
                               command=2, descriptor=call.local, input=call.body, output=call.output,
                               length=len(call.request), capacity=REPLY, digest=sha256(call.request).hexdigest()))
        if task != self.worker or handle != self.receive.handle or op not in (59, 66):
            return
        if op == 66:
            call = self.active
            assert call is not None
            call.cursor(cpu, self.rx)
            local = guest.reg_read(UC_ARM_REG_R3)
            kind, pointer, count, progress = struct.unpack("<4I", read(cpu, prefix+local, 16, *self.bounds))
            assert (kind, count, progress) == (145, REPLY, 0)
            call.reply = read(cpu, prefix+pointer, REPLY, *self.bounds)
            assert call.pages.data(cpu, call.local + 32, 16) == struct.pack("<4I", 145, call.output, REPLY, 0)
            self.expected = call.pages.expected(cpu, [(call.local + 44, struct.pack("<I", REPLY)), (call.output, call.reply)])
        elif self.pending:
            assert self.active is None
            self.snapshot(cpu, prefix, self.pending[word(cpu, self.server + 12) & ~63])

    def snapshot(self, cpu: Uc, prefix: int, call: Call) -> None:
        self.destination.capture(cpu, prefix, self.table, 48)
        self.destination.capture(cpu, prefix, self.buffer, REQUEST)
        assert not set(self.destination.frames.values()).intersection(call.pages.frames.values())
        assert struct.unpack("<12I", self.destination.data(cpu, self.table, 48)) == (
            4, self.buffer, REQUEST, 0, 20, 0, 0, 0, 148, 0, 0, 0)
        assert call.pages.data(cpu, call.body, REQUEST) == call.request
        descriptor = struct.pack("<10I", 0, 256, 0, 1, 17, self.buffer, REQUEST, REQUEST, 148, self.buffer + REQUEST)
        self.expected = self.destination.expected(cpu, [(self.table, descriptor), (self.buffer, call.request)])

    def map_peer(self, cpu: Uc, task: int, op: int, handle: int, address: int, access: int, size: int,
                 prefix: int, dram: ctypes.Array, mapped: list[int], events: Events) -> bool:
        if address & ~MASK == prefix:
            return False
        sending = self.sending
        if sending is not None and task == sending.task and op == 152:
            assert self.active is None and word(cpu, self.rx + 36) == self.table
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x200A38A8 and address == cpu.reg_read(UC_ARM_REG_R10)
            assert address & MASK == self.table and access == UC_MEM_READ_UNMAPPED and size == 4
            assert cpu.reg_read(UC_ARM_REG_R6) == self.rx
            tx = cpu.reg_read(UC_ARM_REG_R7)
            assert owner(cpu, tx) == task and word(cpu, self.rx + 40) == tx and word(cpu, tx + 40) == self.rx
            assert cpu.reg_read(UC_ARM_REG_R9) == prefix + sending.local
            self.snapshot(cpu, address & ~MASK, sending)
            view = self.destination
        elif task == self.worker and handle == self.receive.handle and op in (59, 66):
            call = self.active if op == 66 else self.pending[word(cpu, self.rx + 40)]
            assert call is not None
            view = call.pages
            view.verify(cpu, address & ~MASK)
        else:
            return False
        base = address & ~MASK
        for local, frame in view.frames.items():
            page = base + local
            assert page not in mapped
            cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + frame - self.bounds[0])
            mapped.append(page)
        events.append(dict(event="SMIF peer pages", task=task, operation=op, prefix=base,
                           pages=[[p, frame] for p, frame in view.frames.items()]))
        return True

    def delivered(self, cpu: Uc, call: Call, events: Events) -> None:
        assert self.active is None and self.expected
        call.cursor(cpu, self.rx)
        assert owner(cpu, self.rx) == self.worker and word(cpu, self.rx + 36) == self.table + 32
        assert word(cpu, call.task + 0x158) == 21
        compare_pages(cpu, self.expected)
        self.expected.clear()
        self.active = call
        events.append(dict(event="SMIF delivered", worker=self.worker, receive=self.rx, buffer=self.buffer,
                           digest=sha256(call.request).hexdigest(), length=REQUEST,
                           lengths=[n for a, n in chunks(self.buffer, REQUEST)], **call.context()))

    def sent(self, cpu: Uc, task: int, request: int, tasks: dict, events: Events) -> None:
        call = self.sending
        assert call is not None and task == call.task and owner(cpu, request) == task
        call.tx = request
        self.sending = None
        if word(cpu, request + 40) == self.rx:
            self.delivered(cpu, call, events)
        else:
            assert self.active is not None and request not in self.pending
            self.pending[request] = call
            queue = queued(cpu, self.server, tasks)
            assert queue == {k: v.task for k, v in self.pending.items()}
            events.append(dict(event="SMIF queued", server=self.server, head=word(cpu, self.server+12) & ~63,
                               depth=len(queue), **call.context()))

    def complete(self, cpu: Uc, task: int, handle: int, op: int, events: Events) -> None:
        if task != self.worker or handle != self.receive.handle or op not in (59, 66):
            return
        if op == 59:
            if self.pending:
                call = self.pending.pop(word(cpu, self.rx + 40))
                self.delivered(cpu, call, events)
            return
        call = self.active
        assert call is not None and call.reply and self.expected
        compare_pages(cpu, self.expected)
        self.expected.clear()
        assert word(cpu, self.rx + 40) == word(cpu, call.tx + 40) == 0
        assert word(cpu, call.task + 0x118) == call.tx and not word(cpu, call.task + 0x158)
        self.active = None
        self.returned[call.task] = call
        events.append(dict(event="SMIF reply delivered", worker=task, receive=self.rx,
                           words=list(struct.unpack_from("<4I", call.reply)), length=len(call.reply),
                           digest=sha256(call.reply).hexdigest(), **call.context()))

    def observe(self, cpu: Uc, guest: Uc, prefix: int, task: int, events: Events) -> None:
        if task in self.returned:
            call = self.returned.pop(task)
            call.pages.verify(cpu, prefix)
            assert call.pages.data(cpu, call.output, REPLY) == call.reply
            events.append(dict(event="SMIF client resumed", prefix=prefix, digest=sha256(call.reply).hexdigest(),
                               **call.context()))
        if task != self.worker:
            return

        def mark(machine: Uc, pc: int, width: int, data: object) -> None:
            call = self.active
            assert call is not None
            reg = machine.reg_read
            if pc == 0x2A244:
                assert reg(UC_ARM_REG_R0) == self.buffer
                assert read(cpu, prefix + self.buffer, REQUEST, *self.bounds) == call.request
            if pc == 0x10674:
                slot = reg(UC_ARM_REG_R5)
                assert slot in range(0x9398C, 0x9398C + 760, 76)
                assert read(cpu, prefix + slot + 8, 34, *self.bounds) == call.request[16:50]
                events.append(dict(event="SMIF channel selected", task=task, client=call.task, slot=slot,
                                   channel=int.from_bytes(call.request[48:50], "little"), name=call.name))
            events.append(dict(event="SMIF service instruction", task=task, pc=pc, client=call.task, name=call.name,
                               r0=reg(UC_ARM_REG_R0), r1=reg(UC_ARM_REG_R1), r2=reg(UC_ARM_REG_R2)))
        for pc in (0x2A244, 0x2A2A8, 0x10674, 0x2A2C4):
            guest.hook_add(UC_HOOK_CODE, mark, begin=pc, end=pc)

    def save_queue(self, cpu: Uc, guest: Uc, region, events: Events) -> None:
        assert self.active is not None and self.queue is None
        region.verify_mapping(cpu)
        page = bytes(cpu.mem_read(region.physical, 4096))
        assert guest.mem_read(region.page, 4096) == page
        allocations = [e for e in events if e["event"] == "initial task supervisor reply"
                       and e["status"] == 0 and e["operation"] in (19, 93, 85)][-3:]
        assert [e["operation"] for e in allocations] == [19, 93, 85]
        self.queue = region, page, allocations
        events.append(dict(event="SMIF channel page initialized", task=self.worker,
                           physical=region.physical, digest=sha256(page).hexdigest(),
                           allocations=[e["r3"] for e in allocations]))

    def offer(self, cpu: Uc, guest: Uc, prefix: int, local: int, pages: dict):
        from provider_syslog import QueueRegistration
        assert self.queue and self.active is not None
        region, page, allocations = self.queue
        assert page_descriptor(cpu, prefix + (region.page & MASK)) == region.physical | 0xff2
        assert cpu.mem_read(region.physical, 4096) == page
        offer = QueueRegistration.capture(cpu, guest, self.worker, prefix, local, region, pages, allocations)
        assert offer.name == f"CHIF_SVC_MSGQ_{int.from_bytes(self.active.request[48:50], 'little')}"
        self.queue = None
        return offer

    def pending_child(self, cpu: Uc, guest: Uc, task: int, prefix: int, events: Events) -> None:
        """End before submitting the first object list addressed to the error handler."""
        namespace = word(cpu, task + 0x78)
        local = guest.reg_read(UC_ARM_REG_R3)
        raw = read(cpu, prefix + local, 112, *self.bounds)
        assert guest.mem_read(prefix + local, 112) == raw
        rows = list(struct.iter_unpack("<4I", raw))
        assert [(r[0], r[1]) for r in rows[:6]] == [(0, 1), (3, 111), (3, 1), (3, 113), (3, 115), (67, 0)]
        assert rows[-1][0] == 128 and all(not r[3] for r in rows)
        slot = local_slot(cpu, namespace, rows[1][1])
        child = word(cpu, slot + 16)
        assert word(cpu, slot) == (111 << 6) | 6 and word(cpu, child + 0x78) == namespace
        name = bytes(cpu.mem_read(word(cpu, child + 0xC4), word(cpu, child + 0xC8)))
        pc, state, base, top = (word(cpu, child + i) for i in (28, 0x158, 0x1EC, 0x1F0))
        assert name == b"eh_intf_servicer" and (pc, state, base, top) == (0x2A480, 4, 0x2000, 0x3EC4)
        frames = []
        for address, source, view in ((base, 106, 109), (base + 4096, 107, 110)):
            physical = local_slot(cpu, namespace, source)
            virtual = local_slot(cpu, namespace, view)
            assert word(cpu, virtual + 48) == physical and word(cpu, physical + 52) == virtual
            frame = word(cpu, physical + 24)
            assert frame not in frames and self.bounds[0] <= frame <= self.bounds[1] - 4096
            assert backing(cpu, prefix + address, 4096, *self.bounds) == frame
            frames.append(frame)
        endpoint = local_slot(cpu, namespace, 46)
        peer = local_slot(cpu, namespace, 47)
        assert word(cpu, endpoint + 16) == peer and word(cpu, peer + 16) == endpoint
        receive = word(cpu, peer + 12)
        handler = owner(cpu, receive)
        assert word(cpu, handler + 0x78) == namespace
        assert cpu.mem_read(word(cpu, handler + 0xC4), word(cpu, handler + 0xC8)) == b"AspaceErrorHandler"
        events.append(dict(event="HEALTH interface handoff pending", task=task, child=child, name=name.decode(),
                           entry=pc, state=state, stack=[base, top], frames=frames, handle=46, operation=152,
                           handler=handler, receive=receive, descriptor=local, rows=rows))

    def finish(self, network, events: Events, sntp_boundary: int, smif_boundary: int) -> None:
        print("SMIF_TRANSFER", json.dumps(events[self.start:]), flush=True)
        prior = events[:self.start]
        end = report_layout(prior)
        finish(network, prior[:end], sntp_boundary, smif_boundary)
