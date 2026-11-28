"""Observe the stock device-readings initializer after exploratory logging failures."""

import ctypes
import struct
from dataclasses import dataclass, field

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0

from initial_task_services import page_descriptor
from retry_lookup import word


@dataclass
class DeviceReadingsProbe:
    """Follow the original HEALTH entry while modeling failure of two logging lookups."""

    task: int
    prefix: int
    stores: list[tuple[int, int, int]] = field(default_factory=list)
    mapped_pages: list[int] = field(default_factory=list)
    initialization_done: bool = False

    def fail_logging_lookup(self, guest: Uc, local: int, lower: int, upper: int) -> str | None:
        """Model transport status 12 for BLACKBOX and auxiliary MRFYIRAM lookups only."""
        descriptor = self.prefix + local
        kind, payload, length, done = struct.unpack("<4I", guest.mem_read(descriptor, 16))
        if kind != 65 or done or not 0 < length <= 64 or not lower <= payload <= upper - length:
            return None
        packet = bytes(guest.mem_read(self.prefix + payload, length))
        fields = packet.rstrip(b"\0").split(b" ", 2)
        if len(fields) < 2 or fields[0] != b"procure" or fields[1] not in (b"name=BLACKBOX", b"name=MRFYIRAM"):
            return None
        assert packet.endswith(b"\0") and guest.mem_read(descriptor + 16, 16) == bytes(16)
        guest.reg_write(UC_ARM_REG_R0, 12)
        return fields[1][5:].decode("ascii")

    def map_readings(self, cpu: Uc, guest: Uc, region: int, local: int, dram_base: int,
                     dram: ctypes.Array[ctypes.c_char], pages: dict[int, int]) -> None:
        """Expose both writable pages through the native translations backing handle 12."""
        assert word(cpu, region) & 63 == 4 and word(cpu, region + 20) == word(cpu, self.task + 0x78)
        assert local == word(cpu, region + 24) == 0xbd000
        assert word(cpu, region + 28) == local + 4095 and word(cpu, region + 60) == 1
        physical_region = word(cpu, region + 48)
        assert word(cpu, physical_region) & 63 == 4
        for address in (self.prefix + local, self.prefix + local + 4096):
            descriptor = page_descriptor(cpu, address)
            physical = descriptor & ~4095
            assert descriptor & 4095 == 0xff2 and dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
            assert physical == word(cpu, physical_region + 24) + (address - self.prefix - local)
            guest.mem_map_ptr(address, 4096, 3, ctypes.addressof(dram) + physical - dram_base)
            pages[address] = descriptor
            self.mapped_pages.append(physical)

        guest.hook_add(UC_HOOK_MEM_WRITE, self.observe_store, begin=self.prefix + local,
                       end=self.prefix + local + 8191)
        guest.hook_add(UC_HOOK_CODE, self.finish, begin=0x6ed90, end=0x6ed90)

    def observe_store(self, guest: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Record reads-region writes from the stock user instructions."""
        assert value == 0
        self.stores.append((guest.reg_read(UC_ARM_REG_PC), address - self.prefix, size))

    def finish(self, guest: Uc, address: int, size: int, data: object) -> None:
        """Stop immediately after the native initializer clears the second page field."""
        self.initialization_done = True
        guest.emu_stop()
