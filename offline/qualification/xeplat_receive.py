"""Verify native platform requests against the posted receive and endpoint queues."""

import struct
from dataclasses import dataclass, field
from typing import Literal

from unicorn import UC_HOOK_MEM_READ, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from initial_task_services import page_descriptor
from retry_lookup import word

HealthStartupBoundary = Literal["blackbox", "device-readings", "device-mutex", "device-mutex-lookup", "ilo-service"]


@dataclass
class PlatformSend:
    """A platform request and its source page before the kernel sees it."""

    client: int
    request: int
    local: int
    physical: int
    page: bytes
    payload: bytes
    resume: int
    mapped: list[int] = field(default_factory=list)

    @classmethod
    def capture(cls, cpu: Uc, guest: Uc, client: int, prefix: int, local: int) -> "PlatformSend":
        """Check the three descriptor rows and save the exact request payload."""
        base = local & ~4095
        offset = local - base
        lower, upper = struct.unpack("<2I", cpu.mem_read(client + 0x1ec, 8))
        assert lower <= local <= upper - 48 and offset <= 4096 - 48
        pte = page_descriptor(cpu, prefix + base)
        assert pte & 4095 == 0xffe
        snapshot = bytes(guest.mem_read(prefix + base, 4096))
        assert cpu.mem_read(pte & ~4095, 4096) == snapshot
        task_row, data_row, reply_row = struct.iter_unpack("<4I", snapshot[offset:offset + 48])
        assert task_row == (0, 256, 0, 0)
        kind, address, count, done = data_row
        assert (kind, count, done) == (65, 12, 0) and max(base, lower) <= address <= min(base + 4096, upper) - count
        kind, destination, capacity, done = reply_row
        assert (kind, capacity, done) == (145, 40, 0) and lower <= destination <= upper - capacity
        request = word(cpu, client + 0x118)
        assert (word(cpu, request + 32) << 9) & 0xffffffff == client
        return cls(client, request, local, pte & ~4095, snapshot, snapshot[address - base:address - base + count],
                   guest.reg_read(UC_ARM_REG_PC))

    def replay_health_reply(self, cpu: Uc, guest: Uc, prefix: int) -> dict[str, int | str]:
        """Supply the observed response bytes before a send in an exploratory HEALTH run."""
        assert self.payload == struct.pack("<3I", 0, 0x507, 0x3043524d)
        reply = struct.pack("<10I", 0, 0x48000020, 0x1e18008c, 0x00800000, 16, 0, 0, 0, 0, 0)
        row = self.local % 4096 + 32
        kind, destination, capacity, completed = struct.unpack_from("<4I", self.page, row)
        assert (kind, capacity, completed) == (145, len(reply), 0)
        assert destination // 4096 == self.local // 4096 and destination % 4096 <= 4096 - len(reply)
        guest.mem_write(prefix + destination, reply)
        guest.mem_write(prefix + self.local + 44, struct.pack("<I", len(reply)))
        guest.reg_write(UC_ARM_REG_R0, 0)
        expected = bytearray(self.page)
        expected[destination % 4096:destination % 4096 + len(reply)] = reply
        struct.pack_into("<I", expected, row + 12, len(reply))
        assert cpu.mem_read(self.physical, 4096) == expected
        return dict(event="exploratory modeled HEALTH platform reply", task=self.client,
                    resume=guest.reg_read(UC_ARM_REG_PC), destination=destination,
                    request_hex=self.payload.hex(), reply_hex=reply.hex(), status=0)


@dataclass(frozen=True)
class PlatformReplyReceipt:
    """The bytes and destination last verified after a native platform reply."""

    client: int
    local: int
    physical: int
    resume: int
    payload: bytes

    def observe_reads(self, cpu: Uc, guest: Uc, prefix: int, task: int,
                      events: list[dict[str, int | str]]) -> None:
        """Trace native reads of the delivered HEALTH result after the scheduler resumes it."""
        assert task == self.client and guest.reg_read(UC_ARM_REG_PC) == self.resume
        begin = prefix + self.local
        assert page_descriptor(cpu, begin & ~4095) == self.physical | 0xffe
        assert cpu.mem_read(self.physical + self.local % 4096, len(self.payload)) == self.payload

        def observe(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Check that each read observes the bytes the native worker dispatched."""
            offset = address - begin
            assert word(cpu, 0x203b5b4c) == task
            assert 0 <= offset <= len(self.payload) - size and size == 4
            loaded = bytes(machine.mem_read(address, size))
            assert loaded == self.payload[offset:offset + size]
            events.append(dict(event="native HEALTH platform reply word read", task=task,
                               pc=machine.reg_read(UC_ARM_REG_PC), offset=offset, value=loaded.hex()))

        guest.hook_add(UC_HOOK_MEM_READ, observe, begin=begin, end=begin + len(self.payload) - 1)


@dataclass
class PlatformReceive:
    """Track a native receive object and the blocked requests observed at its endpoint."""

    worker: int
    server: int
    request: int
    local: int
    physical: int
    page: bytes
    buffer: int
    waiting: set[int] = field(default_factory=set)
    paired: int = 0
    sends: dict[int, PlatformSend] = field(default_factory=dict)
    last_reply: PlatformReplyReceipt | None = None

    @classmethod
    def capture(cls, cpu: Uc, guest: Uc, worker: int, server: int, request: int,
                prefix: int, local: int) -> "PlatformReceive":
        """Snapshot the posted descriptor and its buffers from the writable firmware mapping."""
        base = local & ~4095
        offset = local - base
        assert offset <= 4096 - 48 and word(cpu, 0x203b5b4c) == worker
        pte = page_descriptor(cpu, prefix + base)
        assert pte & 4095 == 0xffe
        snapshot = bytes(guest.mem_read(prefix + base, 4096))
        assert cpu.mem_read(pte & ~4095, 4096) == snapshot
        kind, buffer, count, done = struct.unpack_from("<4I", snapshot, offset)
        assert (kind, count, done) == (4, 12, 0) and base <= buffer <= base + 4096 - 52
        assert struct.unpack_from("<8I", snapshot, offset + 16) == (20, 0, 0, 0, 148, 0, 0, 0)
        assert (word(cpu, request + 32) << 9) & 0xffffffff == worker
        return cls(worker, server, request, local, pte & ~4095, snapshot, buffer)

    def backing(self, cpu: Uc, address: int, send: PlatformSend, rearming: bool = False) -> int:
        """Validate both native request records before exposing a descriptor page."""
        assert not self.paired and word(cpu, 0x203b5b4c) == (self.worker if rearming else send.client)
        assert cpu.reg_read(UC_ARM_REG_R7) == send.request and cpu.reg_read(UC_ARM_REG_R6) == self.request
        for request, peer, owner, local in (
                (send.request, self.request, send.client, send.local),
                (self.request, send.request, self.worker, self.local)):
            assert word(cpu, request + 40) == peer and word(cpu, request + 36) == local
            assert (word(cpu, request + 32) << 9) & 0xffffffff == owner
        pc = cpu.reg_read(UC_ARM_REG_PC)
        if pc == 0x200a38a0:
            assert not send.mapped and cpu.reg_read(UC_ARM_REG_R9) == address
            local, physical, snapshot = send.local, send.physical, send.page
        else:
            assert pc == 0x200a38a8 and send.mapped == [send.physical]
            assert cpu.reg_read(UC_ARM_REG_R10) == address
            local, physical, snapshot = self.local, self.physical, self.page
        assert address & 0x1ffffff == local and page_descriptor(cpu, address & ~4095) == physical | 0xffe
        assert cpu.mem_read(physical, 4096) == snapshot
        send.mapped.append(physical)
        return physical

    def verify_delivery(self, cpu: Uc, send: PlatformSend) -> None:
        """Verify that the native transfer advanced both cursors and copied the posted payload."""
        assert send.mapped == [send.physical, self.physical] and word(cpu, self.worker + 0x158) == 0
        assert word(cpu, send.request + 40) == self.request and word(cpu, self.request + 40) == send.request
        assert word(cpu, send.request + 36) == send.local + 32
        assert word(cpu, self.request + 36) == self.local + 32
        expected = bytearray(self.page)
        struct.pack_into("<12I", expected, self.local % 4096, 0, 256, 0, 1,
                         17, self.buffer, 12, 12, 148, self.buffer + 12, 0, 0)
        expected[self.buffer % 4096:self.buffer % 4096 + 12] = send.payload
        assert cpu.mem_read(self.physical, 4096) == expected
        self.paired = send.request

    def verify_pending_tree(self, cpu: Uc) -> None:
        """Compare the stock request tree with the set of observed pending submissions."""
        head = word(cpu, self.server + 12) & ~63
        pending = [(head, self.server + 12)] if head else []
        visible = set()
        while pending:
            current, backlink = pending.pop()
            assert current in self.waiting and current not in visible
            assert word(cpu, current + 40) == 127 and word(cpu, current + 60) & ~3 == backlink
            visible.add(current)
            for offset in (52, 56):
                link = word(cpu, current + offset)
                if link:
                    assert link & 63 == 52
                    pending.append((link & ~63, current + 52))
        assert visible == self.waiting

    def complete(self, cpu: Uc, send: PlatformSend) -> dict[str, int | str]:
        """Verify native delivery or the client's membership in the pending request tree."""
        assert word(cpu, send.client + 0x158) == 21 and word(cpu, send.client + 0x118) == 0
        assert word(cpu, send.client + 0x124) == send.request
        assert cpu.mem_read(send.physical, 4096) == send.page
        assert send.request not in self.sends
        self.sends[send.request] = send
        if not self.paired:
            self.verify_delivery(cpu, send)
            event = "xeplat received request"
        else:
            assert not send.mapped and word(cpu, send.request + 36) == send.local
            assert word(cpu, self.request + 40) == self.paired
            self.waiting.add(send.request)
            self.verify_pending_tree(cpu)
            event = "xeplat request queued"
        return dict(event=event, task=send.client, request=send.request, receiver=self.request,
                    payload_hex=send.payload.hex(), queue_depth=len(self.waiting))

    def prepare_rearm(self, cpu: Uc, guest: Uc, prefix: int, local: int) -> None:
        """Snapshot the worker's new descriptor before the stock kernel posts its receive."""
        assert not self.paired
        posted = self.capture(cpu, guest, self.worker, self.server, self.request, prefix, local)
        assert (posted.local, posted.physical, posted.buffer) == (self.local, self.physical, self.buffer)
        self.page = posted.page

    def verify_posted_receive(self, cpu: Uc) -> None:
        """Verify that the original descriptor is posted with no pending or paired sender."""
        assert not self.waiting and not self.paired and not self.sends
        assert word(cpu, self.server + 12) == self.request
        assert word(cpu, self.request + 36) == self.local and word(cpu, self.request + 40) == 127
        assert (word(cpu, self.request + 32) << 9) & 0xffffffff == self.worker
        assert cpu.mem_read(self.physical, 4096) == self.page

    def complete_rearm(self, cpu: Uc) -> dict[str, int | str]:
        """Verify the new receive or the selected client and remaining native queue."""
        if not self.waiting:
            self.verify_posted_receive(cpu)
            return dict(event="xeplat rearmed receive without pending request", task=self.worker,
                        receiver=self.request, descriptor=self.local)
        selected = word(cpu, self.request + 40)
        self.waiting.remove(selected)
        send = self.sends[selected]
        assert word(cpu, send.client + 0x158) == 21 and word(cpu, send.client + 0x124) == selected
        self.verify_delivery(cpu, send)
        self.verify_pending_tree(cpu)
        return dict(event="xeplat rearmed receive selected pending request", task=self.worker, client=send.client,
                    request=selected, receiver=self.request, queue_depth=len(self.waiting))


@dataclass
class PlatformReply:
    """The worker's native reply and the originating client's saved descriptor page."""

    receive: PlatformReceive
    send: PlatformSend
    cursor: int
    destination: int
    source_page: bytes
    expected_client_page: bytearray
    payload: bytes
    aliases_mapped: int = 0

    @classmethod
    def capture(cls, cpu: Uc, guest: Uc, receive: PlatformReceive, prefix: int, cursor: int) -> "PlatformReply":
        """Capture the real reply bytes and calculate the permitted changes to the client page."""
        send = receive.sends[receive.paired]
        assert word(cpu, receive.request + 40) == send.request and word(cpu, send.request + 40) == receive.request
        assert word(cpu, receive.request + 36) == cursor and word(cpu, send.request + 36) == send.local + 32
        assert cursor // 4096 == receive.local // 4096 and cursor % 4096 <= 4096 - 16
        page = bytes(guest.mem_read(prefix + (cursor & ~4095), 4096))
        assert cpu.mem_read(receive.physical, 4096) == page
        kind, source, length, completed = struct.unpack_from("<4I", page, cursor % 4096)
        assert (kind, length, completed) == (145, 40, 0)
        assert source // 4096 == cursor // 4096 and source % 4096 <= 4096 - length
        payload = page[source % 4096:source % 4096 + length]
        assert cpu.mem_read(send.physical, 4096) == send.page
        expected = bytearray(send.page)
        offset = send.local % 4096 + 32
        kind, destination, capacity, completed = struct.unpack_from("<4I", expected, offset)
        assert (kind, capacity, completed) == (145, length, 0)
        assert destination // 4096 == send.local // 4096 and destination % 4096 <= 4096 - capacity
        expected[destination % 4096:destination % 4096 + length] = payload
        struct.pack_into("<I", expected, offset + 12, length)
        return cls(receive, send, cursor, destination, page, expected, payload)

    def backing(self, cpu: Uc, address: int) -> int:
        """Validate both native reply descriptor aliases before exposing their backing pages."""
        receive, send = self.receive, self.send
        assert word(cpu, 0x203b5b4c) == receive.worker
        assert cpu.reg_read(UC_ARM_REG_R7) == receive.request and cpu.reg_read(UC_ARM_REG_R6) == send.request
        for request, peer, owner, local in (
                (receive.request, send.request, receive.worker, self.cursor),
                (send.request, receive.request, send.client, send.local + 32)):
            assert word(cpu, request + 40) == peer and word(cpu, request + 36) == local
            assert (word(cpu, request + 32) << 9) & 0xffffffff == owner
        pc = cpu.reg_read(UC_ARM_REG_PC)
        if pc == 0x200a38a0:
            assert self.aliases_mapped == 0 and cpu.reg_read(UC_ARM_REG_R9) == address
            local, physical, snapshot = self.cursor, receive.physical, self.source_page
        else:
            assert pc == 0x200a38a8 and self.aliases_mapped == 1 and cpu.reg_read(UC_ARM_REG_R10) == address
            local, physical, snapshot = send.local + 32, send.physical, send.page
        assert address & 0x1ffffff == local and page_descriptor(cpu, address & ~4095) == physical | 0xffe
        assert cpu.mem_read(physical, 4096) == snapshot
        self.aliases_mapped += 1
        return physical

    def complete(self, cpu: Uc) -> dict[str, int | str]:
        """Check the native copy, unpairing and resumption state without supplying a reply."""
        receive, send = self.receive, self.send
        assert self.aliases_mapped == 2 and receive.paired == send.request
        assert cpu.mem_read(send.physical, 4096) == self.expected_client_page
        assert word(cpu, send.client + 0x118) == word(cpu, send.client + 0x124) == send.request
        assert word(cpu, send.client + 0x158) == 0 and word(cpu, send.client + 28) == send.resume
        assert word(cpu, receive.request + 40) == word(cpu, send.request + 40) == 0
        assert word(cpu, receive.request + 36) == self.cursor + 16
        assert word(cpu, send.request + 36) == send.local + 48
        del receive.sends[send.request]
        receive.paired = 0
        receive.verify_pending_tree(cpu)
        receive.last_reply = PlatformReplyReceipt(send.client, self.destination, send.physical, send.resume, self.payload)
        return dict(event="xeplat native platform reply copied", task=send.client, worker=receive.worker,
                    request=send.request, receiver=receive.request, reply_hex=self.payload.hex(), resume=send.resume)
