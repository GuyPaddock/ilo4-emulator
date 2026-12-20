"""Observe HEALTH's native child handoffs to its address-space error handler."""

import ctypes
from dataclasses import dataclass
from hashlib import sha256
import json
import struct

from unicorn import UC_HOOK_CODE, UC_MEM_READ_UNMAPPED, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_SP,
)

from initial_task_services import page_descriptor
from provider_clients import owner, queued
from retry_lookup import local_slot, namespace_slots, word
from smif_transfer import Bounds, Events, Pages, compare_pages

MASK = (1 << 25) - 1
HANDOFF = "HEALTH interface handoff pending"
ENTRIES = {"eh_intf_servicer": 0x2A480, "eh_intf_daemon": 0x2A560}


def task_name(cpu: Uc, task: int) -> str:
    length = word(cpu, task + 0xC8)
    assert 0 < length <= 64
    return bytes(cpu.mem_read(word(cpu, task + 0xC4), length)).decode("ascii")


@dataclass(frozen=True)
class Offered:
    handle: int
    slot: int
    kind: int
    target: int
    link: int

    @classmethod
    def capture(cls, cpu: Uc, namespace: int, handle: int, kind: int) -> "Offered":
        slot = local_slot(cpu, namespace, handle)
        assert word(cpu, slot) == handle << 6 | kind
        target = slot
        if kind == 1:
            assert word(cpu, slot + 16) == namespace
            target = word(cpu, slot + 32)
            assert target and target != slot and word(cpu, target) & 63 not in (0, 1)
        return cls(handle, slot, kind, target, word(cpu, target + 16))

    def transferred(self, cpu: Uc, namespace: int, received: int) -> dict:
        assert self == self.capture(cpu, namespace, self.handle, self.kind)
        record = local_slot(cpu, namespace, received)
        assert record not in (self.slot, self.target)
        assert word(cpu, record) == received << 6 | 1
        assert word(cpu, record + 16) == namespace and word(cpu, record + 32) == self.target
        return dict(source=self.handle, kind=self.kind, slot=self.slot, target=self.target,
                    received=received, reference=record, owner=namespace)


@dataclass
class Child:
    handle: int
    task: int
    name: str
    entry: int
    stack: list[int]
    memory: Pages
    activated: bool = False
    entered: bool = False
    called: bool = False

    @classmethod
    def inspect(cls, cpu: Uc, namespace: int, prefix: int, handle: int, bounds: Bounds) -> "Child":
        slot = local_slot(cpu, namespace, handle)
        assert word(cpu, slot) == handle << 6 | 6
        task = word(cpu, slot + 16)
        assert word(cpu, task + 0x78) == namespace and word(cpu, task + 0x158) == 4
        name = task_name(cpu, task)
        entry = word(cpu, task + 28)
        assert entry == ENTRIES[name]
        low, top = struct.unpack("<II", cpu.mem_read(task + 0x1EC, 8))
        assert low % 4096 == 0 and 4096 < top - low <= 8192
        pages = Pages(bounds)
        for local in range(low, top, 4096):
            pages.capture(cpu, prefix, local, 4096)
        return cls(handle, task, name, entry, [low, top], pages)

    def fields(self) -> dict:
        return dict(name=self.name, child=self.task, handle=self.handle, entry=self.entry,
                    stack=self.stack, frames=list(self.memory.frames.values()))


def stack_page(cpu: Uc, task: int, prefix: int, local: int, bounds: Bounds) -> Pages:
    bottom, top = struct.unpack("<II", cpu.mem_read(task + 0x1EC, 8))
    assert bottom <= local <= top - 112 and local % 4096 <= 4096 - 112
    page = Pages(bounds)
    page.capture(cpu, prefix, local, 112)
    return page


class Exchange:
    """Track one seven-row object list and its reply through native task switches."""

    def __init__(self, cpu: Uc, guest: Uc, prefix: int, parent: int, bounds: Bounds):
        self.parent = parent
        self.namespace = ns = word(cpu, parent + 0x78)
        self.src = guest.reg_read(UC_ARM_REG_R3)
        self.sender = stack_page(cpu, parent, prefix, self.src, bounds)
        raw = self.sender.data(cpu, self.src, 112)
        assert guest.mem_read(prefix + self.src, 112) == raw
        rows = list(struct.iter_unpack("<4I", raw))
        assert [r[0] for r in rows] == [0, 3, 3, 3, 3, 67, 128]
        assert rows[0] == (0, 1, 15, 0) and rows[5][1] == 0 and all(r[3] == 0 for r in rows)
        self.child = Child.inspect(cpu, ns, prefix, rows[1][1], bounds)
        self.offers = [Offered.capture(cpu, ns, row[1], kind)
                       for row, kind in zip(rows[1:5], (6, 1, 2, 2), strict=True)]
        self.free = {h for h, slot in namespace_slots(cpu, ns) if word(cpu, slot) == h << 6}
        endpoint = local_slot(cpu, ns, 46)
        peer = local_slot(cpu, ns, 47)
        assert word(cpu, endpoint + 16) == peer and word(cpu, peer + 16) == endpoint
        self.rx = word(cpu, peer + 12)
        self.handler = owner(cpu, self.rx)
        assert self.rx == local_slot(cpu, ns, 53) and word(cpu, self.rx) == 53 << 6 | 5
        assert task_name(cpu, self.handler) == "AspaceErrorHandler"
        assert word(cpu, self.handler + 0x78) == ns and word(cpu, self.rx + 40) == 190
        self.tx = word(cpu, parent + 0x124)
        assert owner(cpu, self.tx) == parent
        self.dst = word(cpu, self.rx + 36)
        self.receiver = stack_page(cpu, self.handler, prefix, self.dst, bounds)
        assert not set(self.sender.frames.values()).intersection(self.receiver.frames.values())
        self.before = self.receiver.data(cpu, self.dst, 112)
        assert [r[0] for r in struct.iter_unpack("<4I", self.before)] == [0, 3, 3, 3, 3, 67, 128]
        self.original = self.sender.expected(cpu, [])
        self.destination = self.receiver.expected(cpu, [])
        self.return_page = {}
        self.delivered = self.replied = False

    def pair(self, cpu: Uc) -> None:
        assert owner(cpu, self.rx) == self.handler and owner(cpu, self.tx) == self.parent
        assert word(cpu, self.rx + 40) == self.tx and word(cpu, self.tx + 40) == self.rx
        assert word(cpu, self.tx + 36) == self.src + 96 and word(cpu, self.rx + 36) == self.dst + 96
        assert word(cpu, self.parent + 0x158) == 21

    def check_delivery(self, cpu: Uc, events: Events) -> None:
        assert not self.delivered
        self.pair(cpu)
        compare_pages(cpu, self.original)
        observed = self.receiver.data(cpu, self.dst, 112)
        rows = list(struct.iter_unpack("<4I", observed))
        handles = [r[1] for r in rows[1:5]]
        assert len(set(handles)) == 4 and set(handles) <= self.free, (handles, sorted(self.free)[:8])
        transfers = [offer.transferred(cpu, self.namespace, handle)
                     for offer, handle in zip(self.offers, handles, strict=True)]
        frame, = self.receiver.frames.values()
        page = self.destination[frame]
        start = self.dst % 4096
        struct.pack_into("<4I", page, start, 0, 1, 15, 1)
        for i, handle in enumerate(handles + [0], 1):
            struct.pack_into("<I", page, start + i*16 + 4, handle)
            struct.pack_into("<I", page, start + i*16 + 12, 1)
        compare_pages(cpu, self.destination)
        self.first_reference = handles[0]
        self.delivered = True
        events.append(dict(event="HEALTH handler delivery", parent=self.parent, handler=self.handler,
                           tx=self.tx, rx=self.rx, src=self.src, dst=self.dst, transfers=transfers,
                           digest=sha256(page).hexdigest(), **self.child.fields()))

    def before_reply(self, cpu: Uc, guest: Uc, prefix: int) -> None:
        assert self.delivered and not self.replied
        self.pair(cpu)
        compare_pages(cpu, self.original)
        self.sender.verify(cpu, prefix)
        self.receiver.verify(cpu, prefix)
        assert guest.reg_read(UC_ARM_REG_R3) == self.first_reference
        self.reply = list(struct.unpack("<4I", self.receiver.data(cpu, self.dst + 96, 16)))
        self.handler_page = self.receiver.expected(cpu, [])
        assert self.reply[0:2] == [128, 0] and self.reply[3] == 0
        self.return_page = self.sender.expected(cpu, [(self.src + 96, struct.pack("<4I", *self.reply[:3], 1))])

    def check_reply(self, cpu: Uc, events: Events) -> None:
        assert self.return_page and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert word(cpu, self.rx + 40) == word(cpu, self.tx + 40) == 0
        assert word(cpu, self.parent + 0x118) == self.tx and word(cpu, self.parent + 0x158) == 0
        compare_pages(cpu, self.handler_page)
        compare_pages(cpu, self.return_page)
        self.replied = True
        events.append(dict(event="HEALTH handler reply", child=self.child.task, tx=self.tx, rx=self.rx,
                           fields=self.reply, digest=sha256(next(iter(self.return_page.values()))).hexdigest()))

    def map_stack(self, cpu: Uc, prefix: int, dram: ctypes.Array, mapped: list,
                  task: int, handle: int, op: int, address: int, access: int, size: int) -> bool:
        sending = (task, handle, op) == (self.parent, 46, 152)
        returning = (task, handle, op) == (self.handler, 53, 66)
        if not (sending or returning):
            return False
        current = word(cpu, 0x203B5B4C)
        assert current == self.handler and access == UC_MEM_READ_UNMAPPED and size == 4
        reg = cpu.reg_read
        source = reg(UC_ARM_REG_PC) == 0x200A38A0
        assert source or reg(UC_ARM_REG_PC) == 0x200A38A8
        assert reg(UC_ARM_REG_R6) == (self.rx if sending else self.tx)
        assert reg(UC_ARM_REG_R7) == (self.tx if sending else self.rx)
        assert word(cpu, self.rx + 40) == self.tx and word(cpu, self.tx + 40) == self.rx
        if source:
            assert address == reg(UC_ARM_REG_R9) == prefix + (self.src if sending else self.dst + 96)
            view = self.sender if sending else self.receiver
        else:
            assert address == reg(UC_ARM_REG_R10) == prefix + (self.dst if sending else self.src + 96)
            view = self.receiver if sending else self.sender
        view.verify(cpu, prefix)
        frame, = view.frames.values()
        page = address & ~4095
        assert page not in mapped
        cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + frame - view.bounds[0])
        mapped.append(page)
        return True


class Interface:
    """Track children from registration until their own first instructions."""

    def __init__(self, parent: int, bounds: Bounds):
        self.parent = parent
        self.bounds = bounds
        self.exchange: Exchange | None = None
        self.children: dict[int, Child] = {}
        self.binding: dict | None = None
        self.regions: dict[int, tuple[int, int]] = {}

    def stack_mapping(self, cpu: Uc, source: int, view: int) -> bool:
        ns = word(cpu, self.parent + 0x78)
        physical = local_slot(cpu, ns, source)
        virtual = local_slot(cpu, ns, view)
        if word(cpu, physical) != source << 6 | 4 or word(cpu, virtual) != view << 6 | 4:
            return False
        for slot in (physical, virtual):
            assert word(cpu, slot + 20) == ns
            assert word(cpu, slot + 24) % 4096 == 0
            assert word(cpu, slot + 28) == word(cpu, slot + 24) + 4095
        local, frame = word(cpu, virtual + 24), word(cpu, physical + 24)
        assert self.bounds[0] <= frame <= self.bounds[1] - 4096 and 0 < local <= MASK - 4095
        assert local not in self.regions and word(cpu, virtual + 48) == word(cpu, physical + 52) == 0
        self.regions[local] = physical, virtual
        return True

    def begin(self, cpu: Uc, guest: Uc, prefix: int, events: Events) -> None:
        assert self.exchange is None
        self.exchange = call = Exchange(cpu, guest, prefix, self.parent, self.bounds)
        child = call.child
        assert child.task not in self.children
        assert not any(previous.name == child.name for previous in self.children.values())
        for local, frame in child.memory.frames.items():
            physical, virtual = self.regions[local]
            assert word(cpu, physical + 24) == frame and word(cpu, virtual + 24) == local
            assert word(cpu, virtual + 48) == physical and word(cpu, physical + 52) == virtual
        self.children[child.task] = child
        if len(self.children) == 1:
            assert events[-1]["event"] == HANDOFF and events[-1]["child"] == child.task
        else:
            events.append(dict(event="HEALTH next child prepared", parent=self.parent, handler=call.handler,
                               state=word(cpu, child.task + 0x158), **child.fields()))

    def activate(self, cpu: Uc, prefix: int, handle: int, tasks: dict, events: Events) -> None:
        call = self.exchange
        assert call is not None and call.replied
        child = call.child
        assert not child.activated and handle == child.handle and child.task not in tasks
        assert word(cpu, child.task + 0x158) == 0 and word(cpu, child.task + 28) == child.entry
        assert word(cpu, local_slot(cpu, call.namespace, handle) + 16) == child.task
        child.memory.verify(cpu, prefix)
        child.activated = True
        tasks[child.task] = 8
        events.append(dict(event="HEALTH child activated", priority=word(cpu, child.task + 0x90),
                           state=word(cpu, child.task + 0x158), **child.fields()))
        self.exchange = None

    def observe(self, cpu: Uc, guest: Uc, task: int, prefix: int, events: Events, text: bytes) -> None:
        if task not in self.children:
            return
        child = self.children[task]
        assert child.activated and word(cpu, 0x203B5B4C) == task
        child.memory.verify(cpu, prefix)
        if child.entered:
            return
        assert guest.reg_read(UC_ARM_REG_PC) == child.entry

        page = child.entry & ~4095
        offset = page - 0x10000
        descriptor = page_descriptor(cpu, prefix + page)
        assert descriptor & 4095 == 0xAAE and 0 <= offset <= len(text) - 4096
        assert cpu.mem_read(descriptor & ~4095, 4096) == text[offset:offset+4096]
        digest = sha256(text[offset:offset+4096]).hexdigest()
        servicer = child.name == "eh_intf_servicer"
        target, link, size = (0xAFFFC, 0x2A4A0, 40) if servicer else (0x17A52F4, 0x2A594, 104)
        initial = guest.reg_read(UC_ARM_REG_SP)

        def visit(machine: Uc, pc: int, width: int, data: object) -> None:
            sp = machine.reg_read(UC_ARM_REG_SP)
            assert child.stack[0] <= sp <= child.stack[1] and width == 4
            if pc == child.entry:
                assert not child.entered and sp == initial
                child.entered = True
                events.append(dict(event="HEALTH child entered", pc=pc, sp=sp, digest=digest, **child.fields()))
            elif pc == child.entry + 16:
                assert child.entered and sp == initial - size
                saved = child.memory.data(cpu, initial - 12, 12)
                assert struct.unpack_from("<I", saved)[0] == initial
                assert struct.unpack_from("<I", saved, 8)[0] == child.entry + 12
                events.append(dict(event="HEALTH child stack frame", pc=pc, sp=sp, **child.fields()))
            elif not child.called:
                assert child.entered and machine.reg_read(UC_ARM_REG_LR) == link and sp == initial - size
                r0, r1 = machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)
                assert (r1 == sp + 12 if servicer else r0 == 1)
                child.called = True
                events.append(dict(event="HEALTH child first call", pc=pc, lr=link, sp=sp,
                                   r0=r0, r1=r1, **child.fields()))

        for pc in (child.entry, child.entry + 16, target):
            guest.hook_add(UC_HOOK_CODE, visit, begin=pc, end=pc)

    def both_activated(self) -> bool:
        return len(self.children) == 2 and all(c.activated for c in self.children.values())

    def observe_lookup(self, cpu: Uc, guest: Uc, prefix: int, events: Events) -> None:
        def result(machine: Uc, pc: int, size: int, data: object) -> None:
            pointer = machine.reg_read(UC_ARM_REG_R7)
            descriptor = page_descriptor(cpu, prefix + (pointer & ~4095))
            assert pointer == 0x849D0 and descriptor & 4095 == 0xAAE
            assert cpu.mem_read((descriptor & ~4095) + pointer % 4096, 12) == b"GpioService\0"
            events.append(dict(event="HEALTH GPIO lookup result", pc=pc, task=self.parent, pointer=pointer,
                               result=machine.reg_read(UC_ARM_REG_R0)))

        guest.hook_add(UC_HOOK_CODE, result, begin=0x18818BC, end=0x18818BC)

    def gpio_request(self, cpu: Uc, guest: Uc, prefix: int, handle: int, tasks: dict) -> None:
        assert self.both_activated() and all(child.called for child in self.children.values())
        assert self.binding["handle"] == handle and self.binding["response_word"] == 0
        ns = word(cpu, self.parent + 0x78)
        slot = local_slot(cpu, ns, handle)
        assert word(cpu, slot) == handle << 6 | 1 and word(cpu, slot + 16) == ns
        assert slot == self.binding["reference"] and word(cpu, slot + 32) == self.binding["target"]
        client = word(cpu, slot + 32)
        self.server = word(cpu, client + 16)
        assert word(cpu, self.server + 16) == client and word(cpu, self.server) & 63 == 2
        self.backlog = queued(cpu, self.server, tasks, (1, 127, 190))
        self.local = guest.reg_read(UC_ARM_REG_R3)
        self.page = stack_page(cpu, self.parent, prefix, self.local, self.bounds)
        rows = list(struct.iter_unpack("<4I", self.page.data(cpu, self.local, 48)))
        assert rows[0] == (0, 256, 0, 0)
        self.body, self.output = rows[1][1], rows[2][1]
        assert rows[1:] == [(65, self.body, 12, 0), (145, self.output, 515, 0)]
        bottom, top = struct.unpack("<II", cpu.mem_read(self.parent + 0x1EC, 8))
        assert bottom <= self.local and self.local + 48 <= self.output and self.output + 515 <= self.body <= top - 12
        self.page.capture(cpu, prefix, self.body, 12)
        self.page.capture(cpu, prefix, self.output, 515)
        self.packet = self.page.data(cpu, self.body, 12)
        assert self.packet == guest.mem_read(prefix + self.body, 12)
        self.snapshot = self.page.expected(cpu, [])

    def gpio_queued(self, cpu: Uc, tasks: dict, request: int, events: Events) -> None:
        tree = queued(cpu, self.server, tasks, (1, 127, 190))
        assert request not in self.backlog and tree == {**self.backlog, request: self.parent}
        assert word(cpu, request + 36) == self.local
        compare_pages(cpu, self.snapshot)
        peers = [dict(task=t, request=q, partition=tasks[t], priority=word(cpu, q+40)) for q, t in tree.items()]
        events.append(dict(event="HEALTH GPIO request queued", task=self.parent, request=request,
                           handle=self.binding["handle"], server=self.server, descriptor=self.local,
                           input=self.body, output=self.output, capacity=515, payload=self.packet.hex(),
                           head=word(cpu, self.server + 12) & ~63, members=peers))

    def finish(self, smif, network, events: Events, sntp: int, boundary: int) -> None:
        index, = [i for i, r in enumerate(events) if r["event"] == HANDOFF]
        print("HEALTH_INTERFACE", json.dumps(events[index+1:]), flush=True)
        smif.finish(network, events[:index+1], sntp, boundary)
