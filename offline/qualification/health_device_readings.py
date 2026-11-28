"""Observe the stock device-readings initializer after exploratory logging failures."""

import ctypes
import struct
from dataclasses import dataclass, field

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from initial_task_services import page_descriptor, publish_current_request
from retry_lookup import local_slot, word
from startup_region import SenderPacket

READINGS_MUTEX = "health_device_readings_mutex_sem"
READINGS_BMC_SEMAPHORE = "health_device_readings_bmc_vas_sem"
HEALTH_ILO_SERVICE = "iLOService"


def resume_mutex_registrant(cpu: Uc, task: int, prefix: int) -> dict[str, int | str]:
    """Restore the runnable caller in an exploratory model of dispatch and transport."""
    assert word(cpu, 0x203b5b4c) != task and word(cpu, task + 0x158) == 0
    previous_space = word(cpu, 0x203b5b50)
    space = word(cpu, task + 0x78)
    assert previous_space == word(cpu, word(cpu, 0x203b5b4c) + 0x78) and space != previous_space
    lr, sp, entry = struct.unpack("<3I", cpu.mem_read(task + 20, 12))
    assert entry == 0x1780a28 and page_descriptor(cpu, prefix + 0x10000) & 4095 == 0xaae

    cpu.mem_write(0x203b5b4c, struct.pack("<I", task))
    cpu.reg_write(UC_ARM_REG_CPSR, 0x1f)
    cpu.cpr_write(15, 0, 13, 0, 0, 0, False, 0)
    publish_current_request(cpu, task)
    scheduler_sp, scheduler_lr = struct.unpack("<II", cpu.mem_read(0x200c2eb8, 8))
    cpu.reg_write(UC_ARM_REG_SP, scheduler_sp)
    cpu.reg_write(UC_ARM_REG_LR, scheduler_lr)
    cpu.reg_write(UC_ARM_REG_R0, task)
    cpu.emu_start(0x200b0a0c, entry, count=2048)
    assert (cpu.reg_read(UC_ARM_REG_PC), cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_LR)) == (entry, sp, lr)
    assert cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 16
    saved_r0 = cpu.reg_read(UC_ARM_REG_R0)
    assert saved_r0 == word(cpu, task) == 49

    cpu.cpr_write(15, 0, 13, 0, 0, 0, False, prefix)
    cpu.mem_write(0x200c2ec0, struct.pack("<I", prefix))
    cpu.mem_write(0x200c2eb4, struct.pack("<I", task))
    cpu.mem_write(0x203b5b50, struct.pack("<I", space))
    cpu.reg_write(UC_ARM_REG_R0, 0)
    return dict(event="exploratory modeled HEALTH mutex resume", task=task, prefix=prefix,
                resume=entry, previous_space=previous_space, space=space,
                saved_r0=saved_r0, modeled_r0=0)


@dataclass(frozen=True)
class ReadingsSemaphoreRegistration:
    """The native semaphore registration and both source pages before dispatch."""

    local: int
    physical: int
    page: bytes
    offer: int
    semaphore_record: int
    semaphore_body: bytes
    packet: SenderPacket
    name: str

    @classmethod
    def capture(cls, cpu: Uc, guest: Uc, task: int, prefix: int, local: int,
                mapped: dict[int, int], name: str) -> "ReadingsSemaphoreRegistration":
        """Verify the separate heap descriptor, stack command and offered semaphore."""
        lower, upper = struct.unpack("<2I", cpu.mem_read(task + 0x1ec, 8))
        length = {READINGS_MUTEX: 69, READINGS_BMC_SEMAPHORE: 71}[name]
        packet = SenderPacket.capture(guest, prefix, local, (lower, upper), length)
        assert packet.payload.startswith(f"reglink name={name} ".encode("ascii"))
        assert packet.payload.endswith(b"\0")
        desc_page, command_page = (address & ~4095 for address in (packet.descriptor_address, packet.payload_address))
        assert local >= upper and local % 4096 <= 4096 - 48
        for address in (desc_page, command_page):
            pte = page_descriptor(cpu, address)
            assert pte & 4095 == 0xffe and mapped[address] == pte
            assert guest.mem_read(address, 4096) == cpu.mem_read(pte & ~4095, 4096)
        physical = page_descriptor(cpu, desc_page) & ~4095
        page = bytes(cpu.mem_read(physical, 4096))
        kind, offer, length, done, *response = struct.unpack_from("<8I", page, local % 4096 + 16)
        assert (kind, length, done, response) == (66, 0, 0, [128, 0, 0, 0])
        namespace = word(cpu, task + 0x78)
        record = local_slot(cpu, namespace, offer)
        assert word(cpu, record) == (offer << 6) | 9
        body = bytes(cpu.mem_read(record + 4, 60))
        return cls(local, physical, page, offer, record, body, packet, name)

    def complete(self, cpu: Uc, task: int, request: int) -> dict[str, int | str]:
        """Verify the completed descriptor and report the stock registration result."""
        assert word(cpu, task + 0x158) == 0
        assert word(cpu, task + 0x118) == request and word(cpu, request + 40) == 0
        assert word(cpu, request + 36) == self.local + 32
        offset = self.local % 4096
        page = bytes(cpu.mem_read(self.physical, 4096))
        result = struct.unpack_from("<I", page, offset + 36)[0]
        expected = bytearray(self.page)
        struct.pack_into("<8I", expected, offset + 16, 66, self.offer, 0, 1, 128, result, 1024, 1)
        assert page == expected and result == 0
        assert word(cpu, self.semaphore_record) == self.offer << 6

        base = word(cpu, 0x20009c00)
        directory = bytes(cpu.mem_read(base, 1024 * 100))
        name = self.name.encode("ascii") + b"\0"
        offset = directory.index(name)
        index, alignment = divmod(offset, 100)
        assert not alignment and directory.count(name) == 1
        buckets = struct.unpack("<128H", cpu.mem_read(word(cpu, 0x2000955c), 256))
        bucket, = (number for number, head in enumerate(buckets) if head == index)
        registration = word(cpu, base + offset + 88)
        assert word(cpu, registration) == 131
        moved = word(cpu, registration + 4)
        assert moved != self.semaphore_record and word(cpu, moved) & 63 == 9
        assert cpu.mem_read(moved + 4, 60) == self.semaphore_body
        label = "mutex" if self.name == READINGS_MUTEX else "BMC semaphore"
        return dict(event=f"native HEALTH device-readings {label} registration reply", task=task,
                    descriptor=self.local, offer=self.offer, record=self.semaphore_record, status=result,
                    broker_record=moved, bucket=bucket, directory_slot=index,
                    request=request, cursor=self.local + 32)


@dataclass
class DeviceReadingsProbe:
    """Follow the original HEALTH entry while modeling failure of two logging lookups."""

    task: int
    prefix: int
    stop_after_initialize: bool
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
        """Mark the final clear and stop if this is the requested boundary."""
        self.initialization_done = True
        if self.stop_after_initialize:
            guest.emu_stop()
