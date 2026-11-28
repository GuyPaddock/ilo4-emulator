"""Check client endpoint transfers on the delayed PJFS registration schedule."""

import struct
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


@dataclass(frozen=True)
class LookupPage:
    """The sender's observed page before the supervisor accepts its lookup."""

    task: int
    descriptor: int
    physical: int
    contents: bytes
    nested: int
    resume: int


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
        assert (kind, length, unused) == (65, 57, 0)
        assert base <= payload <= base + 4096 - length
        name = payload - base + 13
        assert contents[name:name + 20] == b"PJFSClientConnection"
        assert contents[offset + 16:offset + 32] == bytes(16)
        kind, nested, length, unused = struct.unpack_from("<4I", contents, offset + 32)
        assert (kind, length, unused) == (5, 0, 0) and base <= nested <= base + 4080
        assert struct.unpack_from("<4I", contents, nested - base) == (130, 0, 0, 0)
        request = word(cpu, task + 0x118)
        assert request and request not in self.requests
        self.requests[request] = LookupPage(task, local, physical, contents, nested, resume)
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
        page = self.requests[request]
        manager = (word(cpu, peer + 32) << 9) & 0xffffffff
        assert bytes(cpu.mem_read(word(cpu, manager + 0xc4), word(cpu, manager + 0xc8))) == b"ResourceManager"
        assert word(cpu, 0x203b5b4c) == (page.task if sending else manager)
        assert (word(cpu, request + 32) << 9) & 0xffffffff == page.task
        assert address == cpu.reg_read(UC_ARM_REG_R9 if sending else UC_ARM_REG_R10)
        assert address & 0x1ffffff == word(cpu, request + 36) == page.descriptor + (0 if sending else 16)
        assert page_descriptor(cpu, address & ~4095) == page.physical | 0xffe
        assert cpu.mem_read(page.physical, 4096) == page.contents
        return page.physical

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
