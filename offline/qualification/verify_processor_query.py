"""Check the normal kernel service bodies for HEALTH processor and region queries."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_MEM_WRITE, UC_MODE_ARM, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R10,
                               UC_ARM_REG_SP, UC_CPU_ARM_926, UC_CPU_ARM_1176)

from health_objects import processor_class

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "recovery"))
from firmware_integrity import IMAGE_SHA256, decode_payload


def make_service_machine(kernel: bytes, model: int | None) -> Uc:
    """Map the read-only kernel, synthetic object and caller output, and a test stack."""
    base = 0x20001000
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    if model is not None:
        cpu.ctl_set_cpu_model(model)
    cpu.mem_map(base, len(kernel), 5)
    cpu.mem_write(base, kernel)
    cpu.mem_map(0x203B5000, 4096, 3)
    cpu.mem_map(0x10000, 8192, 3)
    cpu.mem_write(0x203B5B4C, struct.pack("<I", 0x10400))
    cpu.reg_write(UC_ARM_REG_SP, 0x12000)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.reg_write(UC_ARM_REG_R0, 0x10800)
    cpu.reg_write(UC_ARM_REG_R1, 0x10000)
    return cpu


def initialize_service_directory(kernel: bytes, model: int | None = None) -> Uc:
    """Execute the broker's directory initialization on a fresh kernel machine."""
    cpu = make_service_machine(kernel, model)
    bucket_table = struct.unpack_from("<I", kernel, 0x855c)[0]
    cpu.mem_map(bucket_table & ~4095, 4096, 3)
    records = struct.unpack_from("<I", kernel, 0x8c00)[0]
    page = records & ~4095
    cpu.mem_map(page, ((records - page + 1024 * 100 + 4095) // 4096) * 4096, 3)
    cpu.mem_write(bucket_table, bytes([0xa5]) * 256)
    cpu.emu_start(0x20009b14, 0x20009b54, count=12000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x20009b54
    assert cpu.mem_read(bucket_table, 256) == struct.pack("<128H", *([1024] * 128))
    slots = bytes(cpu.mem_read(records, 1024 * 100))
    assert [struct.unpack_from("<H", slots, index * 100 + 96)[0] for index in range(1024)] == list(range(1, 1025))
    return cpu


def query_empty_service_directory(kernel: bytes, command: bytes) -> int:
    """Return the stock broker's result for a missing name in a modeled empty directory."""
    return lookup_service(initialize_service_directory(kernel), command)


def lookup_service(cpu: Uc, command: bytes) -> int:
    """Dispatch a procurement command against the supplied kernel directory."""
    envelope, buffer = 0x10800, 0x10100
    assert command.startswith(b"procure name=") and command.endswith(bytes(1)) and len(command) < 128
    cpu.mem_write(buffer, command)
    cpu.mem_write(envelope + 4, struct.pack("<I", buffer))
    cpu.mem_write(envelope + 12, struct.pack("<I", len(command)))
    cpu.reg_write(UC_ARM_REG_R0, envelope)
    cpu.emu_start(0x20009784, 0x11000, count=4096)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
    return cpu.reg_read(UC_ARM_REG_R0)


def verify_kernel_zero_fill(kernel: bytes) -> None:
    """Check the native startup fill table against nonzero RAM at the linked kernel address."""
    base = 0x20001000
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(base, len(kernel), 5)
    cpu.mem_write(base, kernel)
    lower, upper = 0x200c3000, 0x203d7000
    assert base + len(kernel) == lower
    cpu.mem_map(lower, upper - lower, 3)
    cpu.mem_write(lower, bytes([0xa5]) * (upper - lower))
    cpu.mem_map(0x11000, 4096, 3)
    cpu.reg_write(UC_ARM_REG_SP, 0x12000)
    # The linked entry passes a pointer to its three original segment addresses.
    cpu.reg_write(UC_ARM_REG_R0, 0x20006014)
    cpu.emu_start(0x200B50AC, 0x200B5140, count=2000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200B5140
    assert cpu.mem_read(lower, 0x2f36a1) == bytes(0x2f36a1)
    assert cpu.mem_read(0x203b66a1, 15) == bytes([0xa5]) * 15
    assert cpu.mem_read(0x203b66b0, 0x20000) == bytes(0x20000)
    assert cpu.mem_read(0x203d66b0, upper - 0x203d66b0) == bytes([0xa5]) * (upper - 0x203d66b0)


def verify_query(kernel: bytes, model: int | None) -> tuple[int, int]:
    """Run the stock processor classifier and observe all writes outside its stack."""
    base = 0x20001000
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0x200BDFB4 - base + 8 * 30)
    assert (target, adapter, kind) == (0x200AB3AC, 7, 6)
    cpu = make_service_machine(kernel, model)
    stores = []

    def observe(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Separate service output from the two native stack frames."""
        if address < 0x11000 or address >= 0x12000:
            stores.append((address, size, value))

    cpu.hook_add(UC_HOOK_MEM_WRITE, observe)
    midr = cpu.cpr_read(15, 0, 0, 0, 0, 0, False)
    cpu.emu_start(target, 0x11000, count=256)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
    assert stores == [(0x10000, 4, processor_class(midr))]
    return midr, stores[0][2]


def verify_clock_query(kernel: bytes) -> None:
    """Compare all clock classes with both zero and set neighboring bits."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 72)
    assert (target, adapter, kind) == (0x200A2C18, 7, 7)
    for clock_class in range(8):
        for neighbor_bits in (0, 0xFFFFFF1F):
            cpu = make_service_machine(kernel, None)
            cpu.mem_write(0x1081C, struct.pack("<I", neighbor_bits | clock_class << 5))
            cpu.mem_write(0x10000, b"X" * 8)
            expected = bytearray(cpu.mem_read(0x10000, 0x1000))
            struct.pack_into("<I", expected, 0, clock_class)
            cpu.emu_start(target, 0x11000, count=128)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
            assert cpu.mem_read(0x10000, len(expected)) == expected


def verify_region_query(kernel: bytes, address: int, length: int) -> None:
    """Exercise the admitted region handler with independently varied object fields."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 7)
    assert (target, adapter, kind) == (0x200A8BEC, 6, 4)
    cpu = make_service_machine(kernel, None)
    fields = struct.pack("<II", address, address + length - 1)
    cpu.mem_write(0x10818, fields)
    cpu.mem_write(0x10000, b"X" * 12)
    cpu.reg_write(UC_ARM_REG_R2, 0x10008)
    cpu.emu_start(target, 0x11000, count=128)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
    assert bytes(cpu.mem_read(0x10000, 12)) == fields[:4] + b"XXXX" + fields[4:]
    assert bytes(cpu.mem_read(0x10818, 8)) == fields


def verify_scheduling_query(kernel: bytes) -> None:
    """Read independently varied scheduling words through stock operation 34."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 34)
    assert (target, adapter, kind) == (0x200AB5DC, 6, 6)
    for first, second in ((127, 1), (255, 1), (127, 255)):
        cpu = make_service_machine(kernel, None)
        cpu.mem_write(0x10810, struct.pack("<I", 0x10900))
        cpu.mem_write(0x10994, struct.pack("<III", first, 37, second))
        cpu.mem_write(0x10000, b"X" * 12)
        cpu.reg_write(UC_ARM_REG_R2, 0x10008)
        cpu.emu_start(target, 0x11000, count=128)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert bytes(cpu.mem_read(0x10000, 12)) == struct.pack("<I4sI", first, b"XXXX", second)


def verify_scheduling_transfer(kernel: bytes) -> None:
    """Check both task records after stock transfers between unqueued fixture tasks."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 35)
    assert (target, adapter, kind) == (0x200AB61C, 18, 6)
    # Parent starts at (127, available). All other scheduling fields start at zero.
    for available, old_child, request, status, remaining in (
        (1, (0, 0), (127, 1), 0, 0),
        (255, (0, 0), (127, 1), 0, 254),
        (1, (127, 3), (127, 2), 0, 2),
        (255, (0, 0), (126, 1), 0, 255),
        (1, (0, 0), (128, 1), 26, 1),
        (1, (0, 0), (127, 2), 27, 1),
        (1, (0, 0), (127, 65536), 61, 1),
    ):
        cpu = make_service_machine(kernel, None)
        cpu.mem_write(0x10810, struct.pack("<I", 0x10900))
        cpu.mem_write(0x10C10, struct.pack("<I", 0x10D00))
        cpu.mem_write(0x10994, struct.pack("<III", old_child[0], 0, old_child[1]))
        cpu.mem_write(0x10D94, struct.pack("<III", 127, 0, available))
        expected = bytearray(cpu.mem_read(0x10800, 0x800))
        if status == 0:
            struct.pack_into("<III", expected, 0x194, request[0], 0, request[1])
            struct.pack_into("<I", expected, 0x59C, remaining)
        cpu.reg_write(UC_ARM_REG_R1, 0x10C00)
        cpu.reg_write(UC_ARM_REG_R2, request[0])
        cpu.reg_write(UC_ARM_REG_R3, request[1])
        cpu.emu_start(target, 0x11000, count=1024)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
        assert cpu.reg_read(UC_ARM_REG_R0) == status
        assert cpu.mem_read(0x10800, 0x800) == expected


def verify_creation_storage(kernel: bytes) -> None:
    """Execute the constructor's storage layout block with varied requested extents."""
    for name_size, file_size in ((18, 0), (0, 32), (18, 32), (0, 0)):
        cpu = make_service_machine(kernel, None)
        record = 0x10800
        backing = record + 612
        cpu.reg_write(UC_ARM_REG_SP, 0x11F00)
        cpu.reg_write(UC_ARM_REG_R5, record)
        cpu.reg_write(UC_ARM_REG_R6, backing)
        cpu.mem_write(0x11F4C, struct.pack("<II", name_size, file_size))
        cpu.emu_start(0x200AB1F4, 0x200AB21C, count=32)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200AB21C
        name, _, capacity, file, _, extent = struct.unpack("<6I", cpu.mem_read(record + 0xC4, 24))
        assert (name, capacity) == (backing if name_size else 0, name_size)
        next_byte = backing + (name_size + 1 if name_size else 0)
        assert (file, extent) == (next_byte if file_size else 0, file_size)


def verify_name_copy_completion(kernel: bytes) -> None:
    """Resume after a modeled copy and check stock cursor and terminator updates."""
    for outstanding, initial_offset in ((0, 0), (8, 3)):
        cpu = make_service_machine(kernel, None)
        cpu.reg_write(UC_ARM_REG_SP, 0x11F00)
        cpu.reg_write(UC_ARM_REG_R0, 0)
        cpu.reg_write(UC_ARM_REG_R5, 0x10900)
        cpu.reg_write(UC_ARM_REG_R6, 18)
        cpu.reg_write(UC_ARM_REG_R7, 0x10008)
        cpu.reg_write(UC_ARM_REG_R10, 0x10004)
        cpu.mem_write(0x11F20, struct.pack("<I", 0x10000))
        cpu.mem_write(0x10000, struct.pack("<III", 0x10400, outstanding, initial_offset))
        cpu.mem_write(0x109C4, struct.pack("<I", 0x10C00))
        cpu.mem_write(0x10C00, b"X" * 32)
        cpu.emu_start(0x200AA574, 0x200AA5E4, count=128)
        copied = 18 - outstanding
        end = initial_offset + copied
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200AA5E4
        assert cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(0x10000, 12) == struct.pack("<III", 0x10400 + copied, outstanding, end)
        assert cpu.mem_read(0x109C8, 4) == struct.pack("<I", end)
        assert cpu.mem_read(0x10C00, 32) == b"X" * end + b"\x00" + b"X" * (31 - end)


def verify_first_child_priority(kernel: bytes) -> None:
    """Compare both observed priority ceilings against the stock unqueued task setter."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 33)
    assert (target, adapter, kind) == (0x200AB8F0, 17, 6)
    for ceiling, status in ((127, 26), (255, 0)):
        cpu = make_service_machine(kernel, None)
        cpu.mem_write(0x10810, struct.pack("<I", 0x10900))
        cpu.mem_write(0x10494, struct.pack("<I", ceiling))
        cpu.mem_write(0x10994, struct.pack("<III", ceiling, 0, 1))
        expected = bytearray(cpu.mem_read(0x10900, 0x264))
        if status == 0:
            for offset, value in ((0x90, 190), (0x98, 1), (0xAC, 190), (0xBC, 1)):
                struct.pack_into("<I", expected, offset, value)
        cpu.reg_write(UC_ARM_REG_R1, 190)
        cpu.reg_write(UC_ARM_REG_R2, 1)
        cpu.reg_write(UC_ARM_REG_R3, 0)
        cpu.emu_start(target, 0x11000, count=1024)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
        assert cpu.reg_read(UC_ARM_REG_R0) == status
        assert cpu.mem_read(0x10900, len(expected)) == expected


def verify_child_backing_errors(kernel: bytes) -> None:
    """Observe the two early operation-92 errors before any caller-data transfer."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 92)
    assert (target, adapter, kind) == (0x200AA484, 30, 6)
    for backing, offset, status in ((0, 0, 131), (0x10C00, 33, 133)):
        cpu = make_service_machine(kernel, None)
        cpu.mem_write(0x10810, struct.pack("<I", 0x10900))
        cpu.mem_write(0x109C4, struct.pack("<III", backing, 0, 32))
        cpu.mem_write(0x10008, struct.pack("<I", offset))
        expected = bytes(cpu.mem_read(0x10000, 0x1000))
        cpu.reg_write(UC_ARM_REG_R2, 0x10004)
        cpu.reg_write(UC_ARM_REG_R3, 0x10008)
        cpu.emu_start(target, 0x11000, count=128)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
        assert cpu.reg_read(UC_ARM_REG_R0) == status
        assert cpu.mem_read(0x10000, 0x1000) == expected


def verify_executable_query(kernel: bytes) -> None:
    """Compare size-only queries for an absent, empty, and present task file record."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 94)
    assert target == 0x200AA89C and kind == 6
    for backing, length, offset, status, expected in (
        (0, 35, 0, 135, 0), (0x10500, 0, 0, 135, 0),
        (0x10500, 35, 36, 133, 36), (0x10500, 35, 0, 0, 35),
    ):
        cpu = make_service_machine(kernel, None)
        # A task object points to its runtime state. No caller destination buffer.
        cpu.mem_write(0x10478, struct.pack("<I", 0x10600))
        cpu.mem_write(0x10810, struct.pack("<I", 0x10900))
        cpu.mem_write(0x109D0, struct.pack("<II", backing, length))
        cpu.mem_write(0x10000, struct.pack("<III", 0, 0, offset))
        cpu.reg_write(UC_ARM_REG_R2, 0x10004)
        cpu.reg_write(UC_ARM_REG_R3, 0x10008)
        cpu.emu_start(target, 0x11000, count=256)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == status
        assert bytes(cpu.mem_read(0x10000, 12)) == struct.pack("<III", 0, 0, expected)


def verify_child_timer(kernel: bytes) -> None:
    """Compare the whole child record after slot-zero conversion and rejected requests."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 46)
    assert (target, adapter, kind) == (0x200ABB08, 20, 6)
    for index, words, status in (
        (0, (0, 23000), 0), (0, (0, 23001), 28), (0, (0, 0), 28),
        (0, (0xFFFFFFFF, 0), 33), (1, (0, 997), 0), (5, (0, 23000), 32),
    ):
        cpu = make_service_machine(kernel, None)
        cpu.mem_map(0x20128000, 4096, 3)  # Zero-initialized native conversion cache.
        cpu.mem_write(0x10810, struct.pack("<I", 0x10900))
        cpu.mem_write(0x104DC, struct.pack("<II", 0, 23000))
        cpu.mem_write(0x10000, struct.pack("<II", *words))
        expected = bytearray(cpu.mem_read(0x10900, 0x264))
        if status == 0:
            struct.pack_into("<II", expected, 0xDC + 8 * index, *words)
            if index == 0:
                struct.pack_into("<I", expected, 0xB0, 1)
        cpu.reg_write(UC_ARM_REG_R1, index)
        cpu.reg_write(UC_ARM_REG_R2, 0x10000)
        cpu.emu_start(target, 0x11000, count=8000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
        assert cpu.reg_read(UC_ARM_REG_R0) == status
        assert cpu.mem_read(0x10900, len(expected)) == expected


def verify_stack_bounds(kernel: bytes) -> None:
    """Set ordered, equal and reversed bounds, then retrieve them through operation 104."""
    setter, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 105)
    getter, get_adapter, get_kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 104)
    assert (setter, adapter, kind) == (0x200AC778, 2, 6)
    assert (getter, get_adapter, get_kind) == (0x200AC7C0, 6, 6)
    for lower, upper in ((1405060, 1405572), (32, 32), (32, 31)):
        cpu = make_service_machine(kernel, None)
        cpu.mem_write(0x10810, struct.pack("<I", 0x10900))
        cpu.mem_write(0x10AEC, struct.pack("<II", 10, 20))
        cpu.mem_write(0x10B44, struct.pack("<I", 19))
        expected = bytearray(cpu.mem_read(0x10900, 0x264))
        if lower <= upper:
            struct.pack_into("<II", expected, 0x1EC, lower, upper)
            struct.pack_into("<I", expected, 0x244, upper)
        cpu.reg_write(UC_ARM_REG_R1, lower)
        cpu.reg_write(UC_ARM_REG_R2, upper)
        cpu.emu_start(setter, 0x11000, count=128)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
        assert cpu.reg_read(UC_ARM_REG_R0) == int(lower > upper)
        assert cpu.mem_read(0x10900, len(expected)) == expected
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.reg_write(UC_ARM_REG_R0, 0x10800)
        cpu.reg_write(UC_ARM_REG_R1, 0x10000)
        cpu.reg_write(UC_ARM_REG_R2, 0x10004)
        cpu.emu_start(getter, 0x11000, count=128)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(0x10000, 8) == expected[0x1EC:0x1F4]


def verify_child_setup_packet(kernel: bytes) -> None:
    """Execute the first observed libc request on free and already-linked records."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 179)
    assert (target, adapter, kind) == (0x200ADF24, 5, 6)
    for linked, status in ((0, 0), (0x10900, 78)):
        cpu = make_service_machine(kernel, None)
        cpu.mem_write(0x203B5B40, struct.pack("<I", 0x10600))
        cpu.mem_write(0x10620, struct.pack("<I", 0x10400 >> 9))
        cpu.mem_write(0x10628, struct.pack("<I", linked))
        cpu.mem_write(0x10478, struct.pack("<I", 0x10300))
        cpu.mem_write(0x10810, struct.pack("<I", 0x10900))
        cpu.mem_write(0x10A58, struct.pack("<I", 4))
        cpu.mem_write(0x10000, struct.pack("<4I", 384, 40, 0, 0))
        expected = bytearray(cpu.mem_read(0x10000, 0x1000))
        if status == 0:
            struct.pack_into("<I", expected, 12, 1)
            struct.pack_into("<I", expected, 0x61C, 0x80000000)
            struct.pack_into("<I", expected, 0x624, 0x10000)
        cpu.emu_start(target, 0x11000, count=8000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == status
        assert cpu.mem_read(0x10000, len(expected)) == expected


def verify_paged_namespace(kernel: bytes) -> None:
    """Check slot ownership and retry after a short page reserve for the PJFS-sized table."""
    space = 0x40000
    pages = 0x800000
    snapshots: list[bytes] = []
    for initial_pages in (4, 5):
        cpu = make_service_machine(kernel, None)
        cpu.mem_map(space, 4096, 3)
        cpu.mem_map(pages, 5 * 4096, 3)

        def call(entry: int, *arguments: int) -> int:
            """Run one original kernel routine with its input registers and caller stack."""
            for register, argument in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), arguments):
                cpu.reg_write(register, argument)
            cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(entry, 0x11000, count=200000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
            return cpu.reg_read(UC_ARM_REG_R0)

        # Use the space creator's zero-count branch to calculate the inline byte offset.
        cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
        cpu.reg_write(UC_ARM_REG_R6, 0)
        cpu.emu_start(0x2009a428, 0x2009a46c, count=32)
        offset = cpu.reg_read(UC_ARM_REG_R8)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009a46c and offset == 448
        call(0x200a9ebc, space, 0x10800, 0, offset)
        assert cpu.mem_read(space + 0x3c, 8) == struct.pack("<II", space + offset, 57)
        # The creator sets the indexed-space flag following the common initializer.
        cpu.mem_write(space + 8, struct.pack("<I", 1))
        for index in reversed(range(initial_pages)):
            call(0x200a993c, space, pages + index * 4096)
        status = call(0x200a9c78, space, 288)
        if initial_pages == 4:
            assert status == 207 and cpu.mem_read(space + 0x38, 4) == struct.pack("<I", 249)
            assert call(0x200a9e50, space, 250) == 0
            call(0x200a993c, space, pages + 4 * 4096)
            status = call(0x200a9c78, space, 288)
        assert status == 0 and cpu.mem_read(space + 0x38, 4) == struct.pack("<I", 288)
        assert cpu.mem_read(space + 0x14, 8) == bytes(8)
        # Check all record headers and both links of the circular free list.
        records = [call(0x200a9e50, space, slot) for slot in range(1, 289)]
        assert len(set(records)) == 288 and records[0] == space + offset
        assert records[57::64] == [pages, pages + 8192, pages + 12288, pages + 16384]
        assert cpu.mem_read(space + 0x34, 4) == struct.pack("<I", records[0])
        for index, record in enumerate(records):
            assert cpu.mem_read(record, 4) == struct.pack("<I", (index + 1) << 6)
            expected_links = struct.pack("<II", records[(index + 1) % len(records)], records[index - 1])
            assert cpu.mem_read(record + 16, 8) == expected_links
        assert call(0x200a9e50, space, 289) == 0
        snapshots.append(bytes(cpu.mem_read(pages, 5 * 4096)))
    assert snapshots[0] == snapshots[1]


def verify_object_growth(kernel: bytes) -> None:
    """Exercise empty-table semaphore allocations against three modeled space owners."""
    space = 0x12000
    owner = 0x10200
    pages = 0x13000
    destination = 0x10100
    for backing, flags, admitted in ((0, 0, False), (owner, 0x10000000, False), (owner, 0, True)):
        cpu = make_service_machine(kernel, None)
        cpu.mem_map(space, 6 * 4096, 3)
        cpu.mem_write(space, struct.pack("<I", backing))
        cpu.mem_write(owner + 8, struct.pack("<I", flags))
        cpu.mem_write(space + 8, struct.pack("<I", 1))
        cpu.mem_write(space + 0x38, struct.pack("<7I", 291, space + 0x200, 21, space + 0x100, 2, 270, 0))
        cpu.mem_write(space + 0x54, struct.pack("<I", 6))
        cpu.mem_write(space + 0x100, struct.pack("<5I", *(pages + page * 4096 for page in range(5))))
        cpu.mem_write(0x10478, struct.pack("<I", space))
        cpu.mem_write(0x10810, struct.pack("<I", space))
        for handle in (292, 293, 294, 295):
            cpu.mem_write(destination, bytes(4))
            cpu.reg_write(UC_ARM_REG_R0, 0x10800)
            cpu.reg_write(UC_ARM_REG_R1, destination)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(0x200AE594, 0x11000, count=1500)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
            assert cpu.reg_read(UC_ARM_REG_R0) == (0 if admitted else 3)
            assert cpu.mem_read(destination, 4) == struct.pack("<I", handle if admitted else 0)
            assert cpu.mem_read(space + 0x38, 4) == struct.pack("<I", handle if admitted else 291)
            assert cpu.mem_read(space + 0x34, 4) == bytes(4)
            record = pages + (handle - 22) * 64
            expected = handle << 6 | 9 if admitted else 0
            assert cpu.mem_read(record, 4) == struct.pack("<I", expected)


def load_kernel(path: Path) -> bytes:
    """Decode only the digest-pinned normal kernel from the archived stock package."""
    image = path.read_bytes()
    if not __debug__ or hashlib.sha256(image).hexdigest() != IMAGE_SHA256:
        raise ValueError("requires assertions and the archived stock v2.77 image")
    size, stored = struct.unpack_from("<II", image, 0xEF1B1C + 44)
    kernel = decode_payload(image[0xEF1F60:0xEF1B1C + stored], size)
    assert hashlib.sha256(kernel).hexdigest() == "8a4e00f26408179d38e9f3c83572bc3953175c05e1e363af0f62053cccd8e17d"
    return kernel


def main() -> None:
    """Check the stock image and report native results on three emulated processors."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    kernel = load_kernel(parser.parse_args().image)
    verify_kernel_zero_fill(kernel)
    print("Matched both startup zero-fill regions and the preserved gap around the scheduler data")
    verify_paged_namespace(kernel)
    print("Matched all 288 native slots and recovery from exhaustion at slot 249")
    verify_object_growth(kernel)
    print("Matched empty object-table growth and two rejection controls")
    verify_clock_query(kernel)
    print("Matched sixteen clock queries covering all three-bit classes")
    verify_child_setup_packet(kernel)
    print("Matched free and linked first child setup requests")
    verify_child_timer(kernel)
    verify_stack_bounds(kernel)
    print("Matched six timer requests and three stack-bound round trips")
    verify_name_copy_completion(kernel)
    print("Matched two name-copy completion paths")
    verify_creation_storage(kernel)
    verify_first_child_priority(kernel)
    print("Matched four constructor storage layouts and two child priority outcomes")
    verify_child_backing_errors(kernel)
    print("Matched two child backing errors")
    verify_scheduling_transfer(kernel)
    print("Matched seven two-task scheduling transfers")
    verify_scheduling_query(kernel)
    print("Matched three initial scheduling queries")
    verify_executable_query(kernel)
    print("Matched four executable-record size queries")
    for address, length in ((0xC3000, 0x80000), (0x157000, 0x80000), (0xC3000, 0x30000)):
        verify_region_query(kernel, address, length)
    print("Three admitted region queries returned the supplied object bounds")
    for model in (None, UC_CPU_ARM_926, UC_CPU_ARM_1176):
        midr, result = verify_query(kernel, model)
        print(f"MIDR {midr:#010x} returned {result:#x}")


if __name__ == "__main__":
    main()
