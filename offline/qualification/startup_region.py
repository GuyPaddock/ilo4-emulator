"""Verify one application-owned RAM mapping from native construction to the first store."""

import struct
from dataclasses import dataclass

from unicorn import Uc


@dataclass(frozen=True)
class StartupRegion:
    """Native region objects, their address-space owner and the pre-map coarse table."""

    owner: int
    source: int
    destination: int
    page: int
    physical: int
    table: int
    prior: bytes

    @classmethod
    def before_map(cls, cpu: Uc, owner: int, source: int, destination: int, prefix: int,
                   handles: tuple[int, int] = (48, 49), local_base: int = 0x1000) -> "StartupRegion":
        """Match the two one-page object ranges and locate the untranslated destination."""
        def bounds(record: int, handle: int) -> int:
            words = struct.unpack("<16I", cpu.mem_read(record, 64))
            assert words[0] == (handle << 6) | 4 and words[5] == owner
            lower, upper = words[6:8]
            assert lower & 4095 == 0 and upper == lower + 4095
            return lower

        physical = bounds(source, handles[0])
        local = bounds(destination, handles[1])
        assert local == local_base
        page = prefix + local
        first, = struct.unpack("<I", cpu.mem_read(0xa0004000 + (page >> 20) * 4, 4))
        assert first & 3 == 1
        table = first & ~1023
        prior = bytes(cpu.mem_read(table, 1024))
        assert struct.unpack_from("<I", prior, ((page >> 12) & 255) * 4) == (0,)
        return cls(owner, source, destination, page, physical, table, prior)

    def verify_mapping(self, cpu: Uc) -> None:
        """Check the reciprocal binding, physical extent and complete native coarse table."""
        physical = struct.unpack("<16I", cpu.mem_read(self.source, 64))
        virtual = struct.unpack("<16I", cpu.mem_read(self.destination, 64))
        assert physical[5] == virtual[5] == self.owner
        assert physical[6:8] == (self.physical, self.physical + 4095)
        assert virtual[6:8] == (self.page & 0x1ffffff, (self.page & 0x1ffffff) + 4095)
        assert physical[13] == self.destination and virtual[12] == self.source and virtual[15] == 1
        expected = bytearray(self.prior)
        struct.pack_into("<I", expected, ((self.page >> 12) & 255) * 4, self.physical | 0xff2)
        assert cpu.mem_read(self.table, 1024) == expected


@dataclass(frozen=True)
class SenderPacket:
    """Two-page IPC source observed before the caller enters the supervisor."""

    descriptor_address: int
    descriptor: bytes
    payload_address: int
    payload: bytes

    @classmethod
    def capture(cls, guest: Uc, prefix: int, local: int, stack: tuple[int, int], length: int) -> "SenderPacket":
        """Capture the issued descriptor and the bounded stack buffer it names."""
        descriptor = bytes(guest.mem_read(prefix + local, 16))
        kind, pointer, count, reserved = struct.unpack("<4I", descriptor)
        assert (kind, count, reserved) == (1, length, 0)
        assert stack[0] <= pointer <= stack[1] - length
        assert local // 4096 != pointer // 4096
        return cls(prefix + local, descriptor, prefix + pointer, bytes(guest.mem_read(prefix + pointer, length)))
