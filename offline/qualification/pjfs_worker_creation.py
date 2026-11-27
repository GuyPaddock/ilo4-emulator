"""PJFS worker creation under two possible initial task-file bindings."""

import struct

from unicorn import UC_ERR_INSN_INVALID, Uc, UcError
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                               UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_SP)

from paged_namespace import inline_pjfs_record
from verify_processor_query import lookup_service, make_service_machine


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


def call_worker_service(cpu: Uc, kernel: bytes, operation: int, arguments: tuple[int, int, int, int]) -> int:
    """Execute the admitted task service with four handler arguments and retain guest memory effects."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xbcfb4 + operation * 8)
    assert (target, adapter, kind) == {
        6: (0x200a8920, 5, 4), 7: (0x200a8bec, 6, 4), 8: (0x200a8c30, 7, 4), 33: (0x200ab8f0, 17, 6), 35: (0x200ab61c, 18, 6),
        104: (0x200ac7c0, 6, 6), 105: (0x200ac778, 2, 6), 141: (0x200ad27c, 2, 6),
        57: (0x200ab450, 5, 6), 116: (0x200a5904, 4, 6), 133: (0x200a6550, 5, 5),
        92: (0x200aa484, 30, 6), 95: (0x200aa730, 30, 6),
    }[operation]
    saved = cpu.context_save()
    try:
        registers = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
        for register, value in zip(registers, arguments, strict=True):
            cpu.reg_write(register, value)
        cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(target, 0x11000, count=1024)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
        status = cpu.reg_read(UC_ARM_REG_R0)
    finally:
        cpu.context_restore(saved)
    return status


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
    status = call_worker_service(cpu, kernel, 35, (child_record, parent_record, priority, share))
    assert status == 0 and cpu.mem_read(parent + 0x9c, 4) == bytes(4)
    assert cpu.mem_read(child_state + 0x94, 12) == struct.pack("<III", priority, 0, share)


def submit_worker_metadata(cpu: Uc, kernel: bytes, child: int, operation: int,
                           arguments: tuple[int, ...]) -> int:
    """Run the metadata handler against the current provider namespace and child record."""
    current = int.from_bytes(cpu.mem_read(0x203b5b4c, 4), "little")
    space = int.from_bytes(cpu.mem_read(current + 0x78, 4), "little")
    assert space == 0x40000 and cpu.mem_read(space, 4) == bytes(4)
    assert cpu.mem_read(space + 8, 4) == struct.pack("<I", 1)
    record = 0x40400 + (child - 1) * 64
    task = int.from_bytes(cpu.mem_read(record + 16, 4), "little")
    before = bytes(cpu.mem_read(task, 700))
    cpu.mem_write(0x10100, struct.pack("<3I", *arguments))
    status = call_worker_service(cpu, kernel, operation, (record, 0x10100, 0x10104, 0x10108))
    assert status == 97 and cpu.mem_read(task, len(before)) == before
    assert cpu.mem_read(0x10100, 12) == struct.pack("<3I", *arguments)
    return status


def query_provider_region(cpu: Uc, provider: Uc, image: bytes, kernel: bytes, handle: int,
                          record_address: int | None = None) -> dict[str, int]:
    """Resolve a provider boot binding and return the native region bounds to libc."""
    metadata = 0x16596fc
    translate = metadata - 0x3d85000
    partitions = struct.unpack_from("<I", image, metadata + 4)[0]
    partition = translate + partitions + 12 * 64
    count, regions = struct.unpack_from("<II", image, partition + 4)
    objects = struct.unpack_from("<I", image, partition + 20)[0]
    kind, owner, index = struct.unpack_from("<3I", image, translate + objects + (handle - 1) * 32)
    assert (kind, owner) == (3, 12) and index < count
    source_kind, _, base, length, segment = struct.unpack_from("<5I", image, translate + regions + index * 32)
    assert source_kind in (0, 1) and (source_kind == 0) == (segment == 0xffffffff) and length > 0
    record = inline_pjfs_record(handle) if record_address is None else record_address
    header = struct.pack("<I", handle << 6 | 4)
    bounds = struct.pack("<II", base, base + length - 1)
    empty = struct.pack("<I", handle << 6) + bytes(60)
    if bytes(provider.mem_read(record, 64)) in (bytes(64), empty):
        provider.mem_write(record, header)
        provider.mem_write(record + 24, bounds)
    assert provider.mem_read(record, 4) == header and provider.mem_read(record + 24, 8) == bounds
    status = call_worker_service(provider, kernel, 7, (record, 0x10100, 0x10104, 0))
    lower, upper = struct.unpack("<II", provider.mem_read(0x10100, 8))
    assert status == 0 and (lower, upper) == (base, base + length - 1)
    cpu.reg_write(UC_ARM_REG_R0, status)
    cpu.reg_write(UC_ARM_REG_R3, lower)
    cpu.reg_write(UC_ARM_REG_R5, upper)
    return dict(handle=handle, index=index, base=lower, end=upper)


def probe_worker_creation(cpu: Uc, provider_kernel: Uc, image: bytes, kernel: bytes, backing: bytes, stack: dict[str, int],
                          calls: list[tuple[int, int]], use_provider_query: bool, heap_block: int) -> dict[str, object]:
    """Follow the constructor under a specified task-file binding through scheduling cleanup after a rejected metadata write.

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
    # Compare the first query in the recorded provider space at the same
    # handler entry. The separate constructor experiment retains its baseline.
    current = int.from_bytes(provider_kernel.mem_read(0x203b5b4c, 4), "little")
    space = int.from_bytes(provider_kernel.mem_read(current + 0x78, 4), "little")
    header = bytes(provider_kernel.mem_read(space, 12))
    assert struct.unpack("<3I", header) == (0, 0, 1)
    query_cpu.mem_write(0x10600, header)
    query_cpu.reg_write(UC_ARM_REG_R2, 0x10004)
    query_cpu.reg_write(UC_ARM_REG_R3, 0x10008)
    query_cpu.emu_start(target, 0x11000, count=256)
    assert query_cpu.reg_read(UC_ARM_REG_PC) == 0x11000
    provider_query_status = query_cpu.reg_read(UC_ARM_REG_R0)
    assert provider_query_status == (97 if backing else 135)
    assert query_cpu.mem_read(0x10000, 12) == bytes(12)
    if use_provider_query:
        assert backing and calls == [(4, 94)]
        assert all(cpu.reg_read(reg) == 0 for reg in (UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6))
        cpu.reg_write(UC_ARM_REG_R0, provider_query_status)
        cpu.ctl_flush_tb()
        cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0x17b86f4, count=20000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x17b86f4 and cpu.reg_read(UC_ARM_REG_R0) == heap_block
        cpu.emu_start(0x17b86f4, 0x1347c, count=20000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x1347c
        constructor_result = cpu.reg_read(UC_ARM_REG_R0)
        cpu.emu_start(0x1347c, 0xffffffff, count=20000)
        assert calls == [(4, 94), (10, 7)]
        queried = []
        while calls[-1][1] == 7:
            assert len(queried) < 128
            queried.append(query_provider_region(cpu, provider_kernel, image, kernel, calls[-1][0]))
            previous = len(calls)
            cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0xffffffff, count=20000)
            assert len(calls) == previous + 1
        assert calls == [(4, 94)] + [(handle, 7) for handle in (*range(10, 40), 26)] + [(5, 152)]
        packet = cpu.reg_read(UC_ARM_REG_R3)
        kind, source, size, progress = struct.unpack("<4I", cpu.mem_read(packet, 16))
        assert kind == 65 and progress == 0 and 0 < size < 128
        command = bytes(cpu.mem_read(source, size))
        assert command.startswith(b"procure name=MRC0000 ")
        saved = provider_kernel.context_save()
        try:
            provider_kernel.reg_write(UC_ARM_REG_SP, 0x11f00)
            provider_kernel.reg_write(UC_ARM_REG_LR, 0x11000)
            directory_status = lookup_service(provider_kernel, command)
        finally:
            provider_kernel.context_restore(saved)
        assert directory_status == 138
        assert struct.unpack("<4I", cpu.mem_read(packet + 16, 16)) == (0, 0, 0, 0)
        cpu.mem_write(packet + 20, struct.pack("<I", directory_status))
        cpu.reg_write(UC_ARM_REG_R0, 0)
        try:
            cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0xffffffff, count=20000)
        except UcError as error:
            if error.errno != UC_ERR_INSN_INVALID:
                raise
        else:
            raise AssertionError("expected the PJFS missing-service instruction trap")
        assert constructor_result == 97 and len(calls) == 33
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x17a3ee0
        assert cpu.mem_read(0x17a3ee0, 4) == struct.pack("<I", 0xe7ffffff)
        return dict(regions=queried, service="MRC0000", directory_status=directory_status, backing=backing.decode("ascii"), provider_query_status=provider_query_status,
                    released_block=heap_block, constructor_result=constructor_result,
                    calls=calls, pc=cpu.reg_read(UC_ARM_REG_PC))
    query_cpu.mem_write(0x10600, bytes(12))
    inputs = (UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6)
    exchanges = []
    child = companion = 0
    for _ in range(12):
        handle, operation = calls[-1]
        arguments = tuple(cpu.reg_read(reg) for reg in inputs)
        exchanges.append(dict(handle=handle, operation=operation, arguments=arguments))
        if child and (handle, operation) == (child, 35) and calls.count((child, 35)) == 1:
            assert arguments == (4, 255, 1)
            transfer_worker_schedule(provider_kernel, kernel, child, arguments[1], arguments[2])
            status = 0
        elif child and operation in (92, 95):
            assert (handle, operation) == (child, 95 if backing else 92)
            payload = backing or b"Worker_0_0"
            assert arguments[1:] == (len(payload), 0)
            assert cpu.mem_read(arguments[0], len(payload)) == payload
            exchanges[-1]["payload"] = payload.decode("ascii")
            status = submit_worker_metadata(provider_kernel, kernel, child, operation, arguments)
        elif child and (handle, operation) == (child, 33):
            assert arguments == (0, 0, 0)
            record = 0x40400 + (child - 1) * 64
            status = call_worker_service(provider_kernel, kernel, 33, (record, *arguments))
            assert status == 0
        elif child and (handle, operation) == (child, 35):
            assert arguments == (4, 0, 0)
            record = 0x40400 + (child - 1) * 64
            parent = 0x40400 + (arguments[0] - 1) * 64
            status = call_worker_service(provider_kernel, kernel, 35, (record, parent, 0, 0))
            assert status == 0 and provider_kernel.mem_read(0x5d09c, 4) == struct.pack("<I", 1)
            assert provider_kernel.mem_read(0x5c094, 12) == bytes(12)
        elif child:
            assert (handle, operation) == (1, 0) and arguments == (3, 0, companion)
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
    assert calls[-3:] == [(child, 33), (child, 35), (1, 0)]
    assert calls[:-3] == [(4, 94)] * (2 if backing else 1) + [(4, 45), (4, 104), (4, 34), (1, 24), (child, 35), (child, 95 if backing else 92)]
    return dict(backing=backing.decode("ascii"), provider_query_status=provider_query_status,
                child=child, companion=companion, exchanges=exchanges)
