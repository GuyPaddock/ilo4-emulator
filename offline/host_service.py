"""Observe the first local host exchange and model its two register accesses."""

import ctypes
import hashlib
import struct

from unicorn import Uc, UC_HOOK_MEM_WRITE, UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from provider_receive import Receive, owned_requests
from retry_lookup import word
from single_page_service import ServiceCopy
from smif_transfer import Events

HOST = 0x2361E000
PROVIDER = 0x240A6000
WORKERS = (0x2408D000, 0x24088000)
LOG_DATA = 0x2360B000
DPT = 0x200EF62C


class HostStores:
    """Validate payload writes and the entire destination page, including descriptors."""

    def __init__(self, cpu: Uc, transfer: ServiceCopy) -> None:
        self.transfer = transfer
        assert (transfer.sender, transfer.receiver) == ((PROVIDER, HOST) if transfer.reply else (HOST, PROVIDER))
        assert len(transfer.payload) == transfer.declared == 268
        assert transfer.table >> 12 == transfer.output >> 12
        self.before = bytes(cpu.mem_read(transfer.table & ~4095, 4096))
        self.stores: list[tuple[int, int, int, int]] = []
        base = transfer.output_address & ~4095
        self.hook = cpu.hook_add(UC_HOOK_MEM_WRITE, self.observe, begin=base, end=base + 4095)

    def observe(self, cpu: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        self.stores.append((cpu.reg_read(UC_ARM_REG_PC), address % 4096, size, value))

    def finish(self, cpu: Uc) -> dict[str, int | str]:
        cpu.hook_del(self.hook)
        copy = self.transfer
        table = copy.table % 4096
        start = copy.output % 4096
        length = len(copy.payload)
        expected = bytearray(self.before)
        count = table + (12 if copy.reply else 28)
        if copy.reply:
            struct.pack_into("<I", expected, count, length)
        else:
            address = copy.output_address & 0x1FFFFFF
            struct.pack_into("<12I", expected, table, 0, 256, 0, 1, 17, address, length, length,
                             148, address + length, 0, 0)
        expected[start:start + length] = copy.payload
        assert cpu.mem_read(copy.output & ~4095, 4096) == expected
        payload = []
        for pc, offset, width, value in self.stores:
            assert width == 4
            if start <= offset < start + length:
                payload.append((pc, offset - start, value))
            else:
                assert table <= offset <= table + (12 if copy.reply else 44)
        assert self.stores[-1] == (0x200A34C0, count, 4, length)
        assert len(payload) == length // 4
        for index, (pc, offset, value) in enumerate(payload):
            assert pc == (0x200B301C if index >= 64 else (0x200B2FEC if index // 4 % 2 == 0 else 0x200B2FF4))
            assert offset == index * 4 and value == struct.unpack_from("<I", copy.payload, offset)[0]
        return dict(event="host transfer stores", sender=copy.sender, receiver=copy.receiver,
                    tx=copy.tx, rx=copy.rx, table=copy.destination, output=copy.output_address & 0x1FFFFFF,
                    words=len(payload), count=length, digest=hashlib.sha256(copy.payload).hexdigest())


def provider_wait(cpu: Uc, posts: dict[tuple[int, int], Receive], selected: int) -> dict[str, int | str]:
    """Distinguish the paired receive from its queued sibling on the same endpoint."""
    active = posts[PROVIDER, 67]
    other = posts[PROVIDER, 68]
    other.queued(cpu)
    assert active == Receive.resolve(cpu, PROVIDER, 67, 295)
    assert active.endpoint == other.endpoint
    record = active.record
    client = word(cpu, HOST + 0x124)
    assert word(cpu, record + 40) == client and word(cpu, client + 40) == record
    assert word(cpu, HOST + 0x158) == word(cpu, PROVIDER + 0x158) == 21
    assert not word(cpu, PROVIDER + 0x118) and selected == WORKERS[0]
    assert word(cpu, PROVIDER + 0x124) == owned_requests(cpu, PROVIDER)[135]
    return dict(event="iLOService paired and queued receives", task=PROVIDER, selected=selected,
                paired=record, queued=other.record, endpoint=active.endpoint, client=client)


def map_asm(cpu: Uc, guest: Uc, task: int, page: int, prefix: int, address: int, access: int,
            size: int, buffer: ctypes.Array, events: Events) -> None:
    """Share the earlier synthetic ASM backing across two verified guest aliases."""
    assert word(cpu, 0x203B5B4C) == task and ctypes.sizeof(buffer) == 0x8000
    assert page_descriptor(cpu, page) == 0xD0000FF2
    pc = guest.reg_read(UC_ARM_REG_PC)
    expected = {WORKERS[0]: (0x1000, 0x27A, UC_MEM_WRITE_UNMAPPED, 1, 0x1AA80),
                HOST: (0x7F000, 0x14, UC_MEM_READ_UNMAPPED, 2, 0x15E10)}
    assert (page - prefix, address - page, access, size, pc) == expected[task]
    guest.mem_map_ptr(page, 4096, 3, ctypes.addressof(buffer))
    events.append(dict(event="host shared synthetic ASM page", task=task, pc=pc, local=page - prefix,
                       physical=0xD0000000, offset=address - page, width=size))


def map_registers(cpu: Uc, guest: Uc, task: int, page: int, events: Events) -> None:
    """Supply one exploratory halfword and record the discarded guest stores."""
    assert page_descriptor(cpu, page) == 0x80000FF2
    sample = 0

    def read(machine: Uc, offset: int, width: int, data: object) -> int:
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert word(cpu, 0x203B5B4C) == task == LOG_DATA
        assert (pc, offset, width) == (0x1AD80, 0xBE, 2)
        events.append(dict(event="modeled host register read", task=task, pc=pc,
                           offset=offset, width=width, value=sample))
        return sample

    def write(machine: Uc, offset: int, width: int, value: int, data: object) -> None:
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert word(cpu, 0x203B5B4C) == task
        expected = {HOST: (0x17140, 0xE1, 1, 0), LOG_DATA: (0x1AD88, 0xBE, 2, sample | 0x33)}
        assert (pc, offset, width, value) == expected[task]
        events.append(dict(event="discarded host register store", task=task, pc=pc,
                           offset=offset, width=width, value=value))

    guest.mmio_map(page, 4096, read, None, write, None)
