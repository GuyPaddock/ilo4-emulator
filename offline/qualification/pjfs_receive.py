"""Match a queued client's original descriptors to the PJFS worker's receive."""

import hashlib
import struct
from dataclasses import dataclass

from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from initial_task_services import page_descriptor
from retry_lookup import word


@dataclass(frozen=True)
class ClientSend:
    """Source page captured before the client's service submission."""

    task: int
    request: int
    descriptor: int
    physical: int
    page: bytes
    header: bytes
    resume: int
    capacity: int
    destination: int
    buffers: dict[int, tuple[int, bytes]]

    @classmethod
    def capture(cls, cpu: Uc, guest: Uc, task: int, prefix: int, local: int) -> "ClientSend":
        """Capture the descriptor and first payload from their owner’s mapped stack."""
        offset = local % 4096
        base = local - offset
        pte = page_descriptor(cpu, prefix + base)
        assert pte & 4095 == 0xffe and word(cpu, task + 0x1ec) <= local <= word(cpu, task + 0x1f0) - 96
        page = bytes(guest.mem_read(prefix + base, 4096))
        assert cpu.mem_read(pte & ~4095, 4096) == page
        kind, payload, size, completed = struct.unpack_from("<4I", page, offset)
        assert (kind, size, completed) == (1, 72, 0) and base <= payload <= base + 4096 - size
        kind, destination, count, done = struct.unpack_from("<4I", page, offset + 80)
        assert (kind, done) == (129, 0) and count in (0, 28, 40, 64, 128, 512)
        runtime_commands = {0: (6, 8), 28: (18,), 128: (20,)}
        if count in runtime_commands:
            command, = struct.unpack_from("<I", page, payload - base)
            assert command in runtime_commands[count]
        if count == 0:
            assert destination == 0
        buffers = {}
        for address in range(destination & ~4095, destination + count, 4096):
            entry = page_descriptor(cpu, prefix + address)
            assert entry & 4095 == 0xffe
            physical = entry & ~4095
            buffers[address] = physical, bytes(cpu.mem_read(physical, 4096))
        return cls(task, word(cpu, task + 0x118), local, pte & ~4095, page,
                   page[payload - base:payload - base + size], guest.reg_read(UC_ARM_REG_PC),
                   count, destination, buffers)


@dataclass
class ServiceReceive:
    """The two task-owned pages admitted for one paired receive."""

    client: ClientSend
    worker: int
    request: int
    descriptor: int
    physical: int
    page: bytes
    mapped_source: bool = False
    mapped_receiver: bool = False

    def backing(self, cpu: Uc, address: int) -> int:
        """Resolve only the source or destination operand of the paired native transfer."""
        pc = cpu.reg_read(UC_ARM_REG_PC)
        assert word(cpu, 0x203b5b4c) == self.client.task
        assert cpu.reg_read(UC_ARM_REG_R7) == self.client.request
        assert cpu.reg_read(UC_ARM_REG_R6) == self.request
        for request, peer, owner, local in ((self.request, self.client.request, self.worker, self.descriptor),
                                            (self.client.request, self.request, self.client.task, self.client.descriptor)):
            assert word(cpu, request + 40) == peer and word(cpu, request + 36) == local
            assert (word(cpu, request + 32) << 9) & 0xffffffff == owner
        if pc == 0x200a38a0:
            assert not self.mapped_source and cpu.reg_read(UC_ARM_REG_R9) == address
            physical, local, snapshot = self.client.physical, self.client.descriptor, self.client.page
            self.mapped_source = True
        else:
            assert pc == 0x200a38a8 and self.mapped_source and not self.mapped_receiver
            assert cpu.reg_read(UC_ARM_REG_R10) == address
            physical, local, snapshot = self.physical, self.descriptor, self.page
            self.mapped_receiver = True
        assert address & 0x1ffffff == local and page_descriptor(cpu, address & ~4095) == physical | 0xffe
        assert cpu.mem_read(physical, 4096) == snapshot
        return physical

    def completed(self, cpu: Uc) -> dict[str, int | str]:
        """Verify the received payload and both native cursors at the worker return."""
        assert self.mapped_source and self.mapped_receiver
        assert word(cpu, 0x203b5b4c) == self.worker
        offset = self.descriptor % 4096
        kind, buffer, length, previous = struct.unpack_from("<4I", self.page, offset)
        assert (kind, length, previous) == (1, 72, 0) and buffer // 4096 == self.descriptor // 4096
        contents = cpu.mem_read(self.physical, 4096)
        assert struct.unpack_from("<4I", contents, offset) == (1, buffer, length, length)
        assert contents[buffer % 4096:buffer % 4096 + length] == self.client.header
        assert word(cpu, self.client.request + 36) == self.client.descriptor + 64
        assert word(cpu, self.request + 36) == self.descriptor + 64
        assert word(cpu, self.request + 40) == self.client.request
        return dict(event="PJFS worker received queued header", worker=self.worker, client=self.client.task,
                    receive_request=self.request, send_request=self.client.request, length=length,
                    header_sha256=hashlib.sha256(self.client.header).hexdigest())

@dataclass
class ServiceReply:
    """Snapshots for the worker's two outgoing buffers and the queued client's destinations."""

    receive: ServiceReceive
    worker_page: bytes
    expected: dict[int, bytearray]
    final_length: int
    mapped: int = 0

    @classmethod
    def capture(cls, cpu: Uc, receive: ServiceReceive) -> "ServiceReply":
        """Build expected client pages solely from the submitted descriptors and worker data."""
        client = receive.client
        assert cpu.mem_read(client.physical, 4096) == client.page
        pages = {client.physical: bytearray(client.page)}
        for physical, original in client.buffers.values():
            assert cpu.mem_read(physical, 4096) == original
            pages[physical] = bytearray(original)
        worker = bytes(cpu.mem_read(receive.physical, 4096))
        expected = pages[client.physical]
        for index, size, kind in ((4, 16, 1), (5, client.capacity, 129)):
            offset = client.descriptor % 4096 + index * 16
            source_kind, source, length, completed = struct.unpack_from("<4I", worker, receive.descriptor % 4096 + index * 16)
            dest_kind, dest, capacity, previous = struct.unpack_from("<4I", expected, offset)
            assert (source_kind, completed) == (kind, 0) and 0 <= length <= size
            assert length or size == 0
            if index == 4 or client.capacity == 64:
                assert length == size
            assert (dest_kind, capacity, previous) == (kind, size, 0)
            size = length
            assert source // 4096 == receive.descriptor // 4096 and source % 4096 <= 4096 - size
            if index == 4:
                assert dest // 4096 == client.descriptor // 4096 and dest % 4096 <= 4096 - size
            for position in range(size):
                address = dest + position
                physical = client.physical if index == 4 else client.buffers[address & ~4095][0]
                pages[physical][address % 4096] = worker[source % 4096 + position]
            struct.pack_into("<I", expected, offset + 12, size)
        return cls(receive, worker, pages, length)

    def backing(self, cpu: Uc, address: int) -> int:
        """Verify the descriptor aliases and any additional destination pages before access."""
        receive, client = self.receive, self.receive.client
        pc = cpu.reg_read(UC_ARM_REG_PC)
        if self.mapped < 2:
            assert word(cpu, 0x203b5b4c) == receive.worker
            assert cpu.reg_read(UC_ARM_REG_R7) == receive.request and cpu.reg_read(UC_ARM_REG_R6) == client.request
            assert word(cpu, receive.request + 40) == client.request and word(cpu, client.request + 40) == receive.request
            if self.mapped == 0:
                assert pc == 0x200a38a0 and cpu.reg_read(UC_ARM_REG_R9) == address
                physical, local, prior = receive.physical, receive.descriptor + 64, self.worker_page
            else:
                assert pc == 0x200a38a8 and cpu.reg_read(UC_ARM_REG_R10) == address
                physical, local, prior = client.physical, client.descriptor + 64, client.page
        else:
            assert pc in (0x200b2fec, 0x200b301c, 0x200b3038) and cpu.reg_read(UC_ARM_REG_R0) == address
            assert word(cpu, 0x203b5b4c) == client.task
            local = address & 0x1ffffff
            assert client.destination <= local < client.destination + self.final_length
            physical, prior = client.buffers[local & ~4095]
        assert address & 0x1ffffff == local and page_descriptor(cpu, address & ~4095) == physical | 0xffe
        assert cpu.mem_read(physical, 4096) == prior
        self.mapped += 1
        return physical

    def completed(self, cpu: Uc) -> dict[str, int | str]:
        """Check every client page and the return of its original request object."""
        receive, client = self.receive, self.receive.client
        touched = {client.physical}
        for address, (physical, _) in client.buffers.items():
            if address < client.destination + self.final_length:
                touched.add(physical)
        assert self.mapped == 1 + len(touched)
        for physical, expected in self.expected.items():
            assert cpu.mem_read(physical, 4096) == expected
        assert word(cpu, client.task + 0x118) == client.request and word(cpu, client.task + 28) == client.resume
        assert word(cpu, receive.request + 40) == word(cpu, client.request + 40) == 0
        assert word(cpu, receive.request + 36) == receive.descriptor + 96
        assert word(cpu, client.request + 36) == client.descriptor + 96
        return dict(event="PJFS client reply completed", task=client.task, worker=receive.worker,
                    status=0, first_bytes=16, second_bytes=self.final_length, resume=client.resume)


@dataclass(frozen=True)
class WaitingReceive:
    """The PJFS worker's outstanding receive buffer during the runtime lookups."""

    worker: int
    request: int
    descriptor: int
    physical: int
    page: bytes

    @classmethod
    def capture(cls, cpu: Uc, guest: Uc, worker: int, request: int, descriptor: int, prefix: int) -> "WaitingReceive":
        """Snapshot the receiver's writable buffer when it issues operation 59."""
        page = prefix + (descriptor & ~4095)
        pte = page_descriptor(cpu, page)
        assert pte & 4095 == 0xffe
        assert descriptor == 0x45624 and descriptor % 4096 + 96 <= 4096
        assert word(cpu, 0x203b5b4c) == worker
        snapshot = bytes(guest.mem_read(page, 4096))
        assert cpu.mem_read(pte & ~4095, 4096) == snapshot
        return cls(worker, request, descriptor, pte & ~4095, snapshot)

    def resolve_transfer(self, cpu: Uc, address: int, sender: int, client: int, local: int) -> int:
        """Admit the verified destination at the native paired-descriptor read."""
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200a38a8 and cpu.reg_read(UC_ARM_REG_R10) == address
        assert cpu.reg_read(UC_ARM_REG_R6) == self.request and cpu.reg_read(UC_ARM_REG_R7) == sender
        assert word(cpu, 0x203b5b4c) == client and word(cpu, sender + 36) == local
        for request, owner, peer in ((sender, client, self.request), (self.request, self.worker, sender)):
            assert (word(cpu, request + 32) << 9) & 0xffffffff == owner
            assert word(cpu, request + 40) == peer
        assert address & 0x1ffffff == self.descriptor == word(cpu, self.request + 36)
        assert page_descriptor(cpu, address & ~4095) == self.physical | 0xffe
        assert cpu.mem_read(self.physical, 4096) == self.page
        return self.physical

    def check_single_queued_client(self, cpu: Uc, endpoint: int, client: ClientSend) -> int:
        """Check a sole queued sender while the worker still owns its previous pair."""
        server = word(cpu, endpoint + 16)
        assert word(cpu, server + 16) == endpoint
        paired = word(cpu, self.request + 40)
        assert paired != client.request and word(cpu, paired + 40) == self.request
        assert word(cpu, client.task + 0x158) == 21 and word(cpu, client.task + 0x124) == client.request
        assert word(cpu, client.request + 36) == client.descriptor and word(cpu, client.request + 40) == 127
        assert word(cpu, server + 12) & ~63 == client.request
        assert word(cpu, client.request + 60) & ~3 == server + 12
        assert cpu.mem_read(client.request + 52, 8) == bytes(8)
        assert cpu.mem_read(client.physical, 4096) == client.page
        return paired

    def check_delivery(self, cpu: Uc, header: bytes, path: bytes, sender: int, local: int) -> None:
        """Compare the completed receiver page with the sender's header and path."""
        expected = bytearray(self.page)
        for index, (kind, capacity, payload) in enumerate(((1, 72, header), (17, 512, path))):
            offset = self.descriptor % 4096 + index * 16
            code, address, length, done = struct.unpack_from("<4I", expected, offset)
            assert (code, length, done) == (kind, capacity, 0) and len(payload) <= capacity
            assert address // 4096 == self.descriptor // 4096 and address % 4096 + capacity <= 4096
            struct.pack_into("<I", expected, offset + 12, len(payload))
            expected[address % 4096:address % 4096 + len(payload)] = payload
        assert cpu.mem_read(self.physical, 4096) == expected
        assert word(cpu, self.request + 36) == self.descriptor + 64 and word(cpu, sender + 36) == local + 64
        assert word(cpu, self.request + 40) == sender
