"""Check client endpoint transfers on the delayed PJFS registration schedule."""

import struct
from collections.abc import Iterator
from typing import TYPE_CHECKING
from dataclasses import dataclass, field

from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from initial_task_services import page_descriptor

if TYPE_CHECKING:
    from pjfs_receive import ClientSend


def word(cpu: Uc, address: int) -> int:
    """Read one native little-endian word."""
    return int.from_bytes(cpu.mem_read(address, 4), "little")


def local_slot(cpu: Uc, namespace: int, handle: int) -> int:
    """Resolve a handle using the firmware's inline or paged object table."""
    total, inline, count, directory = struct.unpack("<4I", cpu.mem_read(namespace + 0x38, 16))
    assert 0 < handle <= total
    if handle <= count:
        return inline + (handle - 1) * 64
    leaf, slot = divmod(handle - count - 1, 64)
    return word(cpu, directory + leaf * 4) + slot * 64


def namespace_slots(cpu: Uc, namespace: int) -> Iterator[tuple[int, int]]:
    """Yield handles and records from the populated pages of an object table."""
    total, inline, count, directory = struct.unpack("<4I", cpu.mem_read(namespace + 0x38, 16))
    assert 0 < count <= total
    for handle in range(1, count + 1):
        yield handle, inline + (handle - 1) * 64
    for leaf, first in enumerate(range(count + 1, total + 1, 64)):
        base = word(cpu, directory + leaf * 4)
        if base:
            for offset in range(min(64, total - first + 1)):
                yield first + offset, base + offset * 64


@dataclass(frozen=True)
class LookupPage:
    """The sender's observed page before the supervisor accepts its lookup."""

    task: int
    descriptor: int
    physical: int
    contents: bytes
    nested: int
    resume: int
    submitted_address: int


@dataclass
class RetryLookups:
    """Associate native requests with the pages supplied by their owners."""

    health: int
    endpoint: int
    requests: dict[int, LookupPage] = field(default_factory=dict)
    health_slot: int = 0
    health_handle: int = 0
    client_sends: list["ClientSend"] = field(default_factory=list)
    installation_pc: int = 0
    has_preceding_lookup: bool = False
    preceding_requests: dict[int, LookupPage] = field(default_factory=dict)
    preceding_aliases: dict[int, int] = field(default_factory=dict)

    def capture(self, cpu: Uc, guest: Uc, task: int, prefix: int, local: int, resume: int) -> None:
        """Save the untouched lookup and its nested receive row before the send."""
        base = local & ~4095
        offset = local - base
        assert word(cpu, task + 0x1ec) <= local and local + 48 <= word(cpu, task + 0x1f0)
        descriptor = page_descriptor(cpu, prefix + base)
        assert descriptor & 4095 == 0xffe
        physical = descriptor & ~4095
        contents = bytes(guest.mem_read(prefix + base, 4096))
        assert cpu.mem_read(physical, 4096) == contents
        kind, payload, length, unused = struct.unpack_from("<4I", contents, offset)
        assert kind == 65 and 0 < length <= 64 and unused == 0
        assert base <= payload <= base + 4096 - length
        packet = contents[payload - base:payload - base + length]
        request = word(cpu, task + 0x118)
        assert request and request not in self.requests and request not in self.preceding_requests
        assert contents[offset + 16:offset + 32] == bytes(16)
        if self.has_preceding_lookup and packet.startswith(b"procure name=__fds_vrd.elf "):
            assert length == 46 and packet.endswith(b"\0")
            self.preceding_requests[request] = LookupPage(task, local, physical, contents, 0, resume, prefix + local)
            return
        assert length == 57 and packet.startswith(b"procure name=PJFSClientConnection ")
        kind, nested, length, unused = struct.unpack_from("<4I", contents, offset + 32)
        assert (kind, length, unused) == (5, 0, 0) and base <= nested <= base + 4080
        assert struct.unpack_from("<4I", contents, nested - base) == (130, 0, 0, 0)
        self.requests[request] = LookupPage(task, local, physical, contents, nested, resume, prefix + local)
        if task == self.health:
            namespace = word(cpu, task + 0x78)
            self.health_slot = word(cpu, namespace + 0x34)
            header = word(cpu, self.health_slot)
            assert header & 63 == 0 and local_slot(cpu, namespace, header >> 6) == self.health_slot

    def checked_backing(self, cpu: Uc, address: int) -> int:
        """Admit a kernel stack alias only at a paired lookup transfer."""
        pc = cpu.reg_read(UC_ARM_REG_PC)
        assert pc in (0x200a38a0, 0x200a38a8)
        sending = pc == 0x200a38a0
        receiver, sender = cpu.reg_read(UC_ARM_REG_R6), cpu.reg_read(UC_ARM_REG_R7)
        assert word(cpu, receiver + 40) == sender and word(cpu, sender + 40) == receiver
        request, peer = (sender, receiver) if sending else (receiver, sender)
        is_preceding = request in self.preceding_requests
        page = self.preceding_requests[request] if is_preceding else self.requests[request]
        manager = (word(cpu, peer + 32) << 9) & 0xffffffff
        assert bytes(cpu.mem_read(word(cpu, manager + 0xc4), word(cpu, manager + 0xc8))) == b"ResourceManager"
        active = word(cpu, 0x203b5b4c)
        if is_preceding and sending:
            assert active == manager and request not in self.preceding_aliases
            self.preceding_aliases[request] = address
        else:
            assert active == (page.task if sending else manager)
        assert (word(cpu, request + 32) << 9) & 0xffffffff == page.task
        assert address == cpu.reg_read(UC_ARM_REG_R9 if sending else UC_ARM_REG_R10)
        assert address & 0x1ffffff == word(cpu, request + 36) == page.descriptor + (0 if sending else 16)
        assert page_descriptor(cpu, address & ~4095) == page.physical | 0xffe
        assert cpu.mem_read(page.physical, 4096) == page.contents
        return page.physical

    def check_preceding_reply(self, cpu: Uc) -> dict[str, int | str]:
        """Verify the native unavailable reply before discarding the retained lookup page."""
        (request, page), = self.preceding_requests.items()
        assert word(cpu, request + 40) == 0 and word(cpu, request + 36) == page.descriptor + 32
        result = bytearray(page.contents)
        struct.pack_into("<4I", result, page.descriptor % 4096 + 16, 0, 138, 1024, 1)
        assert cpu.mem_read(page.physical, 4096) == result
        alias = self.preceding_aliases.pop(request)
        del self.preceding_requests[request]
        return dict(event="preceding resource lookup completed", name="__fds_vrd.elf", task=page.task,
                    request=request, submitted_address=page.submitted_address, kernel_alias=alias,
                    physical=page.physical, response_word=138)

    def observe_install(self, cpu: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Observe the native store of the published endpoint into HEALTH's reference."""
        assert address == self.health_slot + 32 and size == 4 and value == self.endpoint
        assert word(cpu, 0x203b5b4c) == self.health
        assert word(cpu, self.health_slot) & 63 == 1
        assert not self.installation_pc
        self.installation_pc = cpu.reg_read(UC_ARM_REG_PC)

    def check_reply(self, cpu: Uc, task: int) -> int:
        """Compare the complete page and resolve the received reference in its owner."""
        request = word(cpu, task + 0x118)
        page = self.requests.pop(request)
        assert page.task == task and word(cpu, task + 28) == page.resume
        assert word(cpu, request + 40) == 0 and word(cpu, request + 36) == page.nested + 16
        nested = page.nested % 4096
        handle = word(cpu, page.physical + nested + 4)
        namespace = word(cpu, task + 0x78)
        record = local_slot(cpu, namespace, handle)
        assert word(cpu, record) == (handle << 6) | 1
        assert word(cpu, record + 16) == namespace and word(cpu, record + 32) == self.endpoint
        expected = bytearray(page.contents)
        struct.pack_into("<4I", expected, page.descriptor % 4096 + 16, 0, 0, 1024, 1)
        struct.pack_into("<4I", expected, nested, 130, handle, 0, 1)
        assert cpu.mem_read(page.physical, 4096) == expected
        if task == self.health:
            assert self.installation_pc and record == self.health_slot
            self.health_handle = handle
        return handle
