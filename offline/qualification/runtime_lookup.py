"""Verify runtime service replies against each caller's saved stack descriptors."""

import struct
from dataclasses import dataclass

from unicorn import Uc

from retry_lookup import local_slot, word


CLIENT_SERVICE = "__ghs_TCPIPClientConnection"
ARGUMENT_CLIENTS = {9: "i2c", 10: "backup", 13: "fss", 22: "romchf", 38: "discovery_svcs"}


@dataclass
class RuntimeLookup:
    """A submitted request and its untouched physical stack page."""

    name: str
    descriptor: int
    physical: int
    expected: bytearray

    @classmethod
    def capture(cls, cpu: Uc, guest: Uc, task: int, prefix: int, local: int, physical: int,
                partition: int) -> "RuntimeLookup":
        """Identify a bounded resource name and verify the caller's reply buffer before submission."""
        bottom, top = struct.unpack("<2I", cpu.mem_read(task + 0x1ec, 8))
        assert bottom <= local <= top - 48
        offset = local % 4096
        page = bytearray(guest.mem_read(prefix + local - offset, 4096))
        assert cpu.mem_read(physical, 4096) == page
        kind, payload, length, done = struct.unpack_from("<4I", page, offset)
        assert (kind, done) == (65, 0) and 0 < length <= 64 and bottom <= payload <= top - length
        packet = bytes(guest.mem_read(prefix + payload, length))
        verb, field, _ = packet.split(b" ", 2)
        assert verb == b"procure" and field.startswith(b"name=")
        name = field[5:].decode("ascii")
        allowed = {CLIENT_SERVICE}
        if partition in ARGUMENT_CLIENTS:
            allowed.update(f"__{part}_{ARGUMENT_CLIENTS[partition]}.elf" for part in ("args", "env", "fds"))
        if partition == 38:
            allowed.add("MRFYIRAM")
        assert name in allowed and page[offset + 16:offset + 32] == bytes(16)
        if name == "MRFYIRAM":
            namespace = word(cpu, task + 0x78)
            assert word(cpu, local_slot(cpu, namespace, 49)) == 49 << 6
        return cls(name, local, physical, page)

    def complete(self, cpu: Uc, task: int, request: int, partition: int) -> dict[str, int | str]:
        """Check the whole page, request ownership, cursor and any returned object binding."""
        assert word(cpu, task + 0x118) == request and word(cpu, request + 40) == 0
        offset = self.descriptor % 4096
        cursor = self.descriptor + 32
        status = 138
        if self.name == "MRFYIRAM":
            status = 0
            kind, nested, length, done = struct.unpack_from("<4I", self.expected, offset + 32)
            assert (kind, length, done) == (5, 0, 0) and nested // 4096 == self.descriptor // 4096
            assert struct.unpack_from("<4I", self.expected, nested % 4096) == (130, 0, 0, 0)
            namespace = word(cpu, task + 0x78)
            slot = local_slot(cpu, namespace, 49)
            assert word(cpu, slot) == 49 << 6 | 1 and word(cpu, slot + 16) == namespace
            target = word(cpu, slot + 32)
            assert word(cpu, target) & 63 == 4
            assert struct.unpack("<2I", cpu.mem_read(target + 24, 8)) == (0x67ff0000, 0x67ff3fff)
            struct.pack_into("<4I", self.expected, nested % 4096, 130, 49, 0, 1)
            cursor = nested + 16
        struct.pack_into("<4I", self.expected, offset + 16, 0, status, 1024, 1)
        assert word(cpu, request + 36) == cursor and cpu.mem_read(self.physical, 4096) == self.expected
        return dict(event="runtime resource lookup reply", task=task, partition=partition,
                    name=self.name, descriptor=self.descriptor, response_word=status)
