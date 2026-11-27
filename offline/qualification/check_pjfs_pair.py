"""Replay PJFS registration and delivery of the client and server endpoint references."""

import argparse
import ctypes
import gzip
import hashlib
import json
import struct
from collections.abc import Callable
from io import StringIO
from pathlib import Path
from typing import Literal, TextIO

from unicorn import UC_ARCH_ARM, UC_ERR_FETCH_PROT, UC_HOOK_CODE, UC_HOOK_INTR, UC_MODE_ARM, Uc, UcError
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R11, UC_ARM_REG_R12, UC_ARM_REG_CPSR, UC_ARM_REG_SP, UC_CPU_ARM_926, UC_CPU_ARM_1176)

from check_child_frame import run_frame
from child_association import enter_task_supervisor
from filesystem_reply import FilesystemReply, initialize_indexed_space, transfer_endpoint
from health_lifecycle import Trace, map_partition, startup
from paged_namespace import PagedNamespace, inline_pjfs_record
from pjfs_board_memory import check_sram_registration, initialize_cache_geometry, supply_experimental_pages
from pjfs_worker_creation import call_worker_service, probe_worker_creation, query_provider_region
from stock_tail import IMAGE_HASH
from verify_processor_query import initialize_service_directory, load_kernel, lookup_service, make_service_machine


def allocate_provider_semaphore(broker_cpu: Uc, kernel: bytes, operation: int, initial_count: int,
                                record_for: Callable[[int], int] = inline_pjfs_record) -> int:
    """Run the stock service and check the allocated object's identity, type and count."""
    entry, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xbcfb4 + operation * 8)
    assert (adapter, kind) == ((7 if operation == 93 else 4), 3)
    saved = broker_cpu.context_save()
    try:
        broker_cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
        broker_cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        broker_cpu.reg_write(UC_ARM_REG_R0, 0x10800)
        broker_cpu.reg_write(UC_ARM_REG_R1, 0x10110 if operation == 93 else initial_count)
        broker_cpu.reg_write(UC_ARM_REG_R2, 0x10110)
        broker_cpu.emu_start(entry, 0x11000, count=2048)
        assert broker_cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and broker_cpu.reg_read(UC_ARM_REG_R0) == 0
        value = int.from_bytes(broker_cpu.mem_read(0x10110, 4), "little")
        record = record_for(value)
        assert broker_cpu.mem_read(record, 4) == struct.pack("<I", value << 6 | 9)
        assert broker_cpu.mem_read(record + 24, 8) == struct.pack("<II", 2 if operation == 93 else 1, initial_count)
    finally:
        broker_cpu.context_restore(saved)
    return value


def allocate_pair(cpu: Uc, kernel: bytes, first_handle: int, limit: int, is_initialized: bool) -> tuple[int, int]:
    """Allocate the first pair from the modeled free suffix of the provider table."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 58)
    assert (adapter, kind) == (24, 3)
    space = 0x40000
    if not is_initialized:
        initialize_indexed_space(cpu, space, tuple(range(first_handle, limit + 1)))
    first = space + 0x400 + (first_handle - 1) * 64
    second = first + 64
    assert cpu.mem_read(space + 0x34, 4) == struct.pack("<I", first)
    cpu.mem_write(0x10478, struct.pack("<I", space))
    cpu.mem_write(0x10810, struct.pack("<I", space))
    cpu.reg_write(UC_ARM_REG_R0, 0x10800)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
    cpu.reg_write(UC_ARM_REG_R1, 0x10000)
    cpu.reg_write(UC_ARM_REG_R3, 0)
    cpu.reg_write(UC_ARM_REG_R2, 0x10004)
    cpu.emu_start(target, 0x11000, count=2048)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
    handles = struct.unpack("<II", cpu.mem_read(0x10000, 8))
    assert handles == (first_handle, first_handle + 1)
    assert cpu.mem_read(space + 0x34, 4) == struct.pack("<I", second + 64 if limit > first_handle + 1 else 0)
    for handle, record, peer in zip(handles, (first, second), (second, first), strict=True):
        assert cpu.mem_read(record, 4) == struct.pack("<I", handle << 6 | 2)
        assert cpu.mem_read(record + 16, 4) == struct.pack("<I", peer)
    return handles


def replay(image: bytes, kernel: bytes, first_handle: int, stream: TextIO, query: bytes, broker_stream: TextIO,
           replies: list[FilesystemReply], setup_limit: int | None = None, boot_prefix: bool = False,
           worker_backing: bytes | None = None, use_provider_query: bool = False) -> dict:
    """Follow the provider from its connection-table initializer through server-reference publication."""
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    offset = 0x16596fc
    table = struct.unpack_from("<I", image, offset + 4)[0]
    trace = Trace(stream, {"instruction", "kernel", "task"}, 180000 if boot_prefix else 20000)
    broker_cpu = initialize_service_directory(kernel)
    broker_trace = Trace(broker_stream, {"instruction", "task"}, 50000)
    broker_trace.task = "filesystem-broker"
    broker_trace.attach(broker_cpu)
    broker_cpu.ctl_flush_tb()
    boot_evidence: dict[str, object] = {}
    if boot_prefix:
        assert setup_limit is not None
        initialize_indexed_space(broker_cpu, 0x40000, tuple(range(first_handle - 5, setup_limit + 1)))
        broker_cpu.mem_write(0x10478, struct.pack("<I", 0x40000))
        broker_cpu.mem_write(0x10810, struct.pack("<I", 0x40000))
        trace.task = "PJFS-initial"
        prefix = startup(image, trace, explore=True, reject_region=True, probe_clocks=True, boot_stack_reserve=0,
                         partition=12, application_cpu=cpu,
                         allocate_initial_semaphore=lambda: allocate_provider_semaphore(broker_cpu, kernel, 93, 0))
        boundary = prefix["boundary"]
        assert prefix["stop"] == "kernel interface" and (boundary["r0"], boundary["r1"]) == (4, 116)
        current = cpu.reg_read(UC_ARM_REG_R4)
        assert current and cpu.mem_read(current + 228, 4) == struct.pack("<I", 4)
        boot_evidence = dict(stop=prefix["pc"], task_record=current, initial_stack=boundary["initial_stack"],
                             semaphores=sorted(boundary["allocated_semaphores"]), assumptions=boundary["exploratory_assumptions"])
        # Reserve the caller's local frame on the declared stack at the explicit handoff.
        frame = cpu.reg_read(UC_ARM_REG_SP) - 256
        assert boundary["initial_stack"]["lower"] + 1024 <= frame < boundary["initial_stack"]["upper"] - 232
        cpu.reg_write(UC_ARM_REG_SP, frame)
    else:
        trace.task = "PJFS-registration"
        map_partition(cpu, image, offset - 0x3d85000, table, 12)
        frame = 0x4001000
        cpu.mem_map(frame - 4096, 8192, 3)
        cpu.reg_write(UC_ARM_REG_SP, frame)
        trace.attach(cpu)
        cpu.emu_start(0x17a0240, 0x17a0250, count=32)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x17a0250
    trace.task = "PJFS-registration"
    assert cpu.mem_read(0x17d8740, 4) == struct.pack("<I", 5)
    pairs: list[tuple[int, int]] = []
    sends: list[int] = []

    semaphores: list[dict[str, int]] = []
    constructor_calls: list[tuple[int, int]] = []

    def service(machine: Uc, interrupt: int, data: object) -> None:
        """Adapt the native pair result to the two return registers used by libc."""
        handle = machine.reg_read(UC_ARM_REG_R0)
        operation = machine.reg_read(UC_ARM_REG_R1)
        trace.record("kernel", machine.reg_read(UC_ARM_REG_PC), handle, operation)
        if "heap_block" in boot_evidence:
            assert interrupt == 2
            constructor_calls.append((handle, operation))
            machine.emu_stop()
            return
        if (interrupt, handle, operation) == (2, 5, 152):
            sends.append(machine.reg_read(UC_ARM_REG_R3))
            machine.emu_stop()
            return
        if setup_limit is not None and len(sends) == 4 and pairs:
            if (handle, operation) not in ((1, 93), (1, 85)):
                raise AssertionError(f"unmodeled provider setup service {(handle, operation)}")
            initial_count = machine.reg_read(UC_ARM_REG_R3) if operation == 85 else 0
            value = allocate_provider_semaphore(broker_cpu, kernel, operation, initial_count)
            machine.reg_write(UC_ARM_REG_R0, 0)
            machine.reg_write(UC_ARM_REG_R3, value)
            semaphores.append(dict(operation=operation, handle=value, count=initial_count))
            return
        assert not pairs and (interrupt, handle, operation) == (2, 1, 58)
        assert (machine.reg_read(UC_ARM_REG_R3), machine.reg_read(UC_ARM_REG_R5)) == (0, 0)
        pairs.append(allocate_pair(broker_cpu, kernel, first_handle, setup_limit or first_handle + 1, boot_prefix))
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_R3, pairs[0][0])
        machine.reg_write(UC_ARM_REG_R5, pairs[0][1])

    cpu.hook_add(UC_HOOK_INTR, service)
    cpu.emu_start(0x10aa8, 0x130b4, count=32)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x130b4
    # The preceding region table depends on PJFS boot bindings. Select the second loop explicitly.
    cpu.emu_start(0x1319c, 0xffffffff, count=10000)
    assert len(sends) == 1
    initial = sends[-1]
    kind, pointer, length, _ = struct.unpack("<4I", cpu.mem_read(initial, 16))
    assert kind == 65 and length < 128
    server_query = bytes(cpu.mem_read(pointer, length))
    assert server_query.startswith(b"procure name=PJFSServerConnection ")
    missing = lookup_service(broker_cpu, server_query)
    assert missing == 138
    cpu.mem_write(initial + 20, struct.pack("<I", missing))
    cpu.reg_write(UC_ARM_REG_R0, 0)
    cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0x13114, count=10000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x13114
    frame = cpu.reg_read(UC_ARM_REG_SP)
    cpu.emu_start(0x13114, 0x17a359c, count=20000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x17a359c and len(pairs) == 1
    assert cpu.mem_read(frame, 8) == struct.pack("<2I", *pairs[0])
    descriptor = cpu.reg_read(UC_ARM_REG_R0)
    words = struct.unpack("<4I", cpu.mem_read(descriptor, 16))
    assert words == (130, pairs[0][0], 0, 0)
    command = cpu.reg_read(UC_ARM_REG_R1)
    prefix = b"reglink name=PJFSClientConnection "
    assert cpu.mem_read(command, len(prefix)) == prefix
    # At the allocator entry, the boot-prefix run has a live libc heap.
    cpu.emu_start(0x17a359c, 0x17b8614, count=64)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x17b8614
    assert (cpu.reg_read(UC_ARM_REG_R0), cpu.reg_read(UC_ARM_REG_R1)) == (12, 16)
    if boot_prefix:
        cpu.emu_start(0x17b8614, 0xffffffff, count=20000)
        scratch = sends[-1]
        assert 0x4d000 <= scratch <= 0x5d000 - 192
    else:
        scratch = 0x4100000
        cpu.mem_map(scratch, 4096, 3)
        cpu.reg_write(UC_ARM_REG_R0, scratch)
        cpu.emu_start(cpu.reg_read(UC_ARM_REG_LR), 0xffffffff, count=2048)
    assert sends == [initial, scratch]
    packet = list(struct.iter_unpack("<4I", cpu.mem_read(scratch, 48)))
    assert packet[0][:2] == (1, command)
    assert packet[1] == (66, first_handle, 0, 0) and packet[2] == (128, 0, 0, 0)
    def next_message(status: int) -> tuple[bytes, tuple[int, int, int, int]]:
        """Deliver the broker status and follow the provider to its next send."""
        assert status == 0
        registration = sends[-1]
        assert not boot_prefix or 0x4d000 <= registration <= 0x5d000 - 192
        cpu.mem_write(registration + 36, struct.pack("<I", status))
        cpu.reg_write(UC_ARM_REG_R0, 0)
        if boot_prefix:
            cpu.ctl_flush_tb()
        cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0x17b86f4, count=2048)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x17b86f4 and cpu.reg_read(UC_ARM_REG_R0) == registration
        # The boot-prefix run executes free and calloc. Other fixtures model the pair.
        previous = len(sends)
        cpu.emu_start(0x17b86f4 if boot_prefix else cpu.reg_read(UC_ARM_REG_LR), 0x17b8614, count=10000)
        if len(sends) == previous:
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x17b8614
            assert (cpu.reg_read(UC_ARM_REG_R0), cpu.reg_read(UC_ARM_REG_R1)) == (12, 16)
            if boot_prefix:
                cpu.emu_start(0x17b8614, 0xffffffff, count=20000)
            else:
                cpu.mem_write(scratch, bytes(192))
                cpu.reg_write(UC_ARM_REG_R0, scratch)
                cpu.emu_start(cpu.reg_read(UC_ARM_REG_LR), 0xffffffff, count=4096)
        assert len(sends) == previous + 1
        packet_address = sends[-1]
        kind, pointer, length, _ = struct.unpack("<4I", cpu.mem_read(packet_address, 16))
        assert kind in (1, 65) and 0 < length < 128
        return bytes(cpu.mem_read(pointer, length)), struct.unpack("<4I", cpu.mem_read(packet_address + 16, 16))

    def publish_server(status: int, row: tuple[int, int, int, int]) -> dict[str, object] | None:
        """Deliver the server reference and execute the provider's selected startup path."""
        handle = row[1]
        address = sends[-1]
        status_row, indirect = struct.iter_unpack("<4I", cpu.mem_read(address + 16, 32))
        assert status_row == (0, 0, 0, 0) and indirect[0] == 5
        assert struct.unpack("<4I", cpu.mem_read(indirect[1], 16)) == (130, 0, 0, 0)
        cpu.mem_write(indirect[1], struct.pack("<4I", *row))
        cpu.mem_write(address + 20, struct.pack("<I", status))
        cpu.reg_write(UC_ARM_REG_R0, 0)
        cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0x10ab4, count=10000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x10ab4
        assert cpu.mem_read(0x3c09c, 4) == struct.pack("<I", handle)
        if setup_limit is not None:
            cpu.emu_start(0x10a74, 0x10a9c, count=64)
            # Execute the resource-initialization call with stock arguments, omitting the preceding log call.
            cpu.emu_start(0x10ad0, 0x17a5678, count=100000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x17a5678 and cpu.reg_read(UC_ARM_REG_LR) == 0x1347c
            priority, entry, stack_size, name_address = (cpu.reg_read(reg) for reg in
                                                        (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
            worker_name = bytes(cpu.mem_read(name_address, 32)).split(bytes(1))[0].decode("ascii")
            assert (worker_name, priority, entry, stack_size) == ("Worker_0_0", 127, 0x14630, 4096)
            assert [item["operation"] for item in semaphores] == [93, 93, 93, 93, 85]
            record = 0x45580
            assert cpu.mem_read(record + 64, 4) == struct.pack("<I", handle)
            cpu.emu_start(0x17a5678, 0x17b85e8, count=2048)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x17b85e8 and cpu.reg_read(UC_ARM_REG_R0) == stack_size + 316
            if boot_prefix:
                return_pc = cpu.reg_read(UC_ARM_REG_LR)
                cpu.emu_start(0x17b85e8, return_pc, count=20000)
                block = cpu.reg_read(UC_ARM_REG_R0)
                assert cpu.reg_read(UC_ARM_REG_PC) == return_pc and 0x4d000 <= block <= 0x5d000 - 4412
                boot_evidence.update(heap_block=block, heap_bytes=4412, return_pc=return_pc)
                cpu.emu_start(return_pc, 0xffffffff, count=20000)
                assert constructor_calls == [(4, 94)]
                boot_evidence.update(next_service=constructor_calls[0], next_pc=cpu.reg_read(UC_ARM_REG_PC))
                if worker_backing is not None:
                    boot_evidence["creation_probe"] = probe_worker_creation(
                        cpu, broker_cpu, image, kernel, worker_backing, boundary["initial_stack"], constructor_calls, use_provider_query, block)
            return dict(semaphores=semaphores, priority=priority, entry=entry, name=worker_name,
                                            stack_bytes=stack_size, allocation_bytes=stack_size + 316,
                                            endpoint_slot=record + 64, boundary_pc=cpu.reg_read(UC_ARM_REG_PC))
        return None

    broker = check_registered_service(broker_cpu, bytes(cpu.mem_read(command, packet[0][2])), query, packet[1],
                                      first_handle + 100, broker_trace, replies, next_message, publish_server)
    if boot_prefix:
        broker["boot_prefix"] = boot_evidence
    return dict(broker=broker, packet=packet, instructions=trace.count, handles=pairs[0], descriptor=words, service="PJFSClientConnection",
                verb="reglink", entry=0x10aa8, missing=missing, published_slot=0x3c09c, stop=cpu.reg_read(UC_ARM_REG_PC))


def check_registered_service(cpu: Uc, advertisement: bytes, query: bytes,
                             offered: tuple[int, int, int, int], received_handle: int, trace: Trace,
                             replies: list[FilesystemReply],
                             next_message: Callable[[int], tuple[bytes, tuple[int, int, int, int]]],
                             publish_server: Callable[[int, tuple[int, int, int, int]], dict[str, object] | None]) -> dict[str, object]:
    """Register an endpoint and procure it twice using one persistent stock broker."""
    cpu.mem_map(0x20124000, 4096, 3)
    heap = 0x18000
    cpu.mem_map(heap, 4096, 3)
    cpu.reg_write(UC_ARM_REG_SP, 0x11000)
    cpu.emu_start(0x200098b0, 0x200098e0, count=1024)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200098e0
    frame = cpu.reg_read(UC_ARM_REG_SP)
    envelope = frame + 44
    command_row = struct.unpack("<4I", cpu.mem_read(envelope, 16))
    assert command_row == (1, 0x20124870, 1024, 0)
    allocations: list[int] = []

    def allocate(machine: Uc, address: int, size: int, data: object) -> None:
        """Supply distinct fresh blocks for the two registrations."""
        requested = machine.reg_read(UC_ARM_REG_R0)
        assert len(allocations) < 2 and requested == 20
        allocations.append(requested)
        machine.reg_write(UC_ARM_REG_R0, heap + (len(allocations) - 1) * 32)
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    cpu.hook_add(UC_HOOK_CODE, allocate, begin=0x20089530, end=0x20089530)

    provider_space, broker_space, consumer_space = 0x40000, 0x48000, 0x50000
    first = provider_space + 0x400 + (offered[1] - 1) * 64
    endpoint, peer = initialize_indexed_space(cpu, broker_space, (received_handle, received_handle + 1))
    consumer_handles = (298, 299)
    references = initialize_indexed_space(cpu, consumer_space, consumer_handles)
    cpu.mem_map(0x5a000, 4096, 3)

    def dispatch(command: bytes, offer: tuple[int, int, int, int] | None = None) -> int:
        """Model a received envelope and execute its broker dispatch and return."""
        cpu.reg_write(UC_ARM_REG_SP, frame)
        assert cpu.reg_read(UC_ARM_REG_R5) == 0x2012446c
        cpu.emu_start(0x20009990, 0x200099c8, count=2048)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200099c8
        assert struct.unpack("<4I", cpu.mem_read(envelope, 16)) == command_row
        assert struct.unpack("<4I", cpu.mem_read(envelope + 16, 16)) == (4, 0x20124470, 1024, 0)
        assert struct.unpack("<4I", cpu.mem_read(envelope + 11 * 16, 16)) == (128, 0, 0, 0)
        cpu.mem_write(command_row[1], command)
        cpu.mem_write(envelope + 12, struct.pack("<I", len(command)))
        if offer is not None:
            # Execute the transfer routine's type-4 receive conversion on the actual offered row.
            source = 0x10600
            cpu.mem_write(source, struct.pack("<4I", *offer))
            saved = cpu.context_save()
            try:
                cpu.reg_write(UC_ARM_REG_R0, source)
                cpu.reg_write(UC_ARM_REG_R1, envelope + 16)
                cpu.reg_write(UC_ARM_REG_R2, envelope + 32)
                cpu.reg_write(UC_ARM_REG_LR, 0x11000)
                cpu.emu_start(0x200a3174, 0x11000, count=128)
                assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
            finally:
                cpu.context_restore(saved)
            assert struct.unpack("<4I", cpu.mem_read(envelope + 16, 16)) == (2, 0, 0, 0)
            assert struct.unpack("<4I", cpu.mem_read(envelope + 32, 16)) == (4, 0x20124470, 1024, 0)
            transfer_endpoint(cpu, 0x200a31ec, provider_space, source, broker_space, envelope + 16)
            index = offer[1] - offered[1]
            assert index in (0, 1)
            assert struct.unpack("<4I", cpu.mem_read(envelope + 16, 16)) == (2, received_handle + index, 0, 1)
            assert struct.unpack("<4I", cpu.mem_read(source, 16)) == (*offer[:3], 1)
            assert cpu.mem_read(first + 64 * index, 4) == struct.pack("<I", offer[1] << 6)
            assert cpu.mem_read(endpoint, 4) == struct.pack("<I", received_handle << 6 | 2)
            other = first + 64 if index == 0 else peer
            assert cpu.mem_read(endpoint + 16, 4) == struct.pack("<I", other)
            assert cpu.mem_read(other + 16, 4) == struct.pack("<I", endpoint)
        cpu.emu_start(0x200099fc, 0x20009a58, count=8192)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x20009a58
        slot = cpu.reg_read(UC_ARM_REG_R6)
        assert slot == envelope + (32 if offer is not None else 16)
        status = struct.unpack("<I", cpu.mem_read(slot + 4, 4))[0]
        assert status == cpu.reg_read(UC_ARM_REG_R0)
        return status

    assert query.startswith(b"procure name=PJFSClientConnection ")
    assert dispatch(query) == 138
    # The broker counts populated receive descriptors by their fourth word.
    status = dispatch(advertisement, offered)
    assert status == 0 and allocations == [20]
    expected = (131, received_handle, 0, 0)
    assert struct.unpack("<4I", cpu.mem_read(heap + 4, 16)) == expected
    server_advertisement, server_offer = next_message(status)
    assert server_advertisement.startswith(b"reglink name=PJFSServerConnection ")
    assert server_offer == (66, offered[1] + 1, 0, 0)
    server_status = dispatch(server_advertisement, server_offer)
    assert server_status == 0 and allocations == [20, 20]
    provider_query, status_row = next_message(server_status)
    assert provider_query.startswith(b"procure name=PJFSServerConnection ") and status_row == (0, 0, 0, 0)
    provider_status = dispatch(provider_query)
    assert provider_status == 0
    response = struct.unpack("<4I", cpu.mem_read(envelope + 32, 16))
    assert response == (131, received_handle + 1, 0, 0)
    destination = 0x10620
    cpu.mem_write(destination, struct.pack("<4I", 130, 0, 0, 0))
    transfer_endpoint(cpu, 0x200a3284, broker_space, envelope + 32, provider_space, destination)
    provider_row = struct.unpack("<4I", cpu.mem_read(destination, 16))
    handle = provider_row[1]
    assert provider_row == (130, handle, 0, 1) and handle in (offered[1], offered[1] + 1, offered[1] + 2)
    record = first + (handle - offered[1]) * 64
    assert cpu.mem_read(record, 4) == struct.pack("<I", handle << 6 | 1)
    assert cpu.mem_read(record + 32, 4) == struct.pack("<I", peer)
    setup = publish_server(provider_status, provider_row)
    results = []
    for handle, reference in zip(consumer_handles, references, strict=True):
        assert dispatch(query) == 0
        reply = struct.unpack("<4I", cpu.mem_read(envelope + 32, 16))
        assert reply == expected
        if handle == consumer_handles[0]:
            replies.append(FilesystemReply(query, bytes(cpu.mem_read(provider_space, 0x10000)),
                                          reply, endpoint, peer))
        # HEALTH's startup checks the nested receive descriptor before observing the command.
        destination = 0x10620
        cpu.mem_write(destination, struct.pack("<4I", 130, 0, 0, 0))
        transfer_endpoint(cpu, 0x200a3284, broker_space, envelope + 32, consumer_space, destination)
        assert struct.unpack("<4I", cpu.mem_read(destination, 16)) == (130, handle, 0, 1)
        assert cpu.mem_read(reference, 4) == struct.pack("<I", handle << 6 | 1)
        assert cpu.mem_read(reference + 32, 4) == struct.pack("<I", endpoint)
        results.append(reply)
    assert dispatch(query.replace(b"PJFSClientConnection", b"MissingConnection")) == 138
    outcome = dict(instruction_events=trace.count, before_registration=138, registration=status, replies=results, missing_name=138,
                received_handle=received_handle, provider_reference=provider_row[1], provider_receive_row=provider_row,
                provider_lookup_status=provider_status, consumer_references=consumer_handles, modeled_heap_allocations=allocations)
    if setup is not None:
        outcome["provider_setup"] = setup
    return outcome


def verify_broker_route(kernel: bytes, verb: str, target: int) -> None:
    """Follow the stock command switch to handler entry using a modeled receive buffer."""
    cpu = make_service_machine(kernel, None)
    envelope, buffer = 0x10800, 0x10100
    command = f"{verb} name=PJFSClientConnection".encode("ascii") + bytes(1)
    cpu.mem_write(buffer, command)
    cpu.mem_write(envelope + 4, struct.pack("<I", buffer))
    cpu.mem_write(envelope + 12, struct.pack("<I", len(command)))
    cpu.reg_write(UC_ARM_REG_R0, envelope)
    cpu.emu_start(0x20009784, target, count=2048)
    assert cpu.reg_read(UC_ARM_REG_PC) == target
    assert cpu.reg_read(UC_ARM_REG_R0) == buffer + len(verb) + 1
    assert cpu.reg_read(UC_ARM_REG_R1) == envelope + 16
    if verb == "reglink":
        assert cpu.reg_read(UC_ARM_REG_R2) == 1


def dispatch_initial_service(provider: Uc, guest: Uc, handler: int, admitted: bool = False,
                             instruction_limit: int = 4096) -> int:
    """Check PJFS syscall dispatch through the normal vector and user return."""
    entered = []

    def observe(machine: Uc, address: int, size: int, data: object) -> None:
        """Record dispatch to the expected service body."""
        entered.append(address)

    saved = provider.context_save()
    hook = provider.hook_add(UC_HOOK_CODE, observe, begin=handler, end=handler)
    try:
        _, pc, sp, lr, user_status = enter_task_supervisor(provider, guest)
        provider.emu_start(0x20001008, pc, count=instruction_limit)
        assert entered == ([handler] if admitted else [])
        assert provider.reg_read(UC_ARM_REG_PC) == pc and provider.reg_read(UC_ARM_REG_CPSR) == user_status
        assert provider.reg_read(UC_ARM_REG_SP) == sp and provider.reg_read(UC_ARM_REG_LR) == lr
        for reg in range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1):
            guest.reg_write(reg, provider.reg_read(reg))
        status = guest.reg_read(UC_ARM_REG_R0)
    finally:
        provider.hook_del(hook)
        provider.mem_protect(0x200c2000, 4096, 5)
        provider.context_restore(saved)
    return status


def prepare_pjfs_scheduler(cpu: Uc, kernel: bytes, task: int) -> int:
    """Run the stock scheduler to its task switch with one modeled runnable task."""
    saved = cpu.context_save()
    scheduler_stack = 0x11d00
    try:
        cpu.mem_map(0x203b3000, 8192, 3)
        cpu.mem_map(0x203b6000, 4096, 3)
        # This experiment starts with the selected task's priority already applied.
        priority = bytes(cpu.mem_read(task + 0xac, 4))
        assert priority == struct.pack("<I", 127)
        cpu.mem_write(0x200be88c, priority)
        cpu.reg_write(UC_ARM_REG_SP, scheduler_stack)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(0x2009c0fc, 0x11000, count=8192)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
        cpu.reg_write(UC_ARM_REG_R0, task)
        cpu.reg_write(UC_ARM_REG_R1, 0)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(0x2009bb78, 0x11000, count=8192)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
        queue = int.from_bytes(cpu.mem_read(0x203b5b48, 4), "little")
        assert cpu.mem_read(queue, 8) == struct.pack("<II", task, task)
        cpu.reg_write(UC_ARM_REG_R7, struct.unpack_from("<I", kernel, 0xb1d2c)[0])
        cpu.emu_start(0x200b2bf8, 0x200b2c94, count=5000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b2c94
        cpu.mem_protect(0x200c2000, 4096, 3)
        cpu.emu_start(0x2009ee14, 0x200b0a18, count=8192)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b0a18 and cpu.reg_read(UC_ARM_REG_R0) == task
        saved_sp = cpu.reg_read(UC_ARM_REG_SP)
        assert cpu.mem_read(0x200c2eb8, 8) == struct.pack("<II", saved_sp, 0x2009f428)
        return saved_sp
    finally:
        cpu.context_restore(saved)


def dispatch_pjfs_entry_frame(provider: Uc, guest: Uc, pointer: int, lower: int, upper: int) -> dict[str, object]:
    """Complete the eight-row frame and enter PJFS code on the application machine."""
    assert lower <= pointer <= upper - 128
    rows = list(struct.iter_unpack("<4I", guest.mem_read(pointer, 128)))
    assert [row[0] for row in rows] == [257] * 6 + [259, 391]
    assert [row[1] for row in rows[:6]] == [40, 15, 13, 11, 14, 5]
    assert all(row[3] == 0 for row in rows)
    status, entry, sp, fp, lr, r5 = (row[2] for row in rows[:6])
    assert (entry, sp) == (0x105f8, upper)
    provider.mem_write(lower, bytes(guest.mem_read(lower, upper - lower)))
    enter_task_supervisor(provider, guest)
    try:
        provider.emu_start(0x20001008, entry, count=16384)
    except UcError as error:
        # This user VA overlaps non-executable fixture data in the kernel machine.
        # Accept only the fetch at the verified architectural handoff below.
        if error.errno != UC_ERR_FETCH_PROT:
            raise
    assert provider.reg_read(UC_ARM_REG_PC) == entry
    for reg, value in ((UC_ARM_REG_CPSR, status), (UC_ARM_REG_SP, sp), (UC_ARM_REG_LR, lr),
                       (UC_ARM_REG_R11, fp), (UC_ARM_REG_R5, r5)):
        assert provider.reg_read(reg) == value
    completed = list(struct.iter_unpack("<4I", provider.mem_read(pointer, 128)))
    assert [row[3] for row in completed] == [1] * 6 + [3, 1]
    assert completed[6][1:3] == (rows[6][1] + rows[6][2], 0)
    guest.mem_write(lower, bytes(provider.mem_read(lower, upper - lower)))
    guest.reg_write(UC_ARM_REG_CPSR, status)
    for reg in (*range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1), UC_ARM_REG_SP, UC_ARM_REG_LR):
        guest.reg_write(reg, provider.reg_read(reg))
    guest.emu_start(entry, 0xffffffff, count=20000)
    return dict(request=rows, completed=completed, entry=entry, sp=sp, lr=lr)


def dispatch_media_task_service(provider: Uc, guest: Uc, kernel: bytes, child_task: int,
                                stack: tuple[int, int], operation: int, record_for: Callable[[int], int]) -> dict[str, object]:
    """Replay constructor services with the same caller stack and allocated media task."""
    entries = {33: 0x200ab8f0, 46: 0x200abb08, 52: 0x200ac87c, 54: 0x200ac68c,
               57: 0x200ab450, 63: 0x200a4130, 92: 0x200aa484, 105: 0x200ac778,
               116: 0x200a5904, 133: 0x200a6550, 137: 0x200acdcc, 141: 0x200ad27c, 179: 0x200adf24}
    handler = struct.unpack_from("<I", kernel, 0xbcfb4 + 8 * operation)[0]
    assert handler == entries[operation]
    lower, upper = stack
    provider.mem_write(lower, bytes(guest.mem_read(lower, upper - lower)))
    first = guest.reg_read(UC_ARM_REG_R3)
    result: dict[str, object] = {}
    if operation == 92:
        assert (first, guest.reg_read(UC_ARM_REG_R5)) == (0x2cdb8, 13)
        text_page = first & ~4095
        # Mirror the stock file-backed user text page for native copy-in.
        provider.mem_map(text_page, 4096, 5)
        provider.mem_write(text_page, bytes(guest.mem_read(text_page, 4096)))
        entry = 0x18000 + 4 * (text_page >> 12)
        assert provider.mem_read(entry, 4) == bytes(4)
        provider.mem_write(entry, struct.pack("<I", text_page | 0xffa))
    if operation == 179:
        assert lower <= first <= upper - 128
        header = struct.unpack("<4I", guest.mem_read(first, 16))
        size = 16 if header[0] == 384 else 128
        request = list(struct.iter_unpack("<4I", guest.mem_read(first, size)))
        result["request"] = request
    status = dispatch_initial_service(provider, guest, handler, admitted=True)
    assert status == 0
    guest.mem_write(lower, bytes(provider.mem_read(lower, upper - lower)))
    if operation == 92:
        name = bytes(provider.mem_read(child_task + 612, 14))
        assert name == b"uiod_embmedia\x00"
        result["copied_name"] = name[:-1].decode("ascii")
    elif operation == 105:
        bounds = struct.unpack("<II", provider.mem_read(child_task + 0x1ec, 8))
        assert bounds == (0x2000, 0x2ec4)
        result["child_bounds"] = bounds
    elif operation == 179:
        completed = list(struct.iter_unpack("<4I", guest.mem_read(first, size)))
        assert all(row[3] == 1 for row in completed)
        result["completed"] = completed
        if size == 128:
            sp, pc = struct.unpack("<II", provider.mem_read(child_task + 24, 8))
            assert (sp, pc) == (request[2][2], request[1][2]) == (0x2ec0, 0x2c178)
            result.update(child_sp=sp, child_pc=pc)
    elif operation == 52:
        assert provider.mem_read(child_task + 0x38, 4) == struct.pack("<I", 0x2ec4)
    elif operation == 116:
        assert guest.reg_read(UC_ARM_REG_R3) == 287
    elif operation == 63:
        slot = guest.reg_read(UC_ARM_REG_R3)
        record = record_for(slot)
        assert provider.mem_read(record, 4) == struct.pack("<I", slot << 6 | 5)
        result["request_handle"] = slot
    return result


def replay_initial_companion(image: bytes, kernel: bytes, slot: int, stream: TextIO,
                             kernel_stream: TextIO, region_attribute: int | None = None, bind_self: bool = False,
                             initial_priority: int | None = None, initial_file: bytes = b"",
                             sram_directory: Literal["empty", "registered"] | None = None,
                             model_space_owner: bool = False, cpu_model: int | None = None,
                             experimental_pages: int = 0, namespace_selector: int | None = None, boot_pages: int = 5) -> dict[str, object]:
    """Continue the boot-selected PJFS initial task using its kernel-allocated companion."""
    guest = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    if cpu_model is not None:
        assert model_space_owner
        guest.ctl_set_cpu_model(cpu_model)
    provider = initialize_service_directory(kernel, cpu_model)
    trace = Trace(stream, {"instruction", "kernel", "task"}, 180000)
    trace.task = "PJFS-initial"
    paged = namespace_selector is not None
    kernel_trace = Trace(kernel_stream, {"instruction"}, 220000 if paged else (60000 if cpu_model is not None else 40000))
    kernel_trace.task = "PJFS-initial-kernel"
    kernel_trace.attach(provider)
    provider.ctl_flush_tb()
    space, task, stack = 0x40000, 0x10400, 0x11f00
    record_for = inline_pjfs_record
    if namespace_selector is not None:
        assert initial_priority == 255 and (experimental_pages == 2 or namespace_selector == 64)
        namespace = PagedNamespace(provider, space, 0x1c000, 0x900000, namespace_selector, boot_pages)
        for index in reversed(range(boot_pages)):
            namespace.supply(index)
        assert namespace.grow(288) == 0
        namespace.reserve_boot_slots(kernel, 268, slot)
        record_for = namespace.record
    else:
        initialize_indexed_space(provider, space, (slot, *range(269, 289)))
    parent = record_for(4)
    for address, word in ((parent, 4 << 6 | 6), (parent + 16, task), (task + 0x88, parent),
                          (task + 0x78, space), (0x10810, space), (0x203b5b50, space)):
        provider.mem_write(address, struct.pack("<I", word))
    provider.reg_write(UC_ARM_REG_SP, stack)
    provider.reg_write(UC_ARM_REG_R5, task)
    provider.reg_write(UC_ARM_REG_R9, space)
    provider.mem_write(stack + 16, struct.pack("<I", 0x10100))
    provider.emu_start(0x200ab368, 0x200ab3a4, count=3000)
    companion = record_for(slot)
    assert provider.reg_read(UC_ARM_REG_PC) == 0x200ab3a4
    assert provider.mem_read(0x10100, 4) == struct.pack("<I", slot)
    assert provider.mem_read(task + 0x124, 4) == struct.pack("<I", companion)
    if bind_self:
        provider.mem_write(record_for(1), struct.pack("<I", 1 << 6 | 3))
        provider.mem_write(record_for(1) + 16, struct.pack("<I", space))
    if initial_priority is not None:
        assert bind_self and initial_priority in (127, 255)
        if initial_file:
            provider.mem_map(0x5e000, 4096, 3)
            provider.mem_write(0x5e000, initial_file)
            provider.mem_write(task + 0xd0, struct.pack("<II", 0x5e000, len(initial_file)))
        provider.reg_write(UC_ARM_REG_R5, task)
        provider.mem_write(stack + 0x40, struct.pack("<II", initial_priority, 1))
        provider.emu_start(0x200ab22c, 0x200ab240, count=16)
        assert provider.reg_read(UC_ARM_REG_PC) == 0x200ab240
        provider.emu_start(0x200ab270, 0x200ab294, count=512)
        assert provider.reg_read(UC_ARM_REG_PC) == 0x200ab294
    if model_space_owner:
        assert sram_directory == "registered" and not initial_file
        # Use the same reciprocal class-three relationship as the HEALTH growth control.
        provider.mem_map(0x1c000, 4096, 3)
        provider.mem_write(0x1c000, struct.pack("<I", 3))
        provider.mem_write(0x1c010, struct.pack("<I", space))
        provider.mem_write(space, struct.pack("<I", 0x1c000))
    prefix = startup(image, trace, explore=True, reject_region=True, probe_clocks=True,
                     boot_stack_reserve=0, partition=12, application_cpu=guest,
                     allocate_initial_semaphore=lambda: allocate_provider_semaphore(provider, kernel, 93, 0, record_for))
    boundary = prefix["boundary"]
    assert (boundary["r0"], boundary["r1"]) == (4, 116)
    if region_attribute is not None:
        # Model the initial companion as already dispatched, as in the HEALTH launch.
        provider.mem_write(0x203b5b40, struct.pack("<I", companion))
        provider.mem_write(task + 0x158, bytes(4))
        provider.mem_write(0x203b5b34, bytes(4))
        provider.mem_map(0xa0003000, 4096, 3)
        # The kernel machine fetches the stock user continuation when the vector returns.
        page = guest.reg_read(UC_ARM_REG_PC) & ~4095
        provider.mem_map(page, 4096, 5)
        provider.mem_write(page, bytes(guest.mem_read(page, 4096)))
    events = []

    def observe(machine: Uc, interrupt: int, data: object) -> None:
        """Stop at each real supervisor call, before the guest receives its reply."""
        assert interrupt == 2
        trace.record("kernel", machine.reg_read(UC_ARM_REG_PC), machine.reg_read(UC_ARM_REG_R0),
                     machine.reg_read(UC_ARM_REG_R1))
        machine.emu_stop()

    guest.hook_add(UC_HOOK_INTR, observe)
    constructor_names: list[str] = []
    media_startup = experimental_pages >= 2 and initial_priority == 255
    if experimental_pages:
        assert experimental_pages in (1, 2, 3) and cpu_model == UC_CPU_ARM_926

        pool_backing = ctypes.create_string_buffer(experimental_pages * 4096)

        def observe_name(machine: Uc, address: int, size: int, data: object) -> None:
            """Read the name supplied to the native length calculation before task creation."""
            pointer = machine.reg_read(UC_ARM_REG_R0)
            constructor_names.append(bytes(machine.mem_read(pointer, 32)).split(bytes(1))[0].decode("ascii"))

        guest.hook_add(UC_HOOK_CODE, observe_name, begin=0x17a6148, end=0x17a6148)
    for _ in range(160):
        handle, operation, first = (guest.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3))
        events.append(dict(handle=handle, operation=operation, first=first))
        if (handle, operation) == (4, 116):
            assert first == 0
            status = call_worker_service(provider, kernel, 116, (parent, 0, 0x10104, 0))
            value = int.from_bytes(provider.mem_read(0x10104, 4), "little")
            assert value == slot
            guest.reg_write(UC_ARM_REG_R3, value)
        elif (handle, operation) in ((4, 57), (slot, 133)):
            status = call_worker_service(provider, kernel, operation,
                                         (parent if handle == 4 else companion, first, 0, 0))
        elif (handle, operation) == (4, 141):
            second = guest.reg_read(UC_ARM_REG_R5)
            status = call_worker_service(provider, kernel, 141, (parent, first, second, 0))
            assert provider.mem_read(task + 0x60, 8) == struct.pack("<II", first, second)
        elif (handle, operation) == (4, 104):
            bounds = boundary["initial_stack"]
            lower, upper = bounds["lower"], bounds["upper"]
            # Supply boot-declared bounds as the loader input to the stock setter.
            if not any(event["operation"] == 104 for event in events[:-1]):
                seeded = call_worker_service(provider, kernel, 105, (parent, lower, upper, 0))
                assert seeded == 0
            status = call_worker_service(provider, kernel, 104, (parent, 0x10100, 0x10104, 0))
            limits = struct.unpack("<II", provider.mem_read(0x10100, 8))
            assert limits == (lower, upper)
            guest.reg_write(UC_ARM_REG_R3, limits[0])
            guest.reg_write(UC_ARM_REG_R5, limits[1])
        elif (paged or experimental_pages == 3) and media_startup and (handle, operation) in ((1, 93), (1, 85)) and constructor_names:
            free_head, slots, table, inline_slots = struct.unpack("<4I", provider.mem_read(space + 0x34, 16))
            assert free_head == 0 and 288 <= slots <= 290
            assert (table, inline_slots) == ((namespace.inline_base, namespace.inline_count) if paged else (0x40400, 288))
            handler = 0x200ae594 if operation == 93 else 0x200ae518
            status = dispatch_initial_service(provider, guest, handler, admitted=True)
            allocated = guest.reg_read(UC_ARM_REG_R3)
            assert status == 0 and allocated == slots + 1
            if paged:
                record = record_for(allocated)
                assert record == 0x904000 + (allocated - inline_slots - 3 * 64 - 1) * 64
            else:
                page_table = page + 8192
                assert provider.mem_read(space + 0x44, 4) == struct.pack("<I", page_table)
                record = page_table + 64 * (allocated - 289)
            assert provider.mem_read(record, 4) == struct.pack("<I", allocated << 6 | 9)
            assert provider.mem_read(record + 24, 8) == struct.pack("<II", 2 if operation == 93 else 1, 0)
            assert provider.mem_read(space + 0x14, 8) == bytes(8)
            events[-1].update(paged_slot=allocated, record=record, previous_count=slots)
        elif media_startup and (handle, operation) == (1, 93) and events[-2]["operation"] == 63:
            pool = bytes(provider.mem_read(space + 0x34, 16))
            assert pool == struct.pack("<4I", 0, 288, 0x40400, 288)
            status = dispatch_initial_service(provider, guest, 0x200ae594, admitted=True)
            assert status == 3 and provider.mem_read(space + 0x34, 16) == pool
            events[-1]["table_limit"] = 288
        elif (handle, operation) == (1, 93):
            if events[-2].get("status") == 5 and not bind_self:
                break
            if bind_self:
                status = dispatch_initial_service(provider, guest, 0x200ae594, admitted=True)
                value = guest.reg_read(UC_ARM_REG_R3)
                record = record_for(value)
                assert provider.mem_read(record, 4) == struct.pack("<I", value << 6 | 9)
            else:
                value = allocate_provider_semaphore(provider, kernel, 93, 0, record_for)
                guest.reg_write(UC_ARM_REG_R3, value)
                status = 0
            events[-1]["allocated"] = value
        elif (handle, operation) == (257, 5) and cpu_model is not None:
            assert first in (4096, 8192)
            status = dispatch_initial_service(provider, guest, 0x200a86dc, admitted=True)
            allocated = guest.reg_read(UC_ARM_REG_R3)
            record = record_for(allocated)
            if (paged or experimental_pages == 3) and constructor_names:
                assert status == 0 and (allocated, first) == (292, 8192)
                if not paged:
                    record = page + 8192 + 64 * (allocated - 289)
            else:
                assert status == 0 and allocated == (281 if first == 4096 else 282)
            base, end = struct.unpack("<II", provider.mem_read(record + 24, 8))
            assert end - base + 1 == first
            events[-1].update(region_handle=allocated, start=base, inclusive_end=end)
        elif (paged or experimental_pages == 3) and constructor_names and (handle, operation) == (1, 19):
            assert provider.mem_read(space + 0x14, 8) == bytes(8)
            status = dispatch_initial_service(provider, guest, 0x200a9b74, admitted=True)
            assert status == 44 and guest.reg_read(UC_ARM_REG_R3) == 0
            events[-1].update(pool_head=0, pool_count=0, result=0)
        elif (handle, operation) == (1, 19) and cpu_model is not None:
            pool_head, pool_count = struct.unpack("<II", provider.mem_read(space + 0x14, 8))
            if boot_pages == 15:
                assert pool_count == 9
                page = pool_head
            else:
                assert (pool_head, pool_count) == (0, 0)
            # Restore the boot root binding used to build the imported namespace.
            assert provider.mem_read(0x60410, 4) == struct.pack("<I", 0x60000)
            provider.mem_write(0x203b5670, struct.pack("<I", 0x60000))
            if experimental_pages:
                page = supply_experimental_pages(provider, space, experimental_pages, ctypes.addressof(pool_backing))
            status = dispatch_initial_service(provider, guest, 0x200a9b74, admitted=True)
            result = guest.reg_read(UC_ARM_REG_R3)
            if experimental_pages or boot_pages == 15:
                initial_count = experimental_pages or pool_count
                assert status == 0 and result == 283
                physical = record_for(result)
                assert provider.mem_read(physical + 24, 8) == struct.pack("<II", page, page + 4095)
                assert provider.mem_read(space + 24, 4) == struct.pack("<I", initial_count - 1)
                events[-1].update(pool_head=page, pool_count=initial_count, result=result)
            else:
                assert status == 44 and result == 0
                events[-1].update(pool_head=0, pool_count=0, result=0)
        elif (handle, operation) == (282, 5) and experimental_pages:
            assert first == 4096
            status = dispatch_initial_service(provider, guest, 0x200a86dc, admitted=True)
            allocated = guest.reg_read(UC_ARM_REG_R3)
            assert status == 0 and allocated in (284, 285)
            base = 4096 * (allocated - 283)
            assert provider.mem_read(record_for(allocated) + 24, 8) == struct.pack("<II", base, base + 4095)
            events[-1].update(region_handle=allocated, start=base, inclusive_end=base + 4095)
        elif (handle, operation) == (285, 21) and experimental_pages:
            table = bytearray(provider.mem_read(0x18000, 4096))
            assert first == 283 and table[8:12] == bytes(4)
            status = dispatch_initial_service(provider, guest, 0x2009ad48, admitted=True, instruction_limit=40000)
            struct.pack_into("<I", table, 8, page | 0xffe)
            assert status == 0 and provider.mem_read(0x18000, 4096) == table
            guest.mem_map_ptr(0x2000, 4096, 3, ctypes.addressof(pool_backing))
            events[-1].update(virtual_page=0x2000, physical_page=page)
        elif (handle, operation) == (1, 0) and experimental_pages:
            assert (first, guest.reg_read(UC_ARM_REG_R5), guest.reg_read(UC_ARM_REG_R6)) == (3, 0, 282)
            status = dispatch_initial_service(provider, guest, 0x200afa6c, admitted=True)
            assert status == 0
        elif (handle, operation) == (1, 24) and experimental_pages:
            assert constructor_names == ["uiod_embmedia"] and first == len(constructor_names[0])
            status = dispatch_initial_service(provider, guest, 0x200aae44, admitted=True)
            events[-1].update(task_name=constructor_names[0], status=status)
            remaining = (page + 8192, 1) if experimental_pages == 3 else (0, 0)
            assert provider.mem_read(space + 0x14, 8) == struct.pack("<II", *remaining)
            if experimental_pages == 1:
                assert status == 44
                break
            child, companion_handle = (guest.reg_read(reg) for reg in (UC_ARM_REG_R3, UC_ARM_REG_R5))
            child_task = page + 4096
            assert status == 0 and (child, companion_handle) == (286, 287)
            for offset, slot_number in ((0x88, child), (0x124, companion_handle)):
                linked_record = record_for(slot_number)
                assert provider.mem_read(child_task + offset, 4) == struct.pack("<I", linked_record)
            assert provider.mem_read(record_for(child) + 16, 4) == struct.pack("<I", child_task)
            events[-1].update(child=child, companion=companion_handle, task_record=child_task)
        elif (handle, operation) == (286, 35) and media_startup:
            assert (first, guest.reg_read(UC_ARM_REG_R5), guest.reg_read(UC_ARM_REG_R6)) == (4, 255, 1)
            status = dispatch_initial_service(provider, guest, 0x200ab61c, admitted=True)
            assert status == 0 and provider.mem_read(task + 0x9c, 4) == bytes(4)
            assert provider.mem_read(child_task + 0x94, 12) == struct.pack("<3I", 255, 0, 1)
            events[-1].update(child_priority=255, child_share=1, parent_share=0)
        elif media_startup and handle in (286, 287):
            stack_bounds = boundary["initial_stack"]
            events[-1].update(dispatch_media_task_service(provider, guest, kernel, child_task,
                              (stack_bounds["lower"], stack_bounds["upper"]), operation, record_for))
            status = 0
        elif (handle, operation) == (286, 35) and experimental_pages == 2:
            assert (first, guest.reg_read(UC_ARM_REG_R5), guest.reg_read(UC_ARM_REG_R6)) == (4, 127, 1)
            selected, _, _, _, _ = enter_task_supervisor(provider, guest)
            assert selected == task
            provider.ctl_flush_tb()
            provider.emu_start(0x20001008, 0x200b0a00, count=4096)
            assert provider.reg_read(UC_ARM_REG_PC) == 0x200b0a00
            assert provider.mem_read(0x203b5b34, 4) == struct.pack("<I", 1)
            assert provider.mem_read(child_task + 0x94, 12) == struct.pack("<3I", 127, 0, 1)
            assert provider.mem_read(task + 0x9c, 4) == bytes(4)
            provider.emu_start(0x200b0a00, 0x20015bec, count=4096)
            assert provider.reg_read(UC_ARM_REG_PC) == 0x20015bec
            assert provider.reg_read(UC_ARM_REG_R7) == 0 and provider.reg_read(UC_ARM_REG_LR) == 0x2009eee4
            queue = int.from_bytes(provider.mem_read(0x203b5b48, 4), "little")
            assert provider.mem_read(queue, 4) == bytes(4)
            events[-1].update(kernel_stop=0x20015bec, reschedule_at_switch=1, selected_task=0,
                              child_priority=127, child_share=1, parent_share=0)
            break
        elif (handle, operation) == (281, 9) and cpu_model is not None:
            status = dispatch_initial_service(provider, guest, 0x200a8c6c, admitted=True)
            result = guest.reg_read(UC_ARM_REG_R3)
            assert status == 0 and result == 12
            events[-1]["result"] = result
        elif (handle, operation) == (259, 5) and sram_directory == "registered":
            record = record_for(259)
            before = bytes(provider.mem_read(record, 64))
            free_head = bytes(provider.mem_read(space + 0x34, 4))
            assert first == 0x36000 and before[20:24] == struct.pack("<I", space)
            owner = int.from_bytes(provider.mem_read(space, 4), "little")
            assert owner == (0x1c000 if model_space_owner else 0)
            status = dispatch_initial_service(provider, guest, 0x200a86dc, admitted=True)
            events[-1]["pool_owner"] = owner
            if model_space_owner:
                allocated = guest.reg_read(UC_ARM_REG_R3)
                assert status == 0 and allocated == 280
                new_record = record_for(allocated)
                assert free_head == struct.pack("<I", new_record)
                assert provider.mem_read(new_record, 4) == struct.pack("<I", allocated << 6 | 4)
                base, end = struct.unpack_from("<II", before, 24)
                assert provider.mem_read(new_record + 24, 8) == struct.pack("<II", base, base + first - 1)
                assert provider.mem_read(record + 24, 8) == struct.pack("<II", base + first, end)
                events[-1].update(region_handle=allocated, start=base, inclusive_end=base + first - 1)
            else:
                assert status == 97 and provider.mem_read(record, 64) == before
                assert provider.mem_read(space + 0x34, 4) == free_head
                events[-1]["status"] = status
                guest.emu_start(guest.reg_read(UC_ARM_REG_PC), 0xffffffff, count=20000)
                assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (1, 93)
                events.append(dict(handle=1, operation=93, first=guest.reg_read(UC_ARM_REG_R3)))
                break
        elif model_space_owner and handle in (279, 280, 281) and operation == 8:
            status = dispatch_initial_service(provider, guest, 0x200a8c30, admitted=True)
            value = guest.reg_read(UC_ARM_REG_R3)
            assert value == (0x507 if handle == 279 else region_attribute)
            events[-1]["attribute"] = value
        elif model_space_owner and (handle, operation) == (280, 20):
            record = record_for(280)
            expected_record = bytearray(provider.mem_read(record, 64))
            flags = struct.unpack_from("<I", expected_record, 16)[0]
            attributes = guest.reg_read(UC_ARM_REG_R5)
            assert first == 0 and attributes == 0x507 and flags >> 12 == region_attribute
            status = dispatch_initial_service(provider, guest, 0x2009b064, admitted=True)
            struct.pack_into("<I", expected_record, 16, attributes << 12 | (flags & 0xfff))
            assert status == 0 and provider.mem_read(record, 64) == expected_record
            events[-1]["attribute"] = attributes
        elif (handle, operation) == (280, 21) and cpu_model is not None:
            assert first == 279
            lines = initialize_cache_geometry(provider)
            assert lines == (32, 32)
            # The diagnostic-mask word at 0x200d4840 belongs to kernel zero-fill.
            provider.mem_map(0x200d4000, 4096, 3)
            table = bytearray(provider.mem_read(0x18000, 4096))
            record = record_for(280)
            base, end = struct.unpack("<II", provider.mem_read(record + 24, 8))
            assert (base, end) == (0x61000, 0x96fff)
            pages = (end + 1 - base) // 4096
            for index in range(pages):
                entry = 4 * ((base >> 12) + index)
                assert table[entry:entry + 4] == bytes(4)
                struct.pack_into("<I", table, entry, 0xd000aff2 + index * 4096)
            before_table = bytes(provider.mem_read(0x18000, 4096))
            before_record = bytes(provider.mem_read(record, 64))
            before_pool = struct.unpack("<II", provider.mem_read(space + 0x14, 8))
            status = dispatch_initial_service(provider, guest, 0x2009ad48, admitted=True, instruction_limit=40000)
            if namespace_selector == 64:
                after_pool = struct.unpack("<II", provider.mem_read(space + 0x14, 8))
                if boot_pages == 5:
                    assert before_pool == after_pool == (0, 0) and status == 85
                    assert provider.mem_read(0x18000, 4096) == before_table
                    assert provider.mem_read(record, 64) == before_record
                    events[-1].update(status=status, pool_before=before_pool, pool_after=after_pool)
                    guest.reg_write(UC_ARM_REG_R0, status)
                    guest.emu_start(guest.reg_read(UC_ARM_REG_PC), 0xffffffff, count=20000)
                    events.append(dict(handle=guest.reg_read(UC_ARM_REG_R0), operation=guest.reg_read(UC_ARM_REG_R1),
                                       first=guest.reg_read(UC_ARM_REG_R3)))
                    break
                assert boot_pages == 15 and (before_pool[1], after_pool[1]) == (10, 9)
                events[-1].update(pool_before=before_pool, pool_after=after_pool)
            assert status == 0 and provider.mem_read(0x18000, 4096) == table
            assert provider.mem_read(record + 60, 4) == struct.pack("<I", pages)
            events[-1].update(cache_line_bytes=lines, mapped_pages=pages, first_pte=0xd000aff2)
        elif handle in (280, 281, 282, 292) and operation == 7 and cpu_model is not None:
            status = dispatch_initial_service(provider, guest, 0x200a8bec, admitted=True)
            limits = (guest.reg_read(UC_ARM_REG_R3), guest.reg_read(UC_ARM_REG_R5))
            expected_limits = {280: (0x61000, 0x96fff), 281: (0x1000, 0x1fff), 282: (0x1000, 0x2fff), 292: (0x3000, 0x4fff)}
            assert limits == expected_limits[handle]
            events[-1]["bounds"] = limits
        elif (handle, operation) == (279, 7) and sram_directory == "registered":
            status = dispatch_initial_service(provider, guest, 0x200a8bec, admitted=True)
            limits = (guest.reg_read(UC_ARM_REG_R3), guest.reg_read(UC_ARM_REG_R5))
            assert limits == (0xd000a000, 0xd003ffff)
            events[-1]["bounds"] = limits
        elif operation == 7 and 257 <= handle <= 268:
            region = query_provider_region(guest, provider, image, kernel, handle, record_for(handle))
            events[-1].update(region)
            status = 0
        elif operation == 8 and 257 <= handle <= 268 and region_attribute is not None:
            record = record_for(handle)
            assert provider.mem_read(record, 4) == struct.pack("<I", handle << 6 | 4)
            provider.mem_write(record + 16, struct.pack("<II", region_attribute << 12 | 11, space))
            status = call_worker_service(provider, kernel, operation, (record, 0x10100, 0, 0))
            value = int.from_bytes(provider.mem_read(0x10100, 4), "little")
            assert value == region_attribute and status == 0
            guest.reg_write(UC_ARM_REG_R3, value)
            events[-1]["attribute"] = value
        elif (handle, operation) == (281, 6) and cpu_model is not None:
            status = dispatch_initial_service(provider, guest, 0x200a8920, admitted=True)
            assert first == 0 and status == 16
        elif (handle, operation, first) == (257, 6, 281) and cpu_model is not None:
            status = dispatch_initial_service(provider, guest, 0x200a8920, admitted=True)
            assert status == 0
            bounds = struct.unpack("<II", provider.mem_read(record_for(257) + 24, 8))
            assert bounds == (0x1000, 0xffff)
            events[-1]["restored_bounds"] = bounds
        elif operation == 6 and 257 <= handle <= 268 and region_attribute is not None:
            record = record_for(handle)
            peer = record_for(first)
            before = tuple(bytes(provider.mem_read(address, 64)) for address in (record, peer))
            status = call_worker_service(provider, kernel, operation, (record, first, 0, 0))
            assert status == (39 if model_space_owner else 97)
            assert before == tuple(bytes(provider.mem_read(address, 64)) for address in (record, peer))
        elif (handle, operation) == (0, 6) and region_attribute is not None:
            status = dispatch_initial_service(provider, guest, 0x200a8920)
            assert status == 16
            events[-1]["handler_entered"] = False
        elif (handle, operation) == (1, 172) and region_attribute is not None:
            index, value = guest.reg_read(UC_ARM_REG_R5), guest.reg_read(UC_ARM_REG_R6)
            status = dispatch_initial_service(provider, guest, 0x200b0484, admitted=bind_self)
            assert status == (0 if bind_self else 5)
            events[-1].update(handler_entered=bind_self, index=index, value=value)
            if bind_self:
                assert provider.mem_read(space + 0x194 + index * 4, 4) == struct.pack("<I", value)
        elif (handle, operation) == (4, 32) and initial_priority is not None:
            status = dispatch_initial_service(provider, guest, 0x200ab7a4, admitted=True)
            events[-1]["priority"] = guest.reg_read(UC_ARM_REG_R3)
            events[-1]["weight"] = guest.reg_read(UC_ARM_REG_R5)
        elif (handle, operation) == (4, 33) and initial_priority is not None:
            events[-1]["weight"] = guest.reg_read(UC_ARM_REG_R5)
            status = dispatch_initial_service(provider, guest, 0x200ab8f0, admitted=True)
        elif (handle, operation) == (4, 45) and cpu_model is not None:
            bounds = boundary["initial_stack"]
            lower, upper = bounds["lower"], bounds["upper"]
            assert lower <= first <= upper - 8
            original = bytes(guest.mem_read(lower, upper - lower))
            provider.mem_write(lower, original)
            timer = bytes(provider.mem_read(task + 0xdc, 8))
            status = dispatch_initial_service(provider, guest, 0x200ababc, admitted=True)
            expected_stack = bytearray(original)
            expected_stack[first - lower:first - lower + 8] = timer
            assert status == 0 and provider.mem_read(lower, upper - lower) == expected_stack
            guest.mem_write(first, bytes(provider.mem_read(first, 8)))
            events[-1]["timer"] = struct.unpack("<II", timer)
        elif (handle, operation) == (4, 94) and initial_priority is not None:
            events[-1].update(size=guest.reg_read(UC_ARM_REG_R5), offset=guest.reg_read(UC_ARM_REG_R6))
            status = dispatch_initial_service(provider, guest, 0x200aa89c, admitted=True)
            assert status == (97 if initial_file else 135)
        elif (handle, operation) == (5, 152) and initial_priority is not None:
            kind, source, size, progress = struct.unpack("<4I", guest.mem_read(first, 16))
            assert kind == 65 and progress == 0 and 0 < size < 128
            command = bytes(guest.mem_read(source, size))
            verb, name = command.rstrip(bytes(1)).split(b" ")[:2]
            resource = name.removeprefix(b"name=").decode("ascii")
            events[-1]["lookup"] = resource
            if media_startup and resource == "MRFYIRAM":
                assert verb == b"procure" and events[-2]["status"] == 3
                break
            if resource == "MRSRAM_CFG":
                if sram_directory is None:
                    break
                trials = [check_sram_registration(kernel, selector, command) for selector in (3, 6, 7)]
                events[-1]["board_fixtures"] = [trial for trial, _ in trials]
                if sram_directory == "registered":
                    trial, tables = trials[-1]
                    provider.mem_map(0x60000, len(tables), 3)
                    provider.mem_write(0x60000, tables)
                    provider.mem_map(0x5a000, 4096, 3)
                    provider.mem_write(0x5a100, struct.pack("<4I", *trial["broker_reply"]))
                    kind, nested, _, _ = struct.unpack("<4I", guest.mem_read(first + 32, 16))
                    bounds = boundary["initial_stack"]
                    assert kind == 5 and bounds["lower"] <= nested <= bounds["upper"] - 16
                    receive = bytes(guest.mem_read(nested, 16))
                    assert receive == struct.pack("<4I", 130, 0, 0, 0)
                    provider.mem_write(nested, receive)
                    transfer_endpoint(provider, 0x200a3284, 0x68000, 0x5a100, space, nested)
                    delivered = bytes(provider.mem_read(nested, 16))
                    assert delivered == struct.pack("<4I", 130, 279, 0, 1)
                    assert provider.mem_read(record_for(279) + 32, 4) == struct.pack("<I", trial["source_record"])
                    guest.mem_write(nested, delivered)
                    assert guest.mem_read(first + 16, 16) == bytes(16)
                    events[-1].update(status=0, directory_status=0, received_handle=279)
                    guest.reg_write(UC_ARM_REG_R0, 0)
                    guest.emu_start(guest.reg_read(UC_ARM_REG_PC), 0xffffffff, count=20000)
                    continue
            assert verb == b"procure" and resource in (
                "__args_noname", "__env_noname", "__fds_noname", "MRSRAM_CFG", "debug_fyi")
            saved = provider.context_save()
            try:
                provider.reg_write(UC_ARM_REG_CPSR, 0x13)
                provider.reg_write(UC_ARM_REG_SP, stack)
                provider.reg_write(UC_ARM_REG_LR, 0x11000)
                directory_status = lookup_service(provider, command)
            finally:
                provider.context_restore(saved)
            assert directory_status == 138
            assert guest.mem_read(first + 16, 16) == bytes(16)
            guest.mem_write(first + 20, struct.pack("<I", directory_status))
            events[-1]["directory_status"] = directory_status
            status = 0
        elif (handle, operation) == (4, 162) and initial_priority is not None:
            bounds = boundary["initial_stack"]
            lower, upper = bounds["lower"], bounds["upper"]
            assert lower <= first <= upper - 16
            data = bytes(guest.mem_read(lower, upper - lower))
            provider.mem_map(lower, upper - lower, 3)
            provider.mem_write(lower, data)
            # Match the existing HEALTH fixture's identity mapping for the declared stack only.
            provider.mem_map(0x18000, 4096, 3)
            provider.mem_write(0x203b5be0, struct.pack("<I", space))
            provider.mem_write(space + 0x64, struct.pack("<I", 0x18000))
            for page in range(lower, upper, 4096):
                provider.mem_write(0x18000 + 4 * (page >> 12), struct.pack("<I", page | 0xffe))
            events[-1]["descriptor"] = struct.unpack("<4I", guest.mem_read(first, 16))
            assert events[-1]["descriptor"] == (0x30017, 0, 0, 0)
            status = dispatch_initial_service(provider, guest, 0x200ad398, admitted=True)
            assert status == 1
            updated = bytes(provider.mem_read(lower, upper - lower))
            output = first + 120
            offset = output - lower
            assert data[offset:offset + 4] == bytes([255]) * 4
            expected_stack = bytearray(data)
            struct.pack_into("<I", expected_stack, offset, 89)
            assert updated == expected_stack
            guest.mem_write(output, updated[offset:offset + 4])
            events[-1].update(output=output, output_word=89)
        elif (handle, operation) == (1, 149) and initial_priority is not None:
            assert (first, guest.reg_read(UC_ARM_REG_R5)) == (4, 4)
            status = dispatch_initial_service(provider, guest, 0x200aa21c, admitted=True)
        elif (handle, operation) == (4, 34) and initial_priority is not None:
            status = dispatch_initial_service(provider, guest, 0x200ab5dc, admitted=True)
            assert (guest.reg_read(UC_ARM_REG_R3), guest.reg_read(UC_ARM_REG_R5)) == (initial_priority, 1)
        elif (handle, operation) == (4, 179) and initial_priority is not None:
            # A self-targeted frame submission requests scheduling before the user continuation.
            bounds = boundary["initial_stack"]
            lower, upper = bounds["lower"], bounds["upper"]
            assert lower <= first <= upper - 16
            provider.mem_write(lower, bytes(guest.mem_read(lower, upper - lower)))
            scheduler_sp = prepare_pjfs_scheduler(provider, kernel, task)
            selected, pc, sp, lr, user_status = enter_task_supervisor(provider, guest)
            assert selected == task
            provider.emu_start(0x20001008, 0x200b0a00, count=4096)
            assert provider.reg_read(UC_ARM_REG_PC) == 0x200b0a00
            assert provider.mem_read(0x203b5b34, 4) == struct.pack("<I", 1)
            assert provider.mem_read(companion + 0x24, 8) == struct.pack("<II", first, task)
            assert provider.mem_read(task + 0x138, 4) == struct.pack("<I", companion)
            assert provider.mem_read(task, 4) == struct.pack("<I", 49)
            assert provider.mem_read(first, 16) == guest.mem_read(first, 16)
            events[-1].update(kernel_stop=provider.reg_read(UC_ARM_REG_PC), pending_companion=slot,
                              saved_r0=49, reschedule=1)
            events[-1]["descriptor"] = struct.unpack("<4I", provider.mem_read(first, 16))
            assert events[-1]["descriptor"] == (384, 40, 0, 0)
            provider.emu_start(0x200b0a00, 0x2009ee24, count=4096)
            assert provider.reg_read(UC_ARM_REG_PC) == 0x2009ee24
            assert provider.reg_read(UC_ARM_REG_SP) == scheduler_sp
            provider.emu_start(0x2009ee24, 0x200b0a0c, count=8192)
            assert provider.reg_read(UC_ARM_REG_PC) == 0x200b0a0c and provider.reg_read(UC_ARM_REG_R0) == task
            completed = struct.unpack("<4I", provider.mem_read(first, 16))
            assert completed == (384, 40, 0x80000010, 1)
            provider.emu_start(0x200b0a0c, pc, count=4096)
            for reg, value in ((UC_ARM_REG_PC, pc), (UC_ARM_REG_SP, sp), (UC_ARM_REG_LR, lr),
                               (UC_ARM_REG_CPSR, user_status), (UC_ARM_REG_R0, 0)):
                assert provider.reg_read(reg) == value
            guest.mem_write(lower, bytes(provider.mem_read(lower, upper - lower)))
            for reg in range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1):
                guest.reg_write(reg, provider.reg_read(reg))
            events[-1].update(completed_descriptor=completed, scheduler_sp=scheduler_sp, resumed_pc=pc,
                              returned_status=0)
            guest.emu_start(pc, 0xffffffff, count=20000)
            second = guest.reg_read(UC_ARM_REG_R3)
            assert lower <= second <= upper - 16
            assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (4, 179)
            descriptor = struct.unpack("<4I", guest.mem_read(second, 16))
            assert descriptor == (257, 40, 0x80000010, 0)
            events.append(dict(handle=4, operation=179, first=second, descriptor=descriptor))
            events[-1]["frame"] = dispatch_pjfs_entry_frame(provider, guest, second, lower, upper)
            assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (5, 152)
            envelope = guest.reg_read(UC_ARM_REG_R3)
            source, size = struct.unpack("<II", guest.mem_read(envelope + 4, 8))
            assert lower <= source <= upper - size and 0 < size <= 256
            assert bytes(guest.mem_read(source, size)).split(b" ", 2)[:2] == [b"procure", b"name=MRSRAM_CFG"]
            continue
        else:
            break
        assert status == 0 or operation in (6, 19, 93, 94, 162, 172), (handle, operation, first, status)
        events[-1]["status"] = status
        guest.reg_write(UC_ARM_REG_R0, status)
        guest.emu_start(guest.reg_read(UC_ARM_REG_PC), 0xffffffff, count=20000)
    expected = [(4, 116), (4, 57), (slot, 133), (4, 141), (4, 104), (1, 93), (1, 93), (1, 93), (257, 7), (257, 8)]
    if region_attribute is not None:
        for handle in range(258, 269):
            expected.extend(((handle, 7), (handle, 8), (handle, 6), (0, 6)))
        expected.extend([(1, 172)] * (4 if bind_self else 1))
        expected.append((1, 93))
        if bind_self:
            expected.extend(((1, 93), (4, 32)))
    if initial_priority is not None:
        expected.extend(((4, 33), (4, 94), (5, 152), (5, 152), (5, 152), (4, 162),
                         (1, 149), (4, 34), (4, 32), (4, 33), (4, 33), (4, 104), (4, 179), (4, 179), (5, 152)))
        assert [event["first"] for event in events if (event["handle"], event["operation"]) == (4, 33)] == [127, initial_priority, 127]
        assert [event["priority"] for event in events if event["operation"] == 32] == [initial_priority, 127]
        lookups = ["__args_noname", "__env_noname", "__fds_noname", "MRSRAM_CFG"]
        if sram_directory == "empty":
            expected.extend(((1, 93), (5, 152), (279, 153)))
            lookups.append("debug_fyi")
        if sram_directory == "registered":
            expected.extend(((279, 7), (259, 5)))
            if model_space_owner:
                expected.extend(((279, 8), (280, 8), (280, 20), (280, 21)))
                if namespace_selector == 64 and boot_pages == 5:
                    expected.append((280, 22))
                elif cpu_model is None:
                    assert events[-1]["first"] == 279
                else:
                    expected.extend(((280, 7), (4, 94), (4, 45), (257, 5), (281, 9), (281, 7),
                                     (281, 8), (281, 6), (257, 6), (257, 5), (282, 7), (1, 19)))
                    if experimental_pages:
                        expected.extend(((282, 5), (282, 5), (285, 21), (1, 0), (4, 104), (4, 34), (1, 24)))
                        if experimental_pages >= 2:
                            expected.append((286, 35))
                        if media_startup:
                            expected.extend(((286, 92), (286, 33), (286, 46), (286, 105), (286, 179),
                                             (286, 179), (286, 52), (286, 116), (286, 57), (287, 133),
                                             (286, 141), (286, 137), (286, 54), (286, 63), (286, 63),
                                             (286, 63), (1, 93)))
                            if paged or experimental_pages == 3:
                                expected.extend(((1, 93), (1, 85), (4, 94), (4, 45), (257, 5),
                                                 (292, 7), (1, 19), (316276, 7)))
                            else:
                                expected.append((5, 152))
                                lookups.append("MRFYIRAM")
                    elif boot_pages == 15:
                        expected.append((282, 5))
                    else:
                        expected.append((316312, 7))
            else:
                expected.append((1, 93))
        assert [event["lookup"] for event in events if event["operation"] == 152] == lookups
    assert [(event["handle"], event["operation"]) for event in events] == expected
    assert [event["allocated"] for event in events if "allocated" in event] == list(range(274, (279 if bind_self else 277) + int(sram_directory == "empty")))
    return dict(slot=slot, calls=events, pc=guest.reg_read(UC_ARM_REG_PC),
                initial_semaphores=sorted(boundary["allocated_semaphores"]))


def main() -> None:
    """Check both slot-number fixtures and emit reproducible instruction traces."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    image = args.elf.read_bytes()
    if not __debug__ or hashlib.sha256(image).hexdigest() != IMAGE_HASH:
        parser.error("requires the archived v2.77 ELF and assertions")
    kernel = load_kernel(args.firmware)
    args.output.mkdir(parents=True, exist_ok=True)
    verify_broker_route(kernel, "reglink", 0x20009614)
    verify_broker_route(kernel, "procure", 0x2000967c)
    queries: list[bytes] = []
    consumer = run_frame(image, kernel, Trace(StringIO(), set(), 100000), True, True, 255,
                         explore_message=True, model_space_owner=True, region_attributes=7, observe_service=queries.append)
    assert consumer["stop"] == "kernel interface" and len(queries) == 1
    consumer_message = consumer["application"]["exploratory_message"]
    assert consumer_message["initial_service_message"]["name"] == "PJFSClientConnection"
    assert "experimental_service_reply" not in consumer_message
    results = []
    replies: list[FilesystemReply] = []
    offset = 0x16596fc
    partitions = struct.unpack_from("<I", image, offset + 4)[0]
    limit, static = struct.unpack_from("<II", image, offset - 0x3d85000 + partitions + 12 * 64 + 12)
    assert (limit, static) == (288, 268)
    for handle in (280, 301, static + 1, static + 6):
        with (gzip.open(args.output / f"pjfs-{handle}.ndjson.gz", "wt") as stream,
              gzip.open(args.output / f"broker-{handle}.ndjson.gz", "wt") as broker_stream):
            results.append(replay(image, kernel, handle, stream, queries[0], broker_stream, replies,
                                  limit if handle in (static + 1, static + 6) else None, handle == static + 6))
        with gzip.open(args.output / f"consumer-{handle}.ndjson.gz", "wt") as stream:
            continuation = run_frame(image, kernel, Trace(stream, {"instruction", "task", "kernel"}, 100000),
                                     True, True, 255, explore_message=True, model_space_owner=True,
                                     region_attributes=7, filesystem_reply=replies[-1])
        state = continuation["application"]["exploratory_message"]
        assert continuation["stop"] == "kernel interface"
        request = state["after_completion"][-1]
        assert (request["task"], request["handle"], request["operation"]) == (4, 298, 152)
        assert request["argument"] == state["filesystem_request"]["packet"]
        results[-1]["consumer"] = dict(delivery=state["filesystem_delivery"], next_call=request,
                                       dispatch=state["filesystem_request"])
    # Compare two bindings at the same boot-derived handle numbers.
    _, tasks = struct.unpack_from("<II", image, offset + 8)
    translate = offset - 0x3d85000
    path_pointer = struct.unpack_from("<I", image, translate + tasks + 11 * 64 + 36)[0]
    path = image[translate + path_pointer:translate + path_pointer + 128].split(bytes(1))[0]
    assert path == rb"C:\ilo4\r277\pjfs\bin\pjfs.elf"
    probes = []
    for label, backing in (("absent", b""), ("path", path), ("provider-path", path)):
        with (gzip.open(args.output / f"pjfs-worker-{label}.ndjson.gz", "wt") as stream,
              gzip.open(args.output / f"kernel-worker-{label}.ndjson.gz", "wt") as kernel_stream):
            trial = replay(image, kernel, static + 6, stream, queries[0], kernel_stream, [], limit, True, backing,
                           use_provider_query=label == "provider-path")
        probes.append(trial["broker"]["boot_prefix"]["creation_probe"])
    (args.output / "worker-creation.json").write_text(json.dumps(probes, indent=2) + "\n")
    launch_results = []
    for slot in (7, 8):
        with (gzip.open(args.output / f"pjfs-initial-{slot}.ndjson.gz", "wt") as stream,
              gzip.open(args.output / f"kernel-initial-{slot}.ndjson.gz", "wt") as kernel_stream):
            launch_results.append(replay_initial_companion(image, kernel, slot, stream, kernel_stream))
    for attribute, bind_self in ((0, False), (7, False), (7, True)):
        label = "initial-self-bound" if bind_self else f"initial-attribute-{attribute}"
        with (gzip.open(args.output / f"pjfs-{label}.ndjson.gz", "wt") as stream,
              gzip.open(args.output / f"kernel-{label}.ndjson.gz", "wt") as kernel_stream):
            result = replay_initial_companion(image, kernel, 7, stream, kernel_stream, attribute, bind_self)
        result["experimental_region_attribute"] = attribute
        result["modeled_self_binding"] = bind_self
        launch_results.append(result)
    for priority, backing in ((127, b""), (255, b""), (255, path)):
        label = f"launch-{priority}-{'path' if backing else 'absent'}"
        with (gzip.open(args.output / f"pjfs-{label}.ndjson.gz", "wt") as stream,
              gzip.open(args.output / f"kernel-{label}.ndjson.gz", "wt") as kernel_stream):
            result = replay_initial_companion(image, kernel, 7, stream, kernel_stream, 7, True, priority, backing)
        result.update(experimental_region_attribute=7, modeled_self_binding=True, modeled_priority=priority,
                      modeled_task_file=backing.decode("ascii"))
        launch_results.append(result)
    for directory, label, owner in (("empty", "missing-sram", False), ("registered", "registered-sram", False),
                                    ("registered", "owned-sram", True)):
        with (gzip.open(args.output / f"pjfs-{label}.ndjson.gz", "wt") as stream,
              gzip.open(args.output / f"kernel-{label}.ndjson.gz", "wt") as kernel_stream):
            result = replay_initial_companion(image, kernel, 7, stream, kernel_stream, 7, True, 127,
                                              sram_directory=directory, model_space_owner=owner)
        result.update(experimental_region_attribute=7, modeled_self_binding=True, modeled_priority=127,
                      modeled_task_file="", modeled_directory=directory, modeled_space_owner=owner)
        launch_results.append(result)
    for label, model in (("arm926", UC_CPU_ARM_926), ("arm1176", UC_CPU_ARM_1176)):
        with (gzip.open(args.output / f"pjfs-mapped-{label}.ndjson.gz", "wt") as stream,
              gzip.open(args.output / f"kernel-mapped-{label}.ndjson.gz", "wt") as kernel_stream):
            result = replay_initial_companion(image, kernel, 7, stream, kernel_stream, 7, True, 127,
                                              sram_directory="registered", model_space_owner=True, cpu_model=model)
        result.update(experimental_region_attribute=7, modeled_self_binding=True, modeled_priority=127,
                      modeled_task_file="", modeled_directory="registered", modeled_space_owner=True, cpu_model=label)
        launch_results.append(result)
    for pages, priority, label, selector in ((1, 127, "1", None), (2, 127, "2", None), (2, 255, "2-high", None),
                                          (3, 255, "3-high", None), (2, 255, "2-paged", 0),
                                          (0, 255, "empty-pjfs-layout", 64), (0, 255, "15-pjfs-layout", 64)):
        with (gzip.open(args.output / f"pjfs-pool-{label}.ndjson.gz", "wt") as stream,
              gzip.open(args.output / f"kernel-pool-{label}.ndjson.gz", "wt") as kernel_stream):
            result = replay_initial_companion(image, kernel, 7, stream, kernel_stream, 7, True, priority,
                                              sram_directory="registered", model_space_owner=True,
                                              cpu_model=UC_CPU_ARM_926, experimental_pages=pages, namespace_selector=selector,
                                              boot_pages=15 if label == "15-pjfs-layout" else 5)
        if selector is not None:
            result.update(namespace_pages=5, inline_slots={0: 57, 64: 53}[selector], reserved_static_slots=267)
        if selector == 64:
            result.update(namespace_selector=selector, modeled_boot_pages=15 if label == "15-pjfs-layout" else 5)
        result.update(experimental_region_attribute=7, modeled_self_binding=True, modeled_priority=priority,
                      modeled_task_file="", modeled_directory="registered", modeled_space_owner=True,
                      cpu_model="arm926", experimental_pages=pages)
        launch_results.append(result)
    (args.output / "pjfs-initial.json").write_text(json.dumps(launch_results, indent=2) + "\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
