"""Exploratory HEALTH reload with sparse read responses and native UEFI lookup."""

import ctypes
from hashlib import sha256
import json
import os
import struct
import sys

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from fan_records import records_for_index
from initial_task_services import page_descriptor
from platform_data import BASE, WINDOW, ReloadRpc, start_reload
from platform_rpc import ARGUMENTS
from retry_lookup import local_slot, word
from root_timer import q32

# Pin the first HEALTH request independently of the running client. The second
# lookup must miss this fixture even though both searches start at the same byte.
VOLUME = bytes.fromhex("4052515af1d1584c959027b1f0e86827")
FILE = bytes.fromhex("fab6d3c41a45fc36638d7ea0ab278a11")
SECOND = bytes.fromhex("b85abf7e5e527c419b6b5ef3678569541c00f6c5b439dd439b9b6832f1bb4be9")
ORIGIN = WINDOW.start + 112
READ = UC_MEM_READ_UNMAPPED
WRITE = UC_MEM_WRITE_UNMAPPED
Rows = list[dict]


def lookup_samples(records: bytes) -> dict[int, bytes]:
    """Return the three synthetic scanner responses, never a backing device or image."""
    assert len(records) == 1008
    header = bytearray(64)
    header[16:32] = bytes.fromhex("78e58c8c3d8a1c4f9935896185c32dd3")
    struct.pack_into("<I", header, 32, WINDOW.step)
    header[40:44] = b"_FVH"
    struct.pack_into("<H", header, 52, 64)
    struct.pack_into("<H", header, 50, -sum(struct.unpack("<32H", header)) & 0xFFFF)
    entry = bytearray(28)
    entry[:16] = FILE
    entry[18] = 1
    struct.pack_into("<I", entry, 20, 24 + len(records))
    entry[16] = -sum(entry) & 255
    entry[17] = -sum(records) & 255
    entry[24:] = records[:4]
    return {WINDOW.start: bytes(header), WINDOW.start + 64: VOLUME + struct.pack("<II", 20, 0),
            WINDOW.start + 88: bytes(entry)}


def read_position(request: bytes) -> tuple[int, int]:
    """Admit only the bounded client read format shared by both partitions."""
    assert len(request) == 276 and request[9:12] == b"\x01\x0b\x01" and request[272:274] == b"\xee\0"
    return struct.unpack_from("<II", request)


class FanVolume(ReloadRpc):
    """Observe the occupied branch until the first locked event wait."""

    def __init__(self, image: bytes, health: int, asm_sram: ctypes.Array[ctypes.c_char], start: int) -> None:
        super().__init__(image, health, "asm", start)
        self.bind_asm(bytes(asm_sram))
        self.configure("occupied")
        self.records = records_for_index()
        self.samples = lookup_samples(self.records)
        self.extra = 0
        self.consumed = 0
        self.builds = 0
        self.notification = False

    def submitted(self, kernel: Uc, tx: int, prefix: int, pages: dict[int, int], packet: bytes) -> None:
        """Verify the actual client keys before admitting any scanner reads."""
        super().submitted(kernel, tx, prefix, pages, packet)
        if self.queries > 1:
            assert packet[8:40] == {2: VOLUME + FILE, 3: SECOND}[self.queries]
            assert struct.unpack_from("<II", packet, 40) == (2, 100)
            self.index = self.extra = 0

    def read_header(self, request: bytes, events: Rows) -> bytes:
        """Serve the first location consistently, including on every retry."""
        pos, length = read_position(request)
        if self.index and self.extra == 1 and self.queries == 3:
            reply = super().read_header(request, events)
            if self.index == len(WINDOW):
                self.extra = 0
            return reply
        assert self.queries in (2, 3) and self.index + self.extra < (3 if self.queries == 2 else 2)
        assert pos == tuple(self.samples)[self.index + self.extra]
        chunk = self.samples[pos]
        assert len(chunk) == length
        if not self.index:
            self.index = 1
        else:
            self.extra += 1
        events.append(dict(event="synthetic UEFI catalog read", query=self.queries, scan=self.scans,
                           address=pos, length=length))
        return b"\0" + chunk

    def observe_reply(self, kernel: Uc, physical: int, pointer: int, length: int, events: Rows) -> None:
        """Require the real kernel transfer to contain the scanner's result."""
        if self.queries != 2:
            return super().observe_reply(kernel, physical, pointer, length, events)
        assert (self.index, self.extra, self.scans, self.deadline) == (1, 2, 0, 0)
        assert physical == self.reply_pte & ~4095 and length == 152
        assert pointer // 4096 == self.reply_local // 4096 and pointer % 4096 + length <= 4096
        self.response = bytes(kernel.mem_read(physical + pointer % 4096, length))
        status, origin, size, check = struct.unpack_from("<IIIB", self.response)
        assert (status, origin, size, check) == (0, ORIGIN, len(self.records), -sum(self.records) & 255)
        events.append(dict(event="UEFI catalog response", physical=physical, status=status, origin=origin,
                           length=size, check=check, digest=sha256(self.response).hexdigest()))

    def next_chunk(self, request: bytes) -> bytes:
        """Validate sequential HEALTH reads independently of the UEFI scanner."""
        pos, length = read_position(request)
        assert self.queries == 2 and self.response and pos == ORIGIN + self.consumed
        assert 0 < length == min(64, len(self.records) - self.consumed)
        self.consumed += length
        return self.records[self.consumed-length:self.consumed]

    def bind(self, guest: Uc, prefix: int, task: int, events: Rows, image: bytes, kernel: Uc) -> None:
        """Keep normal UEFI calls intact and model only the new HEALTH data reads."""
        super().bind(guest, prefix, task, events, image, kernel)
        if task != self.health:
            return

        def service(cpu: Uc, pc: int, size: int, data: object) -> None:
            if cpu.reg_read(UC_ARM_REG_LR) != 0x9BABC:
                return
            name, src, length, dst = (cpu.reg_read(r) for r in ARGUMENTS)
            assert cpu.mem_read(prefix + name, 11) == b"SpiService\0"
            assert length == 276 and word(cpu, prefix + cpu.reg_read(UC_ARM_REG_SP)) == 1032
            self.check_locks(kernel, True)
            offset = self.consumed
            chunk = self.next_chunk(bytes(cpu.mem_read(prefix + src, length)))
            events.append(dict(event="synthetic HEALTH record read", task=task, address=ORIGIN + offset,
                               length=len(chunk)))
            cpu.mem_write(prefix + dst + 4, b"\0" + chunk)
            cpu.reg_write(UC_ARM_REG_R0, 0)
            cpu.reg_write(UC_ARM_REG_PC, 0x9BABC)

        def trace(cpu: Uc, pc: int, width: int, data: object) -> None:
            self.check_locks(kernel, True)
            assert self.consumed == len(self.records)
            lr, result = cpu.reg_read(UC_ARM_REG_LR), cpu.reg_read(UC_ARM_REG_R0)
            if pc == 0x9D3D4:
                assert lr == (0x64864, 0x649F0)[self.builds]
                self.builds += 1
                events.append(dict(event="HEALTH index entry", task=task, build=self.builds, lr=lr))
            elif pc == 0x7E3CC:
                assert self.builds == 2 and (lr, result) == (0x64A28, 127)
                self.notification = True
                events.append(dict(event="HEALTH locked event call", task=task, code=result, lr=lr))
            else:
                assert pc == (0x64864, 0x649F0)[self.builds - 1] and result == 0
                self.snapshot(kernel, events, pc)

        def store(cpu: Uc, kind: int, address: int, width: int, value: int, data: object) -> None:
            pc = cpu.reg_read(UC_ARM_REG_PC)
            if address == prefix + BASE + 0x1F50 or pc == 0x9D068:
                events.append(dict(event="HEALTH index store", build=self.builds, pc=pc,
                                   offset=address - prefix - BASE, width=width, value=value))

        guest.hook_add(UC_HOOK_MEM_WRITE, store, begin=prefix + BASE, end=prefix + BASE + 8191)
        guest.hook_add(UC_HOOK_CODE, service, begin=0x188223C, end=0x188223C)
        for site in (0x9D3D4, 0x64864, 0x649F0, 0x7E3CC):
            guest.hook_add(UC_HOOK_CODE, trace, begin=site, end=site)

    def admit(self, kernel: Uc, guest: Uc, prefix: int, address: int, physical: int, size: int,
              access: int, events: Rows) -> int:
        """Check native translations and distinguish new stores from late read aliases."""
        pc = guest.reg_read(UC_ARM_REG_PC)
        local = address - prefix
        assert word(kernel, (page_descriptor(kernel, prefix + 0xD6000) & ~4095) + 0x3F4) == BASE
        if pc == 0x9E080:
            assert access == READ and self.queries == 0
            return super().map_platform(kernel, guest, prefix, address, physical, size, events)
        self.check_locks(kernel, True)
        assert physical == self.first_page + local - 0x190000 and local in (BASE, BASE + 4096, BASE + 8192)
        if pc == 0x1782D24:
            assert (access, local, size, self.consumed) == (WRITE, BASE + 8192, 4, 64)
        elif pc == 0x1782B98:
            assert access == WRITE and size == 4 and local in (BASE, BASE + 4096)
        else:
            assert (pc, access, local, size) == (0x9C668, READ, BASE + 8192, 1)
            assert self.pages[local] == physical
        self.pages[local] = physical
        events.append(dict(event="HEALTH index mapping", pc=pc, local=local, physical=physical,
                           writable=access == WRITE, prefix=prefix))
        return 3 if access == WRITE else 1

    def snapshot(self, kernel: Uc, events: Rows, pc: int) -> None:
        """Inspect the actual backing after each return and once more at the wait."""
        self.check_locks(kernel, True)
        assert set(self.pages) == {BASE, BASE + 4096, BASE + 8192}
        assert kernel.mem_read(self.pages[BASE + 8192], 1008) == self.records
        offsets = list(struct.unpack("<8I", kernel.mem_read(self.pages[BASE], 32)))
        first, count = struct.unpack("<HH", kernel.mem_read(self.first_page + 0xF4E, 4))
        assert (first, count) == (1, 6) and offsets == [0x2000, *range(0x2060, 0x23E0, 128)]
        events.append(dict(event="HEALTH index snapshot", pc=pc, task=self.health, build=self.builds,
                           first=first, count=count, offsets=offsets, physical=self.first_page, locks=self.locks))

    def after_turn(self, kernel: Uc, turn: Rows, events: Rows, task: int, partition: int, seen: set[int]) -> bool:
        """Stop before the first iLOEvents retry while the native locks are still owned."""
        if task != self.health or not self.notification or turn[-1].get("operation") != 153:
            return super().after_turn(kernel, turn, events, task, partition, seen)
        assert turn[-1]["handle"] == 66 and not self.released and not self.host_request
        assert word(kernel, task + 0x158) == 21
        timer = local_slot(kernel, word(kernel, task + 0x78), 66)
        assert timer == turn[-2]["record"] and word(kernel, timer + 12) == word(kernel, task + 0x124) != 0
        assert q32(kernel, timer + 32) - q32(kernel, 0x200EF3DC) == 5 << 32
        self.snapshot(kernel, events, turn[-1]["resume"])
        print("FAN_VOLUME", json.dumps(events[self.start:]), flush=True)
        os._exit(0)


def branch_volume(image: bytes, health: int, asm_sram: ctypes.Array[ctypes.c_char], events: Rows) -> ReloadRpc:
    """Run one occupied child and leave the three original reload cases untouched."""
    sys.stdout.flush()
    child = os.fork()
    if not child:
        return FanVolume(image, health, asm_sram, len(events))
    _, status = os.waitpid(child, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    return start_reload(image, health, asm_sram, events)
