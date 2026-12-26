"""Witness the no-completion branch of the first PECI transaction."""

import ctypes
import struct
from hashlib import sha256

from unicorn import UC_HOOK_CODE, UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R7,
                               UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_SP)

from initial_task_services import page_descriptor
from retry_lookup import word
from root_timer import q32
from single_page_service import backing


def begin(cpu, interface, wait, index):
    assert wait["task"] == interface.parent
    interface.timeout = wait
    interface.timeout_start = index
    interface.device_limit = wait["deadline"]
    interface.saved_frame = (word(cpu, interface.parent + 28), word(cpu, interface.parent + 24))
    assert interface.saved_frame == (0x1780A28, 0x156C14)
    interface.frame_page = None


def check_turn(cpu, interface, active, turn):
    task, wait = interface.parent, interface.timeout
    now = q32(cpu, 0x200EF3DC)
    assert now <= wait["deadline"]
    if active == task:
        assert not interface.device_limit and now == wait["deadline"]
        assert turn[-1]["event"] == "HEALTH PECI timeout cleanup"
        return True
    assert word(cpu, wait["target"] + 12) == wait["node"]
    assert word(cpu, task + 0x90) == 190
    if now < wait["deadline"]:
        assert word(cpu, task + 0x158) == 21 and not word(cpu, task + 0x118)
        assert word(cpu, task + 0x124) == wait["node"]
        assert word(cpu, wait["timer"] + 12) == wait["pending"]
        assert (word(cpu, task + 28), word(cpu, task + 24)) == interface.saved_frame
    else:
        assert interface.frame_page is None and word(cpu, 0x203B5B4C) == task
        assert word(cpu, task + 0x158) == word(cpu, wait["timer"] + 12) == 0
        assert word(cpu, task + 0x118) == word(cpu, task + 0x124) == wait["pending"]
        interface.device_limit = 0
    return False


def expose_stack(cpu, interface, dram, base, address, access, size, value):
    task = interface.parent
    assert interface.frame_page is None and access == UC_MEM_WRITE_UNMAPPED and size == 4
    assert word(cpu, 0x203B5B4C) == task and value == 190
    assert (word(cpu, task + 28), word(cpu, task + 24)) == interface.saved_frame
    assert [cpu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                       UC_ARM_REG_R3)] == [address, 0x203B5ABC, 44, value]
    local = address & 0x1FFFFFF
    assert word(cpu, task + 0x1EC) <= local < local + 76 == interface.saved_frame[1] <= word(cpu, task + 0x1F0)
    page = address & ~4095
    physical = backing(cpu, address, 76, base, base + ctypes.sizeof(dram)) & ~4095
    assert page_descriptor(cpu, page) == 0x22928FFE and address == (0xC156BC8 if interface.timeout.get("alias") == 193 else 0x16156BC8)
    interface.frame_page = (page, physical, address % 4096, bytes(cpu.mem_read(physical, 4096)),
                            bytes(cpu.mem_read(0x203B5ABC, 48)))
    cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + physical - base)


def retire_stack(cpu, interface, selected, events):
    page, physical, offset, before, registers = interface.frame_page
    cpu.mem_unmap(page, 4096)
    interface.frame_page = None
    assert selected == interface.parent and word(cpu, selected + 28) == 0x17A3F04
    sp = word(cpu, selected + 24)
    assert sp + 76 == interface.saved_frame[1]
    after = bytes(cpu.mem_read(physical, 4096))
    frame = after[offset:offset + 76]
    assert after == before[:offset] + frame + before[offset + 76:]
    assert struct.unpack_from("<4I", frame) == (190, word(cpu, interface.timeout["pending"] + 12), 2, 1)
    assert frame[16:64] == registers
    assert struct.unpack_from("<2I", frame, 56) == interface.saved_frame[::-1]
    events.append(dict(event="HEALTH timer callback frame", task=selected, sp=sp, frame=frame.hex(),
                       timer_root=word(cpu, interface.timeout["timer"] + 12),
                       device_root=word(cpu, interface.timeout["target"] + 12)))


def observe(cpu, guest, interface, events):
    assert guest.reg_read(UC_ARM_REG_LR) == interface.saved_frame[0]
    assert guest.reg_read(UC_ARM_REG_SP) == interface.saved_frame[1] - 76

    def returned(machine, pc, size, data):
        status = machine.reg_read(UC_ARM_REG_R0)
        assert word(cpu, 0x203B5B4C) == interface.parent and size == 4
        assert status == {0x5AC7C: 209, 0x5AD50: 209, 0x5ADA4: 4}[pc]
        events.append(dict(event="HEALTH PECI return", task=interface.parent, pc=pc, status=status))

    for site in (0x5AC7C, 0x5AD50, 0x5ADA4):
        guest.hook_add(UC_HOOK_CODE, returned, begin=site, end=site)


def boundary(cpu, interface, handle, op, events):
    wait = interface.timeout
    root = word(cpu, wait["target"] + 12)
    assert root == (wait["node"] if op == 61 else 0)
    assert word(cpu, wait["timer"] + 12) == 0
    events.append(dict(event="HEALTH PECI callback queue", task=interface.parent, operation=op, device_root=root))


def cleanup(cpu, interface, events):
    task, wait = interface.parent, interface.timeout
    assert word(cpu, task + 0x158) == word(cpu, wait["timer"] + 12) == word(cpu, wait["target"] + 12) == 0
    assert word(cpu, task + 0x90) == 127 and word(cpu, wait["reference"]) == wait.get("alias", 191) << 6
    assert word(cpu, task + 0x118) == word(cpu, task + 0x124) == wait["node"]
    events.append(dict(event="HEALTH PECI timeout cleanup", task=task, node=wait["node"],
                       reference=word(cpu, wait["reference"]), now=q32(cpu, 0x200EF3DC)))


def map_gpio(cpu, guest, task, partition, page, local, events):
    """Model only the accesses observed while the PECI parent is asleep."""
    board = local == 0x1F14000
    assert page_descriptor(cpu, page) == (0xD1000FF2 if board else 0x80000FF2)
    if partition == 5:
        assert bytes(cpu.mem_read(word(cpu, task + 0xC4), word(cpu, task + 0xC8))) == b"gpio_mon"
    else:
        assert partition == 14 and not board

    def record(machine, offset, width, value, store):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert word(cpu, 0x203B5B4C) == task
        if board:
            assert not store and pc == 0x136B0 and width == 1 and 0 <= offset < 128
            value = cpu.mem_read(0xD1000000 + offset, 1)[0]
        elif partition == 5:
            assert not store and width == 4
            assert (offset, pc) in ((0x40, 0x135A4), (0x60, 0x135AC)) or (
                offset in (0xB0, 0xB4, 0xF8, 0xFC, *range(0x100, 0x130, 4))
                and pc == (0x135F0 + 2 * (offset - 0xB0) if offset < 0xF8 else 0x13600 + 2 * (offset - 0xF8)))
        else:
            assert width == 1 and (pc, offset, store, value) in (
                (0x100B0, 0x40, False, 0), (0x10184, 0x11F, False, 0), (0x1018C, 0x11F, True, 255),
                (0x10190, 0xFF, False, 0), (0x101A0, 0xFF, True, 64), (0x101A4, 0x11F, True, 0))
        events.append(dict(event="discarded GPIO store" if store else "modeled GPIO sample",
                           task=task, pc=pc, offset=offset, width=width, value=value))
        return value

    guest.mmio_map(page, 4096, lambda m, o, w, _: record(m, o, w, 0, False), None,
                   lambda m, o, w, v, _: record(m, o, w, v, True), None)


class PeerCopy:
    """Witness a queued RTC transfer or a short JSON notification across a kernel call."""

    def __init__(self, cpu, task, tasks, base, dram, address, access, size, pages, rtc):
        self.rtc = rtc
        self.tx, self.rx, src, dst = (cpu.reg_read(r) for r in (UC_ARM_REG_R7, UC_ARM_REG_R6,
                                                               UC_ARM_REG_R9, UC_ARM_REG_R10))
        assert cpu.reg_read(UC_ARM_REG_PC) == (0x200A38A0 if rtc else 0x200A38A8)
        assert access == UC_MEM_READ_UNMAPPED and size == 4 and address == (src if rtc else dst)
        self.sender, self.receiver = ((word(cpu, node + 32) << 9) & 0xFFFFFFFF for node in (self.tx, self.rx))
        assert (tasks[self.sender], tasks[self.receiver]) == ((4, 9) if rtc else (25, 45))
        assert word(cpu, 0x203B5B4C) == task == (self.receiver if rtc else self.sender)
        assert word(cpu, self.tx + 40) == self.rx and word(cpu, self.rx + 40) == self.tx
        self.source, self.dest = src & 0x1FFFFFF, dst & 0x1FFFFFF
        assert word(cpu, self.tx + 36) == self.source and word(cpu, self.rx + 36) == self.dest
        high = base + ctypes.sizeof(dram)
        self.advance = 32 if rtc else 16
        origin = backing(cpu, src, self.advance, base, high)
        self.table = backing(cpu, dst, self.advance, base, high)
        if rtc:
            assert struct.unpack("<4I", cpu.mem_read(origin, 16)) == (0, 256, 0, 0)
        kind, ptr, length, done = struct.unpack("<4I", cpu.mem_read(origin + self.advance - 16, 16))
        assert (kind, length, done) == ((65, 1116, 0) if rtc else (129, 22, 0))
        kind, out, capacity, done = struct.unpack("<4I", cpu.mem_read(self.table, 16))
        assert (kind, capacity, done) == (4 if rtc else 129, length, 0)
        assert max(ptr, out) + length <= 1 << 25
        source = backing(cpu, src - self.source + ptr, length, base, high)
        self.output = backing(cpu, dst - self.dest + out, length, base, high)
        self.payload = bytes(cpu.mem_read(source, length))
        physical = (origin if rtc else self.table) & ~4095
        cpu.mem_map_ptr(address & ~4095, 4096, 1 if rtc else 3, ctypes.addressof(dram) + physical - base)
        pages.append(address & ~4095)

    def complete(self, cpu):
        assert word(cpu, self.tx + 36) == self.source + self.advance
        assert word(cpu, self.rx + 36) == self.dest + self.advance
        assert word(cpu, self.tx + 40) == (self.rx if self.rtc else 0)
        assert word(cpu, self.rx + 40) == (self.tx if self.rtc else 0)
        assert cpu.mem_read(self.output, len(self.payload)) == self.payload
        return dict(event="RTC queued transfer" if self.rtc else "JSON notification transfer",
                    sender=self.sender, receiver=self.receiver, tx=self.tx, rx=self.rx,
                    size=len(self.payload), digest=sha256(self.payload).hexdigest())
