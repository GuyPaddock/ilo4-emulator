"""Isolated HEALTH platform reader with a synthetic UEFI result and in-memory records."""

from dataclasses import dataclass
import struct

from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from platform_rpc import ARGUMENTS, PlatformRpc
from retry_lookup import word


@dataclass
class PlatformReader:
    """Serve just the observed request sequence. The address is a fixture-relative token."""

    rpc: PlatformRpc
    records: bytes
    missing: bool = False
    fail_at: int | None = None
    flags: int = 0
    queries: int = 0
    consumed: int = 0
    failed: bool = False
    origin: int = 0x20000

    def request(self, guest: Uc, pc: int, width: int, data: object) -> None:
        """Model transport only for the three bounded, read-only application requests."""
        assert pc == 0x188223C and not self.failed
        name, source, size, dest = (guest.reg_read(r) for r in ARGUMENTS)
        space = word(guest, guest.reg_read(UC_ARM_REG_SP))
        site = guest.reg_read(UC_ARM_REG_LR)
        if site == 0x7FAA8:
            assert guest.mem_read(name, 11) == b"iLOService\0" and size == space == 268
            assert self.flags < 8 and self.queries == self.flags // 4
            packet = bytes(guest.mem_read(source, size))
            assert struct.unpack_from("<II", packet) == (7, 32 + self.flags % 4)
            _, _, reply = self.rpc.exchange(packet, False)
            guest.mem_write(dest, reply)
            self.flags += 1
        elif site in (0x99F28, 0x99FF8):
            assert guest.mem_read(name, 9) == b"uefi_api\0" and (size, space) == (292, 152)
            self.queries += 1
            assert word(guest, source) == self.queries and self.flags == 4 * self.queries
            if site == 0x99F28:
                assert self.queries == 1
                guest.mem_write(dest, bytes(4))
            else:
                assert self.queries == 2 and word(guest, source + 4) == 2
                assert guest.mem_read(source + 8, 16) == guest.mem_read(0xC2818 + 60, 16)
                assert guest.mem_read(source + 24, 16) == guest.mem_read(0xC2818 + 44, 16)
                assert struct.unpack("<II", guest.mem_read(source + 40, 8)) == (2, 100)
                self.failed = self.missing
                reply = struct.pack("<I", 3) if self.missing else struct.pack("<IIIB", 0, self.origin, len(self.records), 0)
                guest.mem_write(dest, reply)
        else:
            assert site == 0x9BABC and guest.mem_read(name, 11) == b"SpiService\0"
            assert (size, space, self.queries) == (276, 1032, 2)
            request = guest.mem_read(source, size)
            assert request[9:12] == b"\x01\x0b\x01" and request[272:274] == b"\xee\0"
            position, length = struct.unpack_from("<II", request)
            assert position == self.origin + self.consumed
            assert 0 < length == min(64, len(self.records) - self.consumed)
            self.failed = self.consumed == self.fail_at
            if self.failed:
                guest.mem_write(dest + 4, b"\x01")
            else:
                chunk = self.records[self.consumed:self.consumed + length]
                guest.mem_write(dest + 4, b"\0" + chunk)
                self.consumed += length
        # Explicit modeled transport success, independent of the reply's service status.
        guest.reg_write(UC_ARM_REG_R0, 0)
        guest.reg_write(UC_ARM_REG_PC, site)
