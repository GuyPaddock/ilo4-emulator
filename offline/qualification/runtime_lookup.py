"""Verify runtime service replies against each caller's saved stack descriptors."""

import struct
from dataclasses import dataclass

from unicorn import Uc

from retry_lookup import local_slot, word


CLIENT_SERVICE = "__ghs_TCPIPClientConnection"
PHYSICAL_RESOURCES = {"MRFYIRAM": (19, 0x67ff0000, 0x67ff3fff), "MR800F0": (30, 0x800f0000, 0x800f0fff),
                      "MRD1000": (122, 0xd1000000, 0xd1000fff), "MRC0000": (88, 0xc0000000, 0xc0000fff),
                      "MR80000": (25, 0x80000000, 0x80000fff),
                      "MR80200": (36, 0x80200000, 0x80200fff)}
ARGUMENT_CLIENTS = {8: "health", 9: "i2c", 10: "backup", 13: "fss", 16: "vsp", 22: "romchf", 38: "discovery_svcs"}


@dataclass
class RuntimeLookup:
    """A submitted request and its untouched physical stack page."""

    name: str
    descriptor: int
    physical: int
    expected: bytearray
    free_handles: tuple[int, ...]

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
        assert packet.endswith(bytes(1))
        verb, arguments = packet[:-1].split(b" ", 1)
        field = arguments.split(b" ", 1)[0]
        assert verb == b"procure" and field.startswith(b"name=")
        name = field[5:].decode("ascii")
        allowed = {CLIENT_SERVICE}
        if partition in ARGUMENT_CLIENTS:
            allowed.update(f"__{part}_{ARGUMENT_CLIENTS[partition]}.elf" for part in ("args", "env", "fds"))
        if partition in (10, 13, 16, 22, 38):
            allowed.add("MRFYIRAM")
        if partition in (12, 13, 16, 22):
            allowed.add("iLOEvents")
        if partition == 22:
            allowed.update(("MR80200", "MRC0000", "debug_fyi", "__ghs_VFSClientConnection"))
        if partition == 8:
            allowed.update(("MR80000", "MRD1000", "MR80200", "MRC0000", "xeplat_service"))
        if partition == 9:
            allowed.update(("MR800F0", "MRC0000", "MR80000", "MR80200"))
        if partition in (4, 9, 14, 38):
            allowed.add("xeplat_service")
        if partition == 18:
            allowed.add("uefi_api")
        assert name in allowed and page[offset + 16:offset + 32] == bytes(16)
        free_handles = ()
        if name in PHYSICAL_RESOURCES:
            namespace = word(cpu, task + 0x78)
            candidates = range(68, 72) if partition == 8 else range(49, 54)
            free_handles = tuple(handle for handle in candidates
                                if word(cpu, local_slot(cpu, namespace, handle)) == handle << 6)
            assert free_handles
        return cls(name, local, physical, page, free_handles)

    def complete(self, cpu: Uc, task: int, request: int, partition: int) -> dict[str, int | str]:
        """Check the whole page, request ownership, cursor and any returned object binding."""
        assert word(cpu, task + 0x118) == request and word(cpu, request + 40) == 0
        offset = self.descriptor % 4096
        cursor = self.descriptor + 32
        status = 138
        if self.name in PHYSICAL_RESOURCES:
            status = 0
            kind, nested, length, done = struct.unpack_from("<4I", self.expected, offset + 32)
            assert (kind, length, done) == (5, 0, 0) and nested // 4096 == self.descriptor // 4096
            assert struct.unpack_from("<4I", self.expected, nested % 4096) == (130, 0, 0, 0)
            namespace = word(cpu, task + 0x78)
            index, lower, upper = PHYSICAL_RESOURCES[self.name]
            handle = word(cpu, self.physical + nested % 4096 + 4)
            assert handle in self.free_handles
            slot = local_slot(cpu, namespace, handle)
            assert word(cpu, slot) == handle << 6 | 1 and word(cpu, slot + 16) == namespace
            target = word(cpu, slot + 32)
            assert word(cpu, target) & 63 == 4
            table, count = struct.unpack("<2I", cpu.mem_read(0x203b5674, 8))
            assert index < count
            row = struct.unpack("<5I", cpu.mem_read(table + 20 * index, 20))
            encoded_name = self.name.encode("ascii") + bytes(1)
            assert cpu.mem_read(row[4], len(encoded_name)) == encoded_name
            assert row[2:4] == struct.unpack("<2I", cpu.mem_read(target + 24, 8)) == (lower, upper)
            struct.pack_into("<4I", self.expected, nested % 4096, 130, handle, 0, 1)
            cursor = nested + 16
        struct.pack_into("<4I", self.expected, offset + 16, 0, status, 1024, 1)
        assert word(cpu, request + 36) == cursor and cpu.mem_read(self.physical, 4096) == self.expected
        return dict(event="runtime resource lookup reply", task=task, partition=partition,
                    name=self.name, descriptor=self.descriptor, response_word=status)
