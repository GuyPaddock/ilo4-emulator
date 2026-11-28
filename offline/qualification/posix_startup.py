"""Check the first PosixServer startup handshake on the synthetic PJFS schedule."""

import struct
from dataclasses import dataclass

from unicorn import Uc

from retry_lookup import local_slot, word


@dataclass
class PosixStartup:
    """Keep the parent's semaphore and request identities across native dispatches."""

    parent: int
    worker: int
    child: int = 0
    semaphore: int = 0
    request: int = 0
    original: bytes = b""

    def before_wait(self, cpu: Uc, events: list[dict[str, int | str]], handle: int) -> None:
        """Resolve both objects from the native allocation and activation results."""
        namespace = word(cpu, self.parent + 0x78)
        allocations = [e for e in events if e.get("operation") == 85 and e.get("r3") == handle]
        assert len(allocations) == 1 and allocations[0]["status"] == 0
        created, = [e for e in events if e.get("operation") == 24 and e.get("status") == 0]
        child_handle = int(created["r3"])
        assert any(e.get("operation") == 54 and e.get("handle") == child_handle and e.get("status") == 0 for e in events)
        slot = local_slot(cpu, namespace, child_handle)
        assert word(cpu, slot) == child_handle << 6 | 6
        self.child = word(cpu, slot + 16)
        assert word(cpu, self.child + 0x78) == namespace
        assert bytes(cpu.mem_read(word(cpu, self.child + 0xc4), word(cpu, self.child + 0xc8))) == b"PosixServer"
        assert word(cpu, self.child + 0x90) == 128
        self.semaphore = local_slot(cpu, namespace, handle)
        self.original = bytes(cpu.mem_read(self.semaphore, 64))
        assert struct.unpack("<16I", self.original) == (handle << 6 | 9, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        self.request = word(cpu, self.parent + 0x118)
        assert self.request and (word(cpu, self.request + 32) << 9) & 0xffffffff == self.parent

    def check_waiter(self, cpu: Uc, handle: int) -> None:
        """Check the full queued object from the child's namespace while the parent waits."""
        assert local_slot(cpu, word(cpu, self.child + 0x78), handle) == self.semaphore
        expected = bytearray(self.original)
        struct.pack_into("<I", expected, 12, self.request)
        struct.pack_into("<I", expected, 28, 0xffffffff)
        assert cpu.mem_read(self.semaphore, 64) == expected
        assert word(cpu, self.parent + 0x124) == self.request and word(cpu, self.parent + 0x118) == 0
        assert word(cpu, self.parent + 0x158) == 21

    def check_release(self, cpu: Uc) -> None:
        """Verify restoration of the semaphore and the request to its runnable owner."""
        assert cpu.mem_read(self.semaphore, 64) == self.original
        assert word(cpu, self.parent + 0x158) == 0 and word(cpu, self.parent + 0x118) == self.request
