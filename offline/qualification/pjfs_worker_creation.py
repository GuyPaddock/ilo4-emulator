"""PJFS worker creation under two possible initial task-file bindings."""

import struct

from unicorn import Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                               UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_SP)

from verify_processor_query import make_service_machine


def allocate_worker_objects(cpu: Uc, name_size: int, file_size: int) -> tuple[int, int]:
    """Execute task and companion allocation slices on the live provider table.

    The kernel task-memory block and local frame are fixture storage. The
    namespace keeps its existing free list and both worker object links.
    """
    space, task, stack = 0x40000, 0x5c000, 0x11f00
    cpu.mem_map(task, 4096, 3)
    saved = cpu.context_save()
    try:
        cpu.reg_write(UC_ARM_REG_SP, stack)
        cpu.reg_write(UC_ARM_REG_R0, space)
        cpu.reg_write(UC_ARM_REG_R2, 0x10100)
        cpu.reg_write(UC_ARM_REG_R5, task)
        cpu.reg_write(UC_ARM_REG_R6, task + 612)
        cpu.reg_write(UC_ARM_REG_R9, space)
        cpu.emu_start(0x200ab1d0, 0x200ab1e8, count=512)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200ab1e8
        child = int.from_bytes(cpu.mem_read(0x10100, 4), "little")
        record = space + 0x400 + 64 * (child - 1)
        assert cpu.mem_read(task + 0x88, 4) == struct.pack("<I", record)
        assert cpu.mem_read(record + 16, 4) == struct.pack("<I", task)
        cpu.mem_write(stack + 0x4c, struct.pack("<II", name_size, file_size))
        cpu.emu_start(0x200ab1f4, 0x200ab21c, count=32)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200ab21c
        assert struct.unpack("<6I", cpu.mem_read(task + 0xc4, 24)) == (
            task + 612, 0, name_size, task + 613 + name_size if file_size else 0, 0, file_size)
        cpu.mem_write(stack + 16, struct.pack("<I", 0x10100))
        cpu.emu_start(0x200ab368, 0x200ab3a4, count=3000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200ab3a4
        companion = int.from_bytes(cpu.mem_read(0x10100, 4), "little")
        other = space + 0x400 + 64 * (companion - 1)
        assert child != companion and cpu.mem_read(task + 0x124, 4) == struct.pack("<I", other)
        assert cpu.mem_read(other + 0x1c, 1) == bytes([71])
    finally:
        cpu.context_restore(saved)
    return child, companion


def transfer_worker_schedule(cpu: Uc, kernel: bytes, child: int, priority: int, share: int) -> None:
    """Transfer a modeled parent's scheduling share to the linked worker record."""
    parent_record = 0x40400 + 3 * 64
    child_record = 0x40400 + (child - 1) * 64
    parent = 0x5d000
    child_state = int.from_bytes(cpu.mem_read(child_record + 16, 4), "little")
    assert cpu.mem_read(parent_record, 64) == bytes(64)
    cpu.mem_map(parent, 4096, 3)
    cpu.mem_write(parent_record, struct.pack("<I", 4 << 6 | 6))
    cpu.mem_write(parent_record + 16, struct.pack("<I", parent))
    cpu.mem_write(parent + 0x94, struct.pack("<III", priority, 0, share))
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xbcfb4 + 35 * 8)
    assert (target, adapter, kind) == (0x200ab61c, 18, 6)
    saved = cpu.context_save()
    try:
        cpu.reg_write(UC_ARM_REG_R0, child_record)
        cpu.reg_write(UC_ARM_REG_R1, parent_record)
        cpu.reg_write(UC_ARM_REG_R2, priority)
        cpu.reg_write(UC_ARM_REG_R3, share)
        cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(target, 0x11000, count=1024)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(parent + 0x9c, 4) == bytes(4)
        assert cpu.mem_read(child_state + 0x94, 12) == struct.pack("<III", priority, 0, share)
    finally:
        cpu.context_restore(saved)


def probe_worker_creation(cpu: Uc, provider_kernel: Uc, kernel: bytes, backing: bytes, stack: dict[str, int],
                          calls: list[tuple[int, int]]) -> dict[str, object]:
    """Follow the constructor under a specified task-file binding through the child's first metadata write request.

    Kernel operation 94 runs against a fixture task. The copy between address
    spaces and the parent timer, bounds and scheduling replies are modeled.
    """
    query_cpu = make_service_machine(kernel, None)
    query_cpu.mem_write(0x10478, struct.pack("<I", 0x10600))
    query_cpu.mem_write(0x10810, struct.pack("<I", 0x10900))
    query_cpu.mem_write(0x109d0, struct.pack("<II", 0x10500 if backing else 0, len(backing)))
    query_cpu.mem_write(0x10500, backing)
    target, _, kind, _ = struct.unpack_from("<IhbB", kernel, 0xbcfb4 + 94 * 8)
    assert (target, kind) == (0x200aa89c, 6)
    frame = query_cpu.context_save()
    inputs = (UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6)
    exchanges = []
    child = companion = 0
    for _ in range(9):
        handle, operation = calls[-1]
        arguments = tuple(cpu.reg_read(reg) for reg in inputs)
        exchanges.append(dict(handle=handle, operation=operation, arguments=arguments))
        if child and (handle, operation) == (child, 35):
            assert arguments == (4, 255, 1)
            transfer_worker_schedule(provider_kernel, kernel, child, arguments[1], arguments[2])
            status = 0
        elif child:
            assert (handle, operation) == (child, 95 if backing else 92)
            payload = backing or b"Worker_0_0"
            assert arguments[1:] == (len(payload), 0)
            assert cpu.mem_read(arguments[0], len(payload)) == payload
            exchanges[-1]["payload"] = payload.decode("ascii")
            break
        elif (handle, operation) == (1, 24):
            assert arguments[:2] == (len("Worker_0_0"), len(backing))
            child, companion = allocate_worker_objects(provider_kernel, arguments[0], arguments[1])
            cpu.reg_write(UC_ARM_REG_R3, child)
            cpu.reg_write(UC_ARM_REG_R5, companion)
            status = 0
        elif (handle, operation) == (4, 94):
            dest, size, offset = arguments
            assert offset == 0 and (size == len(backing) if dest else size == 0)
            query_cpu.context_restore(frame)
            query_cpu.mem_write(0x10000, struct.pack("<3I", *arguments))
            query_cpu.reg_write(UC_ARM_REG_R2, 0x10004)
            query_cpu.reg_write(UC_ARM_REG_R3, 0x10008)
            if dest:
                # The stock copy helper reports remaining bytes through its count slot.
                query_cpu.emu_start(target, 0x200aa9a0, count=256)
                assert query_cpu.reg_read(UC_ARM_REG_PC) == 0x200aa9a0
                assert query_cpu.reg_read(UC_ARM_REG_R1) == 0x10500
                copy_frame = query_cpu.reg_read(UC_ARM_REG_SP)
                assert query_cpu.mem_read(copy_frame, 4) == struct.pack("<I", dest)
                assert query_cpu.mem_read(copy_frame + 8, 4) == struct.pack("<I", 0x10004)
                assert 0x4d000 <= dest <= 0x5d000 - size
                cpu.mem_write(dest, bytes(query_cpu.mem_read(0x10500, size)))
                query_cpu.mem_write(0x10004, bytes(4))
                query_cpu.reg_write(UC_ARM_REG_R0, 0)
                target_pc = 0x200aa9a4
            else:
                target_pc = target
            query_cpu.emu_start(target_pc, 0x11000, count=256)
            assert query_cpu.reg_read(UC_ARM_REG_PC) == 0x11000
            status = query_cpu.reg_read(UC_ARM_REG_R0)
            assert status == (0 if backing else 135)
            outputs = struct.unpack("<3I", query_cpu.mem_read(0x10000, 12))
            for reg, value in zip(inputs, outputs, strict=True):
                cpu.reg_write(reg, value)
        else:
            status = 0
            assert handle == 4
            if operation == 45:
                assert stack["lower"] <= arguments[0] <= stack["upper"] - 8
                cpu.mem_write(arguments[0], struct.pack("<II", 0, 23000))
            elif operation == 104:
                cpu.reg_write(UC_ARM_REG_R3, stack["lower"])
                cpu.reg_write(UC_ARM_REG_R5, stack["upper"])
            elif operation == 34:
                cpu.reg_write(UC_ARM_REG_R3, 255)
                cpu.reg_write(UC_ARM_REG_R5, 1)
            else:
                raise AssertionError(f"unexpected constructor operation {operation}")
        exchanges[-1]["status"] = status
        cpu.reg_write(UC_ARM_REG_R0, status)
        previous = len(calls)
        cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0xffffffff, count=20000)
        assert len(calls) == previous + 1
    assert calls == [(4, 94)] * (2 if backing else 1) + [(4, 45), (4, 104), (4, 34), (1, 24), (child, 35), (child, 95 if backing else 92)]
    return dict(backing=backing.decode("ascii"), child=child, companion=companion, exchanges=exchanges)
