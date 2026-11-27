"""Replay PJFS endpoint creation and its first service advertisement through its first broker send."""

import argparse
import gzip
import hashlib
import json
import struct
from io import StringIO
from pathlib import Path
from typing import TextIO

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_MODE_ARM, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP)

from check_child_frame import run_frame
from filesystem_reply import FilesystemReply, transfer_endpoint
from health_lifecycle import Trace, map_partition
from stock_tail import IMAGE_HASH
from verify_processor_query import initialize_service_directory, load_kernel, make_service_machine


def initialize_indexed_space(cpu: Uc, space: int, free_handles: tuple[int, ...]) -> tuple[int, ...]:
    """Create a bounded local table with the specified free list for the IPC experiment."""
    table = space + 0x400
    limit = max(free_handles)
    assert 0 < min(free_handles) and table + 64 * limit <= space + 0x8000
    cpu.mem_map(space, 0x8000, 3)
    records = tuple(table + (handle - 1) * 64 for handle in free_handles)
    cpu.mem_write(space + 8, struct.pack("<I", 1))
    cpu.mem_write(space + 0x34, struct.pack("<4I", records[0], limit, table, limit))
    for index, record in enumerate(records):
        cpu.mem_write(record, struct.pack("<I", free_handles[index] << 6))
        cpu.mem_write(record + 16, struct.pack("<II", records[(index + 1) % len(records)], records[index - 1]))
    return records


def allocate_pair(cpu: Uc, kernel: bytes, first_handle: int) -> tuple[int, int]:
    """Run the native pair allocator in an indexed space with two modeled free slots."""
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 58)
    assert (adapter, kind) == (24, 3)
    space = 0x40000
    first, second = initialize_indexed_space(cpu, space, (first_handle, first_handle + 1))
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
    assert cpu.mem_read(space + 0x34, 4) == bytes(4)
    for handle, record, peer in zip(handles, (first, second), (second, first), strict=True):
        assert cpu.mem_read(record, 4) == struct.pack("<I", handle << 6 | 2)
        assert cpu.mem_read(record + 16, 4) == struct.pack("<I", peer)
    return handles


def replay(image: bytes, kernel: bytes, first_handle: int, stream: TextIO, query: bytes, broker_stream: TextIO,
           replies: list[FilesystemReply]) -> dict:
    """Follow the provider's missing-connection branch until its formatted reglink request."""
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    offset = 0x16596fc
    table = struct.unpack_from("<I", image, offset + 4)[0]
    map_partition(cpu, image, offset - 0x3d85000, table, 12)
    frame = 0x4001000
    cpu.mem_map(frame - 4096, 8192, 3)
    cpu.reg_write(UC_ARM_REG_SP, frame)
    trace = Trace(stream, {"instruction", "kernel", "task"}, 20000)
    trace.task = "PJFS-registration"
    trace.attach(cpu)
    # Execute just the libc initialization slice that publishes the broker number.
    cpu.emu_start(0x17a0240, 0x17a0250, count=32)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x17a0250
    assert cpu.mem_read(0x17d8740, 4) == struct.pack("<I", 5)
    broker_cpu = initialize_service_directory(kernel)
    pairs: list[tuple[int, int]] = []
    sends: list[int] = []

    def service(machine: Uc, interrupt: int, data: object) -> None:
        """Adapt the native pair result to the two return registers used by libc."""
        handle = machine.reg_read(UC_ARM_REG_R0)
        operation = machine.reg_read(UC_ARM_REG_R1)
        trace.record("kernel", machine.reg_read(UC_ARM_REG_PC), handle, operation)
        if (interrupt, handle, operation) == (2, 5, 152):
            sends.append(machine.reg_read(UC_ARM_REG_R3))
            machine.emu_stop()
            return
        assert not pairs and (interrupt, handle, operation) == (2, 1, 58)
        assert (machine.reg_read(UC_ARM_REG_R3), machine.reg_read(UC_ARM_REG_R5)) == (0, 0)
        pairs.append(allocate_pair(broker_cpu, kernel, first_handle))
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_R3, pairs[0][0])
        machine.reg_write(UC_ARM_REG_R5, pairs[0][1])

    cpu.hook_add(UC_HOOK_INTR, service)
    cpu.emu_start(0x13114, 0x17a359c, count=20000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x17a359c and len(pairs) == 1
    assert cpu.mem_read(frame, 8) == struct.pack("<2I", *pairs[0])
    descriptor = cpu.reg_read(UC_ARM_REG_R0)
    words = struct.unpack("<4I", cpu.mem_read(descriptor, 16))
    assert words == (130, pairs[0][0], 0, 0)
    command = cpu.reg_read(UC_ARM_REG_R1)
    prefix = b"reglink name=PJFSClientConnection "
    assert cpu.mem_read(command, len(prefix)) == prefix
    # Model only calloc's fresh storage. Stop at the send before any broker response.
    cpu.emu_start(0x17a359c, 0x17b8614, count=64)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x17b8614
    assert (cpu.reg_read(UC_ARM_REG_R0), cpu.reg_read(UC_ARM_REG_R1)) == (12, 16)
    scratch = 0x4100000
    cpu.mem_map(scratch, 4096, 3)
    cpu.reg_write(UC_ARM_REG_R0, scratch)
    cpu.emu_start(cpu.reg_read(UC_ARM_REG_LR), 0xffffffff, count=2048)
    assert sends == [scratch]
    packet = list(struct.iter_unpack("<4I", cpu.mem_read(scratch, 48)))
    assert packet[0][:2] == (1, command)
    assert packet[1] == (66, first_handle, 0, 0) and packet[2] == (128, 0, 0, 0)
    broker = check_registered_service(broker_cpu, bytes(cpu.mem_read(command, packet[0][2])), query, packet[1],
                                      first_handle + 100, broker_stream, replies)
    return dict(broker=broker, packet=packet, instructions=trace.count, handles=pairs[0], descriptor=words, service="PJFSClientConnection",
                verb="reglink", entry=0x13114, stop=cpu.reg_read(UC_ARM_REG_PC))


def check_registered_service(cpu: Uc, advertisement: bytes, query: bytes,
                             offered: tuple[int, int, int, int], received_handle: int, stream: TextIO,
                             replies: list[FilesystemReply]) -> dict[str, object]:
    """Register an endpoint and procure it twice using one persistent stock broker."""
    cpu.mem_map(0x20124000, 4096, 3)
    heap = 0x18000
    cpu.mem_map(heap, 4096, 3)
    trace = Trace(stream, {"instruction", "task"}, 50000)
    trace.task = "filesystem-broker"
    trace.attach(cpu)
    cpu.reg_write(UC_ARM_REG_SP, 0x11000)
    cpu.emu_start(0x200098b0, 0x200098e0, count=1024)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200098e0
    frame = cpu.reg_read(UC_ARM_REG_SP)
    envelope = frame + 44
    command_row = struct.unpack("<4I", cpu.mem_read(envelope, 16))
    assert command_row == (1, 0x20124870, 1024, 0)
    allocations: list[int] = []

    def allocate(machine: Uc, address: int, size: int, data: object) -> None:
        """Supply one fresh backing block for the broker's native descriptor allocator."""
        requested = machine.reg_read(UC_ARM_REG_R0)
        assert not allocations and requested == 20
        allocations.append(requested)
        machine.reg_write(UC_ARM_REG_R0, heap)
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    cpu.hook_add(UC_HOOK_CODE, allocate, begin=0x20089530, end=0x20089530)

    provider_space, broker_space, consumer_space = 0x40000, 0x48000, 0x50000
    first = provider_space + 0x400 + (offered[1] - 1) * 64
    endpoint, = initialize_indexed_space(cpu, broker_space, (received_handle,))
    consumer_handles = (298, 299)
    references = initialize_indexed_space(cpu, consumer_space, consumer_handles)
    cpu.mem_map(0x5a000, 4096, 3)

    def dispatch(command: bytes, *, has_endpoint: bool = False) -> int:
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
        if has_endpoint:
            # Execute the transfer routine's type-4 receive conversion on the actual offered row.
            source = 0x10600
            cpu.mem_write(source, struct.pack("<4I", *offered))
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
            assert struct.unpack("<4I", cpu.mem_read(envelope + 16, 16)) == (2, received_handle, 0, 1)
            assert struct.unpack("<4I", cpu.mem_read(source, 16)) == (*offered[:3], 1)
            assert cpu.mem_read(first, 4) == struct.pack("<I", offered[1] << 6)
            assert cpu.mem_read(endpoint, 4) == struct.pack("<I", received_handle << 6 | 2)
            assert cpu.mem_read(endpoint + 16, 4) == struct.pack("<I", first + 64)
            assert cpu.mem_read(first + 64 + 16, 4) == struct.pack("<I", endpoint)
        cpu.emu_start(0x200099fc, 0x20009a58, count=8192)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x20009a58
        slot = cpu.reg_read(UC_ARM_REG_R6)
        assert slot == envelope + (32 if has_endpoint else 16)
        status = struct.unpack("<I", cpu.mem_read(slot + 4, 4))[0]
        assert status == cpu.reg_read(UC_ARM_REG_R0)
        return status

    assert query.startswith(b"procure name=PJFSClientConnection ")
    assert dispatch(query) == 138
    # The broker counts populated receive descriptors by their fourth word.
    status = dispatch(advertisement, has_endpoint=True)
    assert status == 0 and allocations == [20]
    expected = (131, received_handle, 0, 0)
    assert struct.unpack("<4I", cpu.mem_read(heap + 4, 16)) == expected
    results = []
    for handle, reference in zip(consumer_handles, references, strict=True):
        assert dispatch(query) == 0
        reply = struct.unpack("<4I", cpu.mem_read(envelope + 32, 16))
        assert reply == expected
        if handle == consumer_handles[0]:
            replies.append(FilesystemReply(query, bytes(cpu.mem_read(provider_space, 0x10000)),
                                          reply, endpoint, first + 64))
        # HEALTH's startup checks the nested receive descriptor before observing the command.
        destination = 0x10620
        cpu.mem_write(destination, struct.pack("<4I", 130, 0, 0, 0))
        transfer_endpoint(cpu, 0x200a3284, broker_space, envelope + 32, consumer_space, destination)
        assert struct.unpack("<4I", cpu.mem_read(destination, 16)) == (130, handle, 0, 1)
        assert cpu.mem_read(reference, 4) == struct.pack("<I", handle << 6 | 1)
        assert cpu.mem_read(reference + 32, 4) == struct.pack("<I", endpoint)
        results.append(reply)
    assert dispatch(query.replace(b"PJFSClientConnection", b"MissingConnection")) == 138
    return dict(instruction_events=trace.count, before_registration=138, registration=status, replies=results, missing_name=138,
                received_handle=received_handle, consumer_references=consumer_handles, modeled_heap_allocations=allocations)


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
    for handle in (280, 301):
        with (gzip.open(args.output / f"pjfs-{handle}.ndjson.gz", "wt") as stream,
              gzip.open(args.output / f"broker-{handle}.ndjson.gz", "wt") as broker_stream):
            results.append(replay(image, kernel, handle, stream, queries[0], broker_stream, replies))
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
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
