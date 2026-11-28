"""Trace PJFS using the simulated FYI memory cleared earlier by root."""

import struct
from dataclasses import dataclass, field

from unicorn import Uc

from initial_task_services import page_descriptor
from retry_lookup import word


@dataclass
class FyiRegion:
    """One native physical resource and PJFS's reference and local mapping."""

    handle: int
    physical_record: int
    virtual_record: int
    physical: int
    local: int
    length: int
    reads: list[tuple[int, int, int]] = field(default_factory=list)
    writes: list[tuple[int, int, int]] = field(default_factory=list)

    @classmethod
    def before_mapping(cls, cpu: Uc, reference: int, virtual: int, namespace: int) -> "FyiRegion":
        """Match the returned reference to the physical bounds in the original boot table."""
        table, count = struct.unpack("<2I", cpu.mem_read(0x203b5674, 8))
        assert count > 19
        _, _, lower, upper, name = struct.unpack("<5I", cpu.mem_read(table + 19 * 20, 20))
        assert bytes(cpu.mem_read(name, 9)) == b"MRFYIRAM\0"
        handle, kind = divmod(word(cpu, reference), 64)
        record = word(cpu, reference + 32)
        assert kind == 1 and word(cpu, reference + 16) == namespace
        assert word(cpu, record) & 63 == 4 and word(cpu, record + 24) == lower
        assert word(cpu, record + 28) == upper
        assert (lower, upper) == (0x67ff0000, 0x67ff3fff)
        assert word(cpu, virtual) == (256 << 6) | 1 and word(cpu, virtual + 16) == namespace
        virtual = word(cpu, virtual + 32)
        assert word(cpu, virtual) & 63 == 4
        local, end = struct.unpack("<2I", cpu.mem_read(virtual + 24, 8))
        assert local == 0x5d000 and end - local == upper - lower
        assert word(cpu, virtual + 20) == namespace
        length = upper - lower + 1
        assert cpu.mem_read(lower, length) == bytes(length)
        return cls(handle, record, virtual, lower, local, length)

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

    def verify_contents(self, cpu: Uc, task: int) -> None:
        """Check the task-address text, transient word and complete physical contents."""
        identifier = f"{task:08x}".encode("ascii") + bytes(1)
        assert self.reads == [(4, 1, 0), (4, 1, 0), (4, 4, 0), (0, 4, 0)]
        assert self.writes == [(4, 4, int.from_bytes(identifier[:4], "little")),
                               *((4 + i, 1, value) for i, value in enumerate(identifier)),
                               (0, 4, 1), (0, 4, 0)]
        assert cpu.mem_read(self.physical, self.length) == bytes(4) + identifier + bytes(self.length - 13)
