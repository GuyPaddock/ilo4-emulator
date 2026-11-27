"""Replay PJFS endpoint creation and its first service advertisement through its first broker send."""

import argparse
import gzip
import hashlib
import json
import struct
from pathlib import Path
from typing import TextIO

from unicorn import UC_ARCH_ARM, UC_HOOK_INTR, UC_MODE_ARM, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_SP)

from health_lifecycle import Trace, map_partition
from stock_tail import IMAGE_HASH
from verify_processor_query import load_kernel, make_service_machine


def allocate_pair(kernel: bytes, first_handle: int) -> tuple[int, int]:
    """Run the native pair allocator in an indexed space with two modeled free slots."""
    cpu = make_service_machine(kernel, None)
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 58)
    assert (adapter, kind) == (24, 3)
    space, first, second = 0x10300, 0x10900, 0x10940
    cpu.mem_write(0x10478, struct.pack("<I", space))
    cpu.mem_write(0x10810, struct.pack("<I", space))
    cpu.mem_write(space + 8, struct.pack("<I", 1))
    cpu.mem_write(space + 0x34, struct.pack("<I", first))
    for index, (record, peer) in enumerate(((first, second), (second, first))):
        cpu.mem_write(record, struct.pack("<I", (first_handle + index) << 6))
        cpu.mem_write(record + 16, struct.pack("<II", peer, peer))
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


def replay(image: bytes, kernel: bytes, first_handle: int, stream: TextIO) -> dict:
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
        pairs.append(allocate_pair(kernel, first_handle))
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
    return dict(packet=packet, instructions=trace.count, handles=pairs[0], descriptor=words, service="PJFSClientConnection",
                verb="reglink", entry=0x13114, stop=cpu.reg_read(UC_ARM_REG_PC))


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
    results = []
    for handle in (280, 301):
        with gzip.open(args.output / f"pjfs-{handle}.ndjson.gz", "wt") as stream:
            results.append(replay(image, kernel, handle, stream))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
