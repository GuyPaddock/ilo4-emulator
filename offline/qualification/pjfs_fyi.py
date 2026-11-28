"""Trace PJFS using the simulated FYI memory cleared earlier by root."""

import struct
from dataclasses import dataclass, field

from unicorn import Uc

from initial_task_services import page_descriptor
from retry_lookup import word


@dataclass
class FyiRegion:
    """A partition-local view of the physical FYI table shared during startup."""

    handle: int
    physical_record: int
    virtual_record: int
    physical: int
    local: int
    length: int
    labels: tuple[bytes, ...] = ()
    reads: list[tuple[int, int, int]] = field(default_factory=list)
    writes: list[tuple[int, int, int]] = field(default_factory=list)

    last_lookup: bytes | None = None
    statuses: tuple[int, ...] = ()

    @staticmethod
    def board_bounds(cpu: Uc) -> tuple[int, int]:
        """Read the shared FYI region bounds from the native board resource table."""
        table, count = struct.unpack("<2I", cpu.mem_read(0x203b5674, 8))
        assert count > 19
        _, _, lower, upper, name = struct.unpack("<5I", cpu.mem_read(table + 19 * 20, 20))
        assert bytes(cpu.mem_read(name, 9)) == b"MRFYIRAM\0"
        assert (lower, upper) == (0x67ff0000, 0x67ff3fff)
        return lower, upper

    @classmethod
    def idle_labels(cls, cpu: Uc) -> tuple[bytes, ...]:
        """Read the existing occupied slots while every status word is clear."""
        entries = cls.table_entries(cpu)
        assert all(status == 0 for _, status in entries)
        return tuple(label for label, _ in entries)

    @classmethod
    def table_entries(cls, cpu: Uc) -> list[tuple[bytes, int]]:
        """Read the native occupied prefix and its status words."""
        lower, upper = cls.board_bounds(cpu)
        contents = bytes(cpu.mem_read(lower, upper - lower + 1))
        entries: list[tuple[bytes, int]] = []
        for status, field in struct.iter_unpack("<I12s", contents):
            label = field.split(b"\0", 1)[0]
            if not label:
                assert status == 0
                break
            entries.append((label, status))
        return entries

    def refresh_entries(self, cpu: Uc) -> None:
        """Observe the slots and status words changed by intervening native tasks."""
        entries = self.table_entries(cpu)
        labels = tuple(label for label, _ in entries)
        assert labels[:len(self.labels)] == self.labels
        self.labels = labels
        self.statuses = tuple(status for _, status in entries)
        self.check_labels(cpu)

    @classmethod
    def before_mapping(cls, cpu: Uc, reference: int, virtual: int, namespace: int,
                       expected_local: int, labels: tuple[bytes, ...] = ()) -> "FyiRegion":
        """Match the returned reference to the physical bounds in the original boot table."""
        lower, upper = cls.board_bounds(cpu)
        handle, kind = divmod(word(cpu, reference), 64)
        record = word(cpu, reference + 32)
        assert kind == 1 and word(cpu, reference + 16) == namespace
        assert word(cpu, record) & 63 == 4 and word(cpu, record + 24) == lower
        assert word(cpu, record + 28) == upper
        assert word(cpu, virtual) == (256 << 6) | 1 and word(cpu, virtual + 16) == namespace
        virtual = word(cpu, virtual + 32)
        assert word(cpu, virtual) & 63 == 4
        local, end = struct.unpack("<2I", cpu.mem_read(virtual + 24, 8))
        assert word(cpu, virtual + 48) == word(cpu, virtual + 60) == 0
        assert local == expected_local and end - local == upper - lower
        assert word(cpu, virtual + 20) == namespace
        length = upper - lower + 1
        region = cls(handle, record, virtual, lower, local, length, labels)
        region.check_labels(cpu)
        return region

    def check_mapping(self, cpu: Uc, prefix: int) -> None:
        """Validate the binding and every installed translation before exposing any bytes."""
        assert word(cpu, self.virtual_record + 48) == self.physical_record
        assert word(cpu, self.virtual_record + 60) == self.length // 4096
        for offset in range(0, self.length, 4096):
            assert page_descriptor(cpu, prefix + self.local + offset) == (self.physical + offset) | 0xff2

    def map_first_page(self, cpu: Uc, guest: Uc, page: int) -> None:
        """Forward observed guest accesses to the same backing accessed by the root kernel."""
        def read(machine: Uc, offset: int, size: int, data: object) -> int:
            value = int.from_bytes(cpu.mem_read(self.physical + offset, size), "little")
            self.reads.append((offset, size, value))
            return value

        def write(machine: Uc, offset: int, size: int, value: int, data: object) -> None:
            self.writes.append((offset, size, value))
            cpu.mem_write(self.physical + offset, value.to_bytes(size, "little"))

        guest.mmio_map(page, 4096, read, None, write, None)

    def check_labels(self, cpu: Uc) -> None:
        """Compare the entire physical table with the labels observed so far."""
        expected = bytearray(self.length)
        assert not self.statuses or len(self.statuses) == len(self.labels)
        for slot, label in enumerate(self.labels):
            start = slot * 16 + 4
            expected[start:start + len(label)] = label
            if self.statuses:
                struct.pack_into("<I", expected, start - 4, self.statuses[slot])
        assert cpu.mem_read(self.physical, self.length) == expected

    def verify_append(self, cpu: Uc, label: bytes, transient: int = 1) -> None:
        """Verify the guest scanned occupied slots and wrote one new FYI entry."""
        start = 16 * len(self.labels) + 4
        reads = [(16 * i + 4, 1, prior[0]) for i, prior in enumerate(self.labels) for _ in range(2)]
        assert self.reads == reads + [(start, 1, 0), (start, 1, 0), (start, 4, 0), (start - 4, 4, 0)]
        assert self.writes == [(start, 4, int.from_bytes(label[:4], "little")),
                               *((start + i, 1, value) for i, value in enumerate(label + bytes(1))),
                               (start - 4, 4, transient), (start - 4, 4, 0)]
        self.labels += (label,)
        if self.statuses:
            self.statuses += (0,)
        self.check_labels(cpu)
        self.reads.clear()
        self.writes.clear()

    def verify_lookup(self, cpu: Uc, first: bytes, *following: bytes) -> None:
        """Check each completed scan, its status access, and the full shared table."""
        names = (b"svcsILO", b"exit", b"backup", b"zlib", b"fum", b"VCom")
        assert 2 <= len(self.labels) - 1 <= len(names) and self.labels[1:] == names[:len(self.labels) - 1]
        self.verify_status_access(cpu, first, *following)

    def verify_status_access(self, cpu: Uc, first: bytes, *following: bytes) -> None:
        """Check native scans and status writes against the supplied table order."""
        reads = []
        writes = []
        statuses = list(self.statuses or (0,) * len(self.labels))
        for label in (first, *following):
            slot = self.labels.index(label)
            start = slot * 16 + 4
            reads.extend((16 * i + 4, 1, prior[0]) for i, prior in enumerate(self.labels[:slot + 1]) for _ in range(2))
            reads.extend((start + i, 1, byte) for i, byte in enumerate(label[1:] + bytes(1), start=1))
            reads.extend([(start, 1, label[0]), (start - 4, 4, statuses[slot])])
            writes.append((start - 4, 4, 0))
            statuses[slot] = 0
        assert self.reads == reads and self.writes == writes
        if self.statuses:
            self.statuses = tuple(statuses)
        self.check_labels(cpu)
        self.reads.clear()
        self.writes.clear()
        self.last_lookup = label
