"""Verify root memory enumeration and kernel task construction on stock ARM code."""

import argparse
import ctypes
import hashlib
import json
import struct
from collections.abc import Callable
from pathlib import Path

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R10, UC_ARM_REG_SP,
                               UC_CPU_ARM_926)

from partition_iterator import check_partition_iteration
from initial_task_loader import construct_initial_tasks
from xeplat_receive import HealthStartupBoundary
from linked_network_startup import (check_linked_device_bindings, check_linked_network_read, initialize_linked_devices,
                                    prepare_network_sram_aperture)
from pjfs_board_memory import initialize_cache_geometry
from board_record_producer import BoardHandoff, produce_board_page
from root_board_data import compare_board_copy
from root_timer import check_repeated_root_waits, check_root_timer_delivery
from stock_tail import IMAGE_HASH
from verify_processor_query import load_kernel, make_service_machine


HEADER_STAGES = {"board-outer": 0x1b1c, "board-kernel": 0xef1b1c, "board-resource": 0x1b1c, "bank-empty": 0x1b1c, "bank-copy": 0x1b1c, "image-buffer": 0x1b1c}
BOARD_PROBES = ("board-zero", "board-pattern", *HEADER_STAGES)
TIMER_STAGES = ("timer-stepped", "timer-delayed", "timer-repeated", *BOARD_PROBES)
WAIT_STAGES = ("root-timer-wait", *TIMER_STAGES)
RESUMED_MANAGER_STAGES = ("manager-resume", "linked-devices", *WAIT_STAGES)
MANAGER_STAGES = ("manager-console", "manager-dispatch", *RESUMED_MANAGER_STAGES)
ROOT_STAGES = ("root-handoff", "root-heap", *MANAGER_STAGES)


def prepare_region_arrays(cpu: Uc, metadata: int, partitions: int, file_loader: bool = False,
                          has_boot_heap: bool = False) -> None:
    """Check native sizing, allocation, zero fill and nonoverlap across all partitions."""
    if has_boot_heap:
        heap, upper = struct.unpack("<II", cpu.mem_read(0x200c2e10, 8))
        assert (heap, upper) == (0x203f6ab0, 0x206b6ab0)
        heap_size = upper - heap
    else:
        heap = 0x1000000
        heap_size = 0x400000
        cpu.mem_map(heap, heap_size, 3)
        cpu.mem_write(heap, b"\xa5" * heap_size)
        cpu.mem_map(0x203b2000, 4096, 3)
        cpu.mem_map(0x20121000, 4096, 3)
        cpu.mem_write(0x200c2e10, struct.pack("<II", heap, heap + heap_size))
    # Model the loader's global metadata binding, heap limits and libc thread record.
    if not file_loader:
        cpu.mem_write(0x200be7e0, bytes(cpu.mem_read(metadata, 56)))
    cpu.reg_write(UC_ARM_REG_R4, 0x10a00)
    cpu.mem_write(0x10100, bytes(4))
    cpu.reg_write(UC_ARM_REG_R0, 0x10100)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    if file_loader:
        cpu.reg_write(UC_ARM_REG_R0, metadata)
        cpu.reg_write(UC_ARM_REG_R1, partitions)
        entry = 0x2000adec
    else:
        entry = 0x2009c198
    cpu.emu_start(entry, 0x11000, count=3000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
    high = int.from_bytes(cpu.mem_read(0x203b35d4, 4), "little")
    assert heap < high <= heap + heap_size
    arrays: list[tuple[int, int]] = []
    total = int.from_bytes(cpu.mem_read(metadata, 4), "little")
    for index in range(total):
        count, regions = struct.unpack("<II", cpu.mem_read(partitions + index * 64 + 4, 8))
        for descriptor in range(regions, regions + count * 32, 32):
            kind, _, _, size, _, pointer = struct.unpack("<6I", cpu.mem_read(descriptor, 24))
            if kind & 1:
                length = 4 * (size >> 12)
                assert heap <= pointer < pointer + length <= high and pointer % (4 if file_loader else 8) == 0
                assert cpu.mem_read(pointer, length) == bytes(length)
                arrays.append((pointer, pointer + length))
    arrays.sort()
    assert all(end <= following for (_, end), (following, _) in zip(arrays, arrays[1:]))
    assert len(arrays) == 1357 and sum(end - start for start, end in arrays) == 40030 * 4


def prepare_elf_source(cpu: Uc, image: bytes, base: int) -> int:
    """Execute the stock ELF reader through publication of its section-table context."""
    context = 0x10e00
    saved = cpu.context_save()
    cpu.mem_map(base, (len(image) + 4095) & ~4095, 1)
    cpu.mem_write(base, image)
    cpu.mem_write(context, bytes([0xa5]) * 20)
    cpu.reg_write(UC_ARM_REG_R0, 0)
    cpu.reg_write(UC_ARM_REG_R1, base)
    cpu.reg_write(UC_ARM_REG_R2, context + 64)
    cpu.reg_write(UC_ARM_REG_R3, context)
    cpu.emu_start(0x2000b344, 0x2000b3cc, count=2000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2000b3cc
    section_count = struct.unpack_from("<H", image, 48)[0]
    section_offset = struct.unpack_from("<I", image, 32)[0]
    assert struct.unpack("<5I", cpu.mem_read(context, 20)) == (base, 0, 32, section_count, base + section_offset)
    cpu.context_restore(saved)
    return context


def initialize_boot_streams(cpu: Uc, events: list[dict[str, int | str]], has_boot_bss: bool = False) -> None:
    """Run the stream initializer with linked BSS storage and preserve the caller frame."""
    saved = cpu.context_save()
    if not has_boot_bss:
        cpu.mem_map(0x200fa000, 4096, 3)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.emu_start(0x20098dd4, 0x11000, count=500000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
    streams = tuple(int.from_bytes(cpu.mem_read(slot, 4), "little") for slot in (0x20113ddc, 0x200ee08c))
    assert streams == (0x200fa7dc, 0x200fa7ec)
    events.append(dict(phase="stream initialization", stream3=streams[0], stream4=streams[1]))
    cpu.context_restore(saved)


def check_manager_dispatch(cpu: Uc, initial: int, idle: int, initialize_streams: bool,
                           events: list[dict[str, int | str]]) -> None:
    """Follow root after successful creation; compare the two boot output prerequisites."""
    def word(address: int) -> int:
        return int.from_bytes(cpu.mem_read(address, 4), "little")

    if not initialize_streams:
        cpu.emu_start(0x20009b8c, 0x2008999c, count=100000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2008999c
        assert word(0x203b5b4c) == initial and word(0x200ee08c) == 0
        assert cpu.reg_read(UC_ARM_REG_R5) == 46 and cpu.reg_read(UC_ARM_REG_R6) == 0
        events.append(dict(phase="boot progress character", character=46, stream=0, pc=0x2008999c))
        return

    initialize_boot_streams(cpu, events)
    cpu.emu_start(0x20009b8c, 0x20095810, count=1000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x20095810 and cpu.reg_read(UC_ARM_REG_R0) == 140
    assert word(0x203b5b4c) == initial
    events.append(dict(phase="root error", status=cpu.reg_read(UC_ARM_REG_R0), task=initial))
    cpu.emu_start(0x20095810, 0x200098b0, count=1000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200098b0
    manager = word(0x203b5b4c)
    assert manager not in (initial, idle) and word(manager + 0x90) == 254
    assert word(initial + 0x158) == 4 and word(initial + 28) == 0x20092c28
    events.append(dict(phase="ResourceManager entry", task=manager, priority=word(manager + 0x90),
                       sp=cpu.reg_read(UC_ARM_REG_SP), pc=cpu.reg_read(UC_ARM_REG_PC)))
    cpu.emu_start(0x200098b0, 0x200b72fc, count=1000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b72fc and word(0x203b5b4c) == idle
    assert word(manager + 0x158) == 21 and word(manager + 28) == 0x20092b48
    events.append(dict(phase="Idle entry", task=idle, manager_state=word(manager + 0x158),
                       manager_resume=word(manager + 28)))


def check_root_timer_wait(cpu: Uc, initial: int, manager: int, idle: int,
                          events: list[dict[str, int | str]]) -> None:
    """Resume root through the first timed wait and verify both saved task frames."""
    for page in (0x20111000, 0x2012f000, 0x200f1000, 0x203b1000, 0x20125000):
        cpu.mem_map(page, 4096, 3)
    cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0x200833c4, count=4000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200833c4
    assert cpu.mem_read(0x203b5b4c, 4) == struct.pack("<I", initial)
    duration = struct.unpack("<II", cpu.mem_read(cpu.reg_read(UC_ARM_REG_R0), 8))
    assert duration == (0, 0x20000000)
    events.append(dict(phase="root wait requested", pc=0x200833c4, high=duration[0], low=duration[1]))
    cpu.emu_start(0x200833c4, 0x200b72fc, count=1000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b72fc
    assert cpu.mem_read(0x203b5b4c, 4) == struct.pack("<I", idle)
    for task, name, resume in ((initial, "Initial", 0x20090af8), (manager, "ResourceManager", 0x20092b48)):
        assert cpu.mem_read(task + 0x158, 4) == struct.pack("<I", 21)
        assert cpu.mem_read(task + 28, 4) == struct.pack("<I", resume)
        events.append(dict(phase="waiting at Idle dispatch", task=name, state=21, resume=resume))
    events.append(dict(phase="Idle entry", task=idle, pc=cpu.reg_read(UC_ARM_REG_PC)))


def check_root_handoff(cpu: Uc, initial: int, idle: int, trace: Path | None, stage: str,
                       board_page: BoardHandoff | None, config_object: int = 0,
                       network_sram_fill: int | None = None, *, has_boot_bss: bool = False) -> list[dict[str, int | str]] | None:
    """Follow the dispatched Initial task through its first suspension on this fixture."""
    if not has_boot_bss:
        # The linked device constructors already mapped the upper 4 KiB of their BSS pair.
        bss_length = 0x1000 if config_object else 0x2000
        for base, size in ((0x200d5000, 0x19000), (0x20113000, 0x2000), (0x2011e000, bss_length),
                           (0x20121000, 4096), (0x20124000, 4096), (0x20126000, 4096), (0x203b2000, 4096)):
            cpu.mem_map(base, size, 3)
    events: list[dict[str, int | str]] = []

    def observe(machine: Uc, address: int, size: int, phase: str) -> None:
        """Record the task creation arguments and the status returned by stock execution."""
        event: dict[str, int | str] = dict(phase=phase, pc=address, r0=machine.reg_read(UC_ARM_REG_R0))
        if phase == "create":
            name = bytes(machine.mem_read(machine.reg_read(UC_ARM_REG_R3), 16)).split(b"\0")[0].decode()
            event.update(name=name, entry=machine.reg_read(UC_ARM_REG_R1), stack_size=machine.reg_read(UC_ARM_REG_R2))
        events.append(event)

    heap_requests: list[tuple[int, int, int, int]] = []

    def observe_heap(machine: Uc, address: int, size: int, data: object) -> None:
        """Record growth requests while the observed task creation is active."""
        if events and events[-1]["phase"] == "create":
            lower, upper = struct.unpack("<II", machine.mem_read(machine.reg_read(UC_ARM_REG_R5), 8))
            heap_requests.append((lower, upper, machine.reg_read(UC_ARM_REG_R1), machine.reg_read(UC_ARM_REG_R6)))

    heap_hook = cpu.hook_add(UC_HOOK_CODE, observe_heap, begin=0x20098c4c, end=0x20098c4c)
    create_hook = cpu.hook_add(UC_HOOK_CODE, observe, user_data="create", begin=0x20009b88, end=0x20009b88)
    return_hook = cpu.hook_add(UC_HOOK_CODE, observe, user_data="return", begin=0x20009b8c, end=0x20009b8c)
    if stage != "root-handoff":
        saved = cpu.context_save()
        cpu.mem_map(0x203f6000, 0x206b6000 - 0x203f6000, 3)
        cpu.emu_start(0x200b5274, 0x200b528c, count=6)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b528c
        assert struct.unpack("<II", cpu.mem_read(0x200c2e10, 8)) == (0x203f6ab0, 0x206b6ab0)
        cpu.context_restore(saved)
        if stage in RESUMED_MANAGER_STAGES:
            cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0x200b3478, count=40000000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b3478
            initialize_boot_streams(cpu, events, has_boot_bss)
        cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0x20009b8c, count=40000000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x20009b8c and cpu.reg_read(UC_ARM_REG_R0) == 0
        if stage in RESUMED_MANAGER_STAGES:
            assert not heap_requests and events[-1]["name"] == "ResourceManager"
            cpu.hook_del(return_hook)
            events.append(dict(phase="return", pc=0x20009b8c, r0=0))
            cpu.emu_start(0x20009b8c, 0x200098b0, count=1000000)
            manager = int.from_bytes(cpu.mem_read(0x203b5b4c, 4), "little")
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x200098b0 and manager not in (initial, idle)
            assert cpu.mem_read(manager + 0x90, 4) == struct.pack("<I", 254)
            saved_sp, saved_pc = struct.unpack("<II", cpu.mem_read(initial + 24, 8))
            assert cpu.mem_read(initial + 0x158, 4) == struct.pack("<I", 21)
            assert (saved_sp, saved_pc) == (0x206ba91c, 0x20090ba0)
            events.append(dict(phase="ResourceManager entry", task=manager, root_state=21, root_resume=saved_pc))
            cpu.emu_start(0x200098b0, saved_pc, count=1000000)
            assert cpu.reg_read(UC_ARM_REG_PC) == saved_pc and cpu.reg_read(UC_ARM_REG_SP) == saved_sp
            assert cpu.mem_read(0x203b5b4c, 4) == struct.pack("<I", initial)
            events.append(dict(phase="root resumed", task=initial, pc=saved_pc, sp=saved_sp))
            if stage == "linked-devices":
                check_linked_network_read(cpu, config_object, network_sram_fill, events)
                return events
            if stage in WAIT_STAGES:
                check_root_timer_wait(cpu, initial, manager, idle, events)
                if stage != "root-timer-wait":
                    check_root_timer_delivery(cpu, initial, manager, idle, stage == "timer-stepped", events)
                    if stage in ("timer-repeated", *BOARD_PROBES):
                        check_repeated_root_waits(cpu, initial, idle, events)
                        if stage in BOARD_PROBES:
                            compare_board_copy(cpu, stage, events, board_page)
            if stage == "image-buffer":
                return events
            if trace is not None:
                trace.write_text("".join(json.dumps(event) + "\n" for event in events))
            if stage == "manager-resume":
                cpu.hook_del(heap_hook)
                cpu.hook_del(create_hook)
                return events
            return
        assert heap_requests == [(0x203f6ab0, 0x206b6ab0, 0x203f7ab0, 4096)]
        assert len(events) == 1 and events[0]["name"] == "ResourceManager"
        events.append(dict(phase="heap growth", lower=0x203f6ab0, upper=0x206b6ab0, proposed_end=0x203f7ab0, bytes=4096))
        cpu.hook_del(return_hook)
        events.append(dict(phase="return", pc=cpu.reg_read(UC_ARM_REG_PC), r0=cpu.reg_read(UC_ARM_REG_R0)))
        if stage in ("manager-console", "manager-dispatch"):
            check_manager_dispatch(cpu, initial, idle, stage == "manager-dispatch", events)
        if trace is not None:
            trace.write_text("".join(json.dumps(event) + "\n" for event in events))
        return
    cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0x200b0a00, count=40000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b0a00
    assert events == [dict(phase="create", pc=0x20009b88, r0=254, name="ResourceManager",
                           entry=0x200098b0, stack_size=1536), dict(phase="return", pc=0x20009b8c, r0=161)]
    assert heap_requests == [(4096, 4096, 8192, 4096)] * 2 + [(4096, 4096, 5956, 1860)]
    for index, (lower, upper, proposed, amount) in enumerate(heap_requests, start=1):
        events.insert(index, dict(phase="heap growth", lower=lower, upper=upper, proposed_end=proposed, bytes=amount))
    saved_sp, saved_pc = struct.unpack("<II", cpu.mem_read(initial + 24, 8))
    assert (saved_sp, saved_pc) == (0x206baa28, 0x20092c28)
    events.append(dict(phase="suspended", task=initial, saved_sp=saved_sp, saved_pc=saved_pc))
    cpu.emu_start(0x200b0a00, 0x200b72fc, count=50000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b72fc and cpu.reg_read(UC_ARM_REG_SP) == 0x203b5aa8
    assert cpu.mem_read(0x203b5b4c, 4) == struct.pack("<I", idle)
    events.append(dict(phase="Idle entry", task=idle, pc=0x200b72fc, sp=0x203b5aa8))
    if trace is not None:
        trace.write_text("".join(json.dumps(event) + "\n" for event in events))


def check_root_boot(kernel: bytes, image: bytes | None = None, trace: Path | None = None,
                    prepare: bool = False, elf_source: bool = False, iterate: bool = False, board_mib: int = 64, translation_tables: bool = False,
                    copy_stacks: bool = False, boot_clocks: bool = False, publish_request: bool = False,
                    startup_stage: str | None = None, board_page: BoardHandoff | None = None,
                    hold_retry_clock: bool = False, sram_fill: int | None = None,
                    i2c_inputs: tuple[int, int] | None = None, dhcp_counter: int | None = None,
                    xeplat_selector: int | None = None, attach_observers: Callable[[Uc], None] | None = None,
                    network_sram_fill: int | None = None, explore_health_to: HealthStartupBoundary | None = None) -> None:
    """Check the objects and task frames produced by the board startup slice."""
    cpu = make_service_machine(kernel, UC_CPU_ARM_926)
    if attach_observers is not None:
        attach_observers(cpu)
    milestones: list[dict[str, int | str]] = []

    def observe_phase(machine: Uc, pc: int, size: int, phase: str) -> None:
        """Capture registers at executed boot and loader call sites."""
        milestones.append(dict(phase=phase, pc=pc, sp=machine.reg_read(UC_ARM_REG_SP),
                               r0=machine.reg_read(UC_ARM_REG_R0), r1=machine.reg_read(UC_ARM_REG_R1)))

    if trace is not None and not iterate:
        for pc, phase in ((0x20013888, "board enumeration"), (0x2009e028, "root construction"),
                          (0x2009e2bc, "root table growth result"), (0x2009e480, "root task construction"),
                          (0x2009d6e0, "Initial entry"), (0x2009d380, "board-region donation"),
                          (0x2009584c, "page source"), (0x2008b79c, "partition construction"),
                          (0x2009a3d4, "namespace construction"), (0x2008b3e4, "partition region")):
            cpu.hook_add(UC_HOOK_CODE, observe_phase, user_data=phase, begin=pc, end=pc)
    if prepare and trace is not None and not iterate:
        for pc, phase in ((0x2009c198, "prepare descriptor arrays"), (0x200b6fb0, "store page handle")):
            cpu.hook_add(UC_HOOK_CODE, observe_phase, user_data=phase, begin=pc, end=pc)
    if elf_source and trace is not None and not iterate:
        for pc, phase in ((0x2000b344, "read ELF header"), (0x2008b0b8, "resolve ELF section"),
                          (0x2008b980, "region return"), (0x2008ba08, "deliver reserve page"),
                          (0x2008ba78, "clear construction flag")):
            cpu.hook_add(UC_HOOK_CODE, observe_phase, user_data=phase, begin=pc, end=pc)
    initialize_cache_geometry(cpu)
    cpu.mem_protect(0x200be000, 0x5000, 3)
    dram_end = 0x20000000 + board_mib * 1024**2
    dram = None
    dram_base = 0x221bd000
    for address, length in ((0x203b6000, 4096), (0x200d4000, 4096), (0x200ee000, 4096), (0x20127000, 8192), (0x203b3000, 8192),
                            (0x206b6000, 0x6000), (dram_base, dram_end - dram_base)):
        if copy_stacks and address == dram_base:
            dram = ctypes.create_string_buffer(length)
            cpu.mem_map_ptr(address, length, 3, ctypes.addressof(dram))
        else:
            cpu.mem_map(address, length, 3)
    cpu.mem_map(0xc0000000, 4096, 1)
    cpu.mem_write(0xc0000024, struct.pack("<I", {64: 3, 128: 6}[board_mib]))
    cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
    cpu.reg_write(UC_ARM_REG_R5, struct.unpack_from("<I", kernel, 0x9df60)[0])
    if translation_tables:
        # Provide RAM at the linked first-level table, then run its stock boot initialization.
        saved = cpu.context_save()
        cpu.mem_map(0xa0004000, 0x4000, 3)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(0x200b2b98, 0x11000, count=30000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
        assert cpu.mem_read(0xa0008468, 4) == struct.pack("<I", 128)
        assert cpu.mem_read(0x203b5be4, 4) == struct.pack("<I", 16)
        cpu.context_restore(saved)
    if boot_clocks:
        saved = cpu.context_save()
        cpu.mem_map(0x200ef000, 4096, 3)
        cpu.mem_protect(0xc0000000, 4096, 3)
        cpu.reg_write(UC_ARM_REG_R5, 0)
        cpu.emu_start(0x2001e93c, 0x2001e960, count=50000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2001e960
        assert cpu.mem_read(0x203b5b14, 4) == struct.pack("<I", 1)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(0x200b6b3c, 0x11000, count=50000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
        cpu.context_restore(saved)
    clocks = int.from_bytes(cpu.mem_read(0x203b5b14, 4), "little")
    assert clocks == (2 if boot_clocks else 0)
    devices: list[tuple[int, str]] = []
    if startup_stage == "linked-devices":
        prepare_network_sram_aperture(cpu)
        devices = initialize_linked_devices(cpu)
    device_count = len(devices)
    growth: list[int] = []

    def record_growth(machine: Uc, address: int, size: int, data: object) -> None:
        """Collect the real return statuses seen by the root allocation retry loop."""
        growth.append(machine.reg_read(UC_ARM_REG_R0))

    cpu.hook_add(UC_HOOK_CODE, record_growth, begin=0x2009e2bc, end=0x2009e2bc)
    cpu.emu_start(0x2009ec98, 0x2009ed6c, count=30000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009ed6c and growth == [207, 207, 207, 0]
    space, table, count = struct.unpack("<3I", cpu.mem_read(0x203b5670, 12))
    assert (space, table, count) == (0x221bd000, 0x20127f74, 126)
    assert cpu.mem_read(space + 0x14, 8) == bytes(8)
    slots, inline, inline_count, directory = struct.unpack("<4I", cpu.mem_read(space + 0x38, 16))
    assert (slots, inline, inline_count, directory) == (139 + clocks + device_count, space + 448, 57, space + 3 * 4096)
    leaves = struct.unpack("<II", cpu.mem_read(directory, 8))
    assert leaves == (space + 4096, space + 8192)

    def record(slot: int) -> int:
        """Locate one record using the directory published during this boot."""
        if slot <= inline_count:
            return inline + (slot - 1) * 64
        leaf, index = divmod(slot - inline_count - 1, 64)
        return leaves[leaf] + index * 64

    rows = struct.iter_unpack("<5I", cpu.mem_read(table, count * 20))
    slot = 1
    for index, (flags, _group, lower, upper, name) in enumerate(rows):
        if flags & 0x10000:
            continue
        slot += 1
        if index == 3:
            assert lower == 0x221bc001
            lower = space + 6 * 4096  # Boot advances the bound after creating Initial and Idle.
        region = record(slot)
        assert cpu.mem_read(region, 4) == struct.pack("<I", slot << 6 | 4)
        assert cpu.mem_read(region + 20, 12) == struct.pack("<3I", space, lower, upper)
        if slot == 120:
            assert (lower, upper) == (0xd000a000, 0xd003ffff)
            assert bytes(cpu.mem_read(name, 11)) == b"MRSRAM_CFG\0"
    assert slot == 125
    config_object = check_linked_device_bindings(cpu, devices, record, slot + 1 + clocks) if devices else 0

    initial_slot = 126 + clocks + device_count
    for slot, name, entry, lower, upper, priority in (
        (initial_slot, b"Initial", 0x2009d6e0, 0x206b6b50, 0x206bab50, 255),
        (initial_slot + 2, b"Idle", 0x200b72fc, 0x203b56ac, 0x203b5aac, 0),
    ):
        obj = record(slot)
        assert cpu.mem_read(obj, 4) == struct.pack("<I", slot << 6 | 6)
        task = int.from_bytes(cpu.mem_read(obj + 16, 4), "little")
        assert cpu.mem_read(task + 24, 8) == struct.pack("<II", upper - (4 if name == b"Idle" else 0), entry)
        assert cpu.mem_read(task + 0x78, 4) == struct.pack("<I", space)
        assert cpu.mem_read(task + 0x88, 4) == struct.pack("<I", obj)
        assert cpu.mem_read(task + 0x90, 4) == struct.pack("<I", priority)
        assert cpu.mem_read(task + 0x1ec, 8) == struct.pack("<II", lower, upper)
        pointer, length = struct.unpack("<II", cpu.mem_read(task + 0xc4, 8))
        assert length == len(name) and cpu.mem_read(pointer, length + 1) == name + b"\0"
    free_head = struct.pack("<I", record(initial_slot + 4))
    assert cpu.mem_read(space + 0x34, 4) == free_head

    # The baseline selects Initial directly. The scheduler variant enters through the boot dispatcher.
    initial = int.from_bytes(cpu.mem_read(record(initial_slot) + 16, 4), "little")
    sp, pc = struct.unpack("<II", cpu.mem_read(initial + 24, 8))
    if startup_stage in ("schedule-root", "scan-endpoint", "scan-receive", "fan-create", "fan-region-child", "fan-platform", "fan-reload", "fan-path", "fan-broker", "manager-load", *ROOT_STAGES):
        # Reserve a scheduler stack distinct from the fixture's later supervisor stacks.
        cpu.mem_map(0x1800000, 0x4000, 3)
        cpu.reg_write(UC_ARM_REG_SP, 0x1804000)
        cpu.mem_map(0x20129000, 4096, 3)
        cpu.mem_protect(0x200c2000, 4096, 3)
        cpu.emu_start(0x2009edac, pc, count=100000)
        assert cpu.reg_read(UC_ARM_REG_PC) == pc and cpu.reg_read(UC_ARM_REG_SP) == sp
        assert cpu.mem_read(0x203b5b4c, 4) == struct.pack("<I", initial)
        assert cpu.mem_read(0x200c2eb8, 8) == struct.pack("<II", 0x1803fa4, 0x2009f428)
        if startup_stage in ROOT_STAGES:
            idle = int.from_bytes(cpu.mem_read(record(initial_slot + 2) + 16, 4), "little")
            boot_events = check_root_handoff(cpu, initial, idle, trace, startup_stage, board_page,
                                             config_object, network_sram_fill)
            if startup_stage == "linked-devices":
                assert boot_events is not None
                if trace is not None:
                    rows = [dict(phase="linked device installed", name=name, device=driver, slot=slot, record=record(slot))
                            for slot, (driver, name) in enumerate(devices, start=126 + clocks)]
                    trace.write_text("".join(json.dumps(row) + "\n" for row in (*rows, *boot_events)))
                return
            if startup_stage == "image-buffer":
                assert boot_events is not None and dram is not None and image is not None
                metadata = cpu.reg_read(UC_ARM_REG_R0)
                partitions = int.from_bytes(cpu.mem_read(metadata + 4, 4), "little")
                source, = [int(row["handle"]) for row in boot_events
                           if row.get("phase") == "CONGKIMG lookup" and row["status"] == 0]
                target, = struct.unpack("<I", cpu.mem_read(source + 32, 4))
                assert int.from_bytes(cpu.mem_read(source, 4), "little") & 63 == 1
                assert int.from_bytes(cpu.mem_read(target, 4), "little") & 63 == 2
                boot_events.extend(construct_initial_tasks(cpu, image, metadata, partitions, dram_base,
                                                          dram, startup_stage=startup_stage, hold_retry_clock=hold_retry_clock, sram_fill=sram_fill, i2c_inputs=i2c_inputs, dhcp_counter=dhcp_counter, xeplat_selector=xeplat_selector,
                                                          explore_health_to=explore_health_to))
                transfers = [row for row in boot_events if row.get("name") == "CONGKIMG" and "reference" in row]
                entered_peer_startup = any(row.get("event") == "platform provider pending during peer initialization"
                                           for row in boot_events)
                assert bool(transfers) == entered_peer_startup
                if entered_peer_startup:
                    peer, = transfers
                    assert peer["partition"] == 23 and peer["target"] == target and peer["reference"] != source
                    peer_target = cpu.mem_read(int(peer["reference"]) + 32, 4)
                    assert peer_target == cpu.mem_read(source + 32, 4) == struct.pack("<I", target)
                    boot_events.append(dict(event="peer and ILOMAIN reference the same endpoint", root_reference=source,
                                            peer_reference=peer["reference"], target=target))
                if trace is not None:
                    trace.write_text("".join(json.dumps(event) + "\n" for event in boot_events))
            return
    else:
        cpu.mem_write(0x203b5b4c, struct.pack("<I", initial))
        cpu.mem_write(0x203b5b34, bytes(4))  # Model completion of the dispatch into Initial.
        cpu.reg_write(UC_ARM_REG_SP, sp)
    receive_event = None
    if startup_stage == "manager-load":
        idle = int.from_bytes(cpu.mem_read(record(128 + clocks) + 16, 4), "little")
        receives: list[tuple[int, int, int, int]] = []

        def record_receive(machine: Uc, address: int, size: int, data: object) -> None:
            """Identify the receive posted by ResourceManager before its wait."""
            owner = int.from_bytes(machine.mem_read(0x203b5b4c, 4), "little")
            receives.append((owner, machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1),
                             machine.reg_read(UC_ARM_REG_R2)))

        loader_waits: list[tuple[int, int, int, int]] = []

        def record_loader_wait(machine: Uc, address: int, size: int, data: object) -> None:
            """Capture the loader's own wait before control passes to Idle."""
            task = int.from_bytes(machine.mem_read(0x203b5b4c, 4), "little")
            loader_waits.append((task, machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1),
                                 machine.reg_read(UC_ARM_REG_R2)))

        hook = cpu.hook_add(UC_HOOK_CODE, record_receive, begin=0x200099d8, end=0x200099d8)
        loader_hook = cpu.hook_add(UC_HOOK_CODE, record_loader_wait, begin=0x2000dca8, end=0x2000dca8)
        try:
            check_root_handoff(cpu, initial, idle, None, "root-timer-wait", None)
        finally:
            cpu.hook_del(hook)
            cpu.hook_del(loader_hook)
        (loader, wait_selector, first_output, second_output), = loader_waits
        name, length = struct.unpack("<II", cpu.mem_read(loader + 0xc4, 8))
        assert bytes(cpu.mem_read(name, length)) == b"LoaderTask"
        assert cpu.mem_read(loader + 0xdc, 8) == bytes(8)
        assert cpu.mem_read(loader + 28, 4) == struct.pack("<I", 0x20092b48)
        assert cpu.mem_read(loader + 0x158, 4) == struct.pack("<I", 21)
        assert wait_selector == 1 and loader not in (idle, initial)
        manager, request, peer, descriptor = receives[-1]
        assert cpu.mem_read(manager + 28, 4) == struct.pack("<I", 0x20092b48)
        assert cpu.mem_read(manager + 0x158, 4) == struct.pack("<I", 21)
        assert cpu.mem_read(0x203b33a0, 4) == struct.pack("<I", peer)
        assert cpu.mem_read(peer + 12, 4) == struct.pack("<I", request)
        assert cpu.mem_read(request + 36, 4) == struct.pack("<I", descriptor)
        receive_event = dict(event="ResourceManager waiting on root endpoint", task=manager, peer=peer,
                             request=request, descriptor=descriptor, loader_task=loader, loader_wait_pc=0x2000dca8,
                             loader_wait_selector=wait_selector, loader_first_output=first_output,
                             loader_second_output=second_output, loader_resume=0x20092b48,
                             loader_state=21, loader_timing_high=0, loader_timing_low=0)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b72fc
        # Enter the same offline loader fixture with its scratch stack; retain the boot task and heap.
        cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
    else:
        cpu.emu_start(pc, 0x2009d708, count=256)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009d708
        assert cpu.mem_read(0x200ee094, 4) == struct.pack("<I", record(1))
        initial_context = cpu.context_save()
        # Call the loader's real page source on exactly that root state.
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(0x2009584c, 0x11000, count=512)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(space + 0x34, 4) == free_head

        # Resume enumeration on the same task and namespace, then select the page-donation loop.
        cpu.context_restore(initial_context)
        cpu.mem_write(0x203b5b50, struct.pack("<I", space))
        cpu.emu_start(0x2009d708, 0x2009d7b8, count=30000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009d7b8
        if startup_stage in ("scan-endpoint", "scan-receive", "fan-epoch", "fan-create", "fan-region-child", "fan-platform", "fan-reload", "fan-path", "fan-broker"):
            for page in (0x2011e000, 0x20114000):
                cpu.mem_map(page, 4096, 3)
            assert cpu.mem_read(0x200ef398, 4) == bytes(4)
            cpu.emu_start(0x2009d7b8, 0x2009d81c, count=1000000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009d81c
            assert cpu.mem_read(0x200ef398, 4) == struct.pack("<I", 1)
            assert cpu.mem_read(0x200ef3dc, 8) == struct.pack("<II", 60, 0)
        cpu.emu_start(0x2009d81c, 0x2009d888, count=130000000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009d888
        if startup_stage == "fan-broker":
            assert bytes(cpu.mem_read(0x203b33a0, 8)) == bytes(8)
            cpu.emu_start(0x2009d888, 0x2009d89c, count=100000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009d89c and cpu.reg_read(UC_ARM_REG_R0) == 0
        head, count = struct.unpack("<II", cpu.mem_read(space + 0x14, 8))
        assert (head, count) == (dram_end - 0xc000, (dram_end - 0x24000000) // 4096 + 7550)
        assert cpu.mem_read(0x203b564c, 4) == struct.pack("<I", 12)
    if image is None:
        if trace is not None:
            trace.write_text("".join(json.dumps(row) + "\n" for row in milestones))
        return

    # The archived descriptors begin with empty page-handle array fields.
    assert hashlib.sha256(image).hexdigest() == IMAGE_HASH
    metadata = 0x3d85000
    phoff = struct.unpack_from("<I", image, 28)[0]
    entsize, phnum = struct.unpack_from("<HH", image, 42)
    headers = (struct.unpack_from("<8I", image, phoff + i * entsize) for i in range(phnum))
    segment, = (header for header in headers if header[0] == 1 and header[2] == metadata)
    _, offset, _, _, file_size, memory_size, flags, _ = segment
    assert flags == 6 and file_size <= memory_size and offset + file_size <= len(image)
    cpu.mem_map(metadata, (memory_size + 4095) & ~4095, 3)
    cpu.mem_write(metadata, image[offset:offset + file_size])
    partitions = int.from_bytes(cpu.mem_read(metadata + 4, 4), "little")
    if prepare:
        assert cpu.mem_read(0x200be7e0, 4) == bytes(4)
        prepare_region_arrays(cpu, metadata, partitions, file_loader=iterate and elf_source,
                              has_boot_heap=startup_stage == "manager-load")
    source = prepare_elf_source(cpu, image, 0x50000000 if copy_stacks else 0x5000000) if elf_source else 0
    if iterate:
        check_partition_iteration(cpu, image, metadata, partitions, space, source, board_mib, trace, translation_tables, dram_base, dram, publish_request, startup_stage, receive_event)
        return
    partition = partitions + 12 * 64
    cpu.reg_write(UC_ARM_REG_R0, metadata)
    cpu.reg_write(UC_ARM_REG_R1, 12)
    cpu.reg_write(UC_ARM_REG_R2, source)
    cpu.reg_write(UC_ARM_REG_R3, 1)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    if elf_source:
        region_statuses: list[int] = []

        def record_region(machine: Uc, pc: int, size: int, data: object) -> None:
            """Observe the return from each per-descriptor construction call."""
            region_statuses.append(machine.reg_read(UC_ARM_REG_R0))

        cpu.hook_add(UC_HOOK_CODE, record_region, begin=0x2008b980, end=0x2008b980)
        cpu.emu_start(0x2008b79c, 0x11000, count=6000000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        descriptor_count = int.from_bytes(cpu.mem_read(partition + 4, 4), "little")
        assert descriptor_count and region_statuses == [0] * descriptor_count
    else:
        # Stop before the first page-handle store to the absent descriptor array.
        cpu.emu_start(0x2008b79c, 0x200b6fb0, count=200000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b6fb0
        regions = int.from_bytes(cpu.mem_read(partition + 8, 4), "little")
        assert cpu.reg_read(UC_ARM_REG_R10) == regions + 32
        array = int.from_bytes(cpu.mem_read(regions + 32 + 20, 4), "little")
        assert cpu.reg_read(UC_ARM_REG_R0) == array
        if prepare:
            handle = cpu.reg_read(UC_ARM_REG_R1)
            assert array and handle and cpu.mem_read(array, 4) == bytes(4)
            assert int.from_bytes(cpu.mem_read(handle, 4), "little") & 63 == 4
            cpu.emu_start(0x200b6fb0, 0x200b7044, count=200000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b7044
            assert cpu.mem_read(array, 4) == struct.pack("<I", handle)
            assert cpu.reg_read(UC_ARM_REG_R1) == 0
        else:
            assert array == 0
    owner = int.from_bytes(cpu.mem_read(partition + 24, 4), "little")
    assert int.from_bytes(cpu.mem_read(owner, 4), "little") & 63 == 3
    assert cpu.mem_read(owner + 16, 4) == struct.pack("<I", head)
    assert cpu.mem_read(head, 4) == struct.pack("<I", owner)
    assert cpu.mem_read(head + 0x3c, 8) == struct.pack("<II", head + 704, 53)
    assert cpu.mem_read(head + 0x158, 8) == struct.pack("<II", 70, head + 424)
    assert cpu.mem_read(head + 0x170, 4) == struct.pack("<I", 0 if elf_source else 4096)
    assert cpu.mem_read(space + 0x18, 4) == struct.pack("<I", 7377 if elf_source else count - (2 if prepare else 1))
    if elf_source:
        reserve, pages = struct.unpack("<II", cpu.mem_read(head + 0x14, 8))
        assert pages == 15 and reserve != 0
    if trace is not None:
        trace.write_text("".join(json.dumps(row) + "\n" for row in milestones))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("elf", type=Path, nargs="?")
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--prepare-regions", action="store_true", help="execute the native descriptor sizing pass")
    parser.add_argument("--elf-source", action="store_true", help="supply the stock ELF reader context to the constructor")
    parser.add_argument("--iterate", action="store_true", help="let the native iterator select partitions")
    parser.add_argument("--board-mib", type=int, choices=(64, 128), default=64)
    parser.add_argument("--translation-tables", action="store_true", help="run the native mapping initializer before root creation")
    parser.add_argument("--copy-stacks", action="store_true", help="back native initial-task stack copies with shared DRAM")
    parser.add_argument("--boot-clocks", action="store_true", help="register both native boot clocks before constructing root")
    parser.add_argument("--publish-request", action="store_true", help="run the native dispatcher request-publication slice for HEALTH")
    parser.add_argument("--startup-stage", choices=("manager-load", "fan-broker", "fan-path", "fan-reload", "fan-platform", "fan-create", "fan-region-child", "scan-endpoint", "scan-receive", "fan-epoch", "fan-sleep", "bind-companions", "activate-initial", "schedule-root", *ROOT_STAGES),
                        help="last startup integration stage to execute")
    parser.add_argument("--hold-retry-clock", action="store_true",
                        help="deliver the HEALTH retry deadline after PJFS client endpoint registration")
    parser.add_argument("--pjfs-sram-fill", type=int, choices=(0, 255),
                        help="initialize disposable PJFS configuration SRAM with this byte and follow HEALTH past its first PJFS reply")
    parser.add_argument("--i2c-inputs", type=int, nargs=2, metavar=("HALFWORD", "BYTE"),
                        help="continue with two synthetic decimal i2c register samples")
    parser.add_argument("--dhcp-counter", type=int, metavar="UINT64",
                        help="supply one synthetic 64-bit board sample when the DHCPv6 child first reads it")
    parser.add_argument("--xeplat-selector", type=int, metavar="UINT12",
                        help="continue with a synthetic selector and three zero platform attribute words")
    parser.add_argument("--network-sram-fill", type=int, choices=(0, 255),
                        help="back the linked-devices network configuration aperture with a synthetic byte")
    args = parser.parse_args()
    if args.xeplat_selector is not None and (args.dhcp_counter is None or not 0 <= args.xeplat_selector <= 4095):
        parser.error("--xeplat-selector requires --dhcp-counter and an unsigned 12-bit decimal value")
    if args.network_sram_fill is not None and args.startup_stage != "linked-devices":
        parser.error("--network-sram-fill requires --startup-stage linked-devices")
    if args.dhcp_counter is not None and (args.i2c_inputs is None or not 0 <= args.dhcp_counter < 1 << 64):
        parser.error("--dhcp-counter requires --i2c-inputs and an unsigned 64-bit decimal value")
    if args.i2c_inputs is not None:
        halfword, byte = args.i2c_inputs
        if args.pjfs_sram_fill is None or not (0 <= halfword <= 65535 and 0 <= byte <= 255):
            parser.error("--i2c-inputs requires --pjfs-sram-fill and values in 0..65535 and 0..255")
    if args.pjfs_sram_fill is not None and not args.hold_retry_clock:
        parser.error("--pjfs-sram-fill requires --hold-retry-clock")
    if args.hold_retry_clock and args.startup_stage != "image-buffer":
        parser.error("--hold-retry-clock requires --startup-stage image-buffer")
    if args.startup_stage and not args.publish_request:
        parser.error("--startup-stage requires --publish-request")
    if args.publish_request and not args.boot_clocks:
        parser.error("--publish-request requires --boot-clocks")
    if args.boot_clocks and not args.copy_stacks:
        parser.error("--boot-clocks requires --copy-stacks")
    if args.copy_stacks and not args.translation_tables:
        parser.error("--copy-stacks requires --translation-tables")
    if args.translation_tables and args.board_mib != 128:
        parser.error("--translation-tables requires the 128 MiB iterator experiment")
    if args.iterate and not args.prepare_regions:
        parser.error("--iterate requires --prepare-regions")
    if args.board_mib == 128 and not (args.iterate and args.elf_source):
        parser.error("the 128 MiB comparison requires --iterate and --elf-source")
    if args.elf_source and not args.prepare_regions:
        parser.error("--elf-source requires --prepare-regions")
    if args.prepare_regions and args.elf is None:
        parser.error("--prepare-regions requires the archived application ELF")
    board_page = produce_board_page(args.firmware, HEADER_STAGES[args.startup_stage]) if args.startup_stage in HEADER_STAGES else None
    check_root_boot(load_kernel(args.firmware), args.elf.read_bytes() if args.elf else None, args.trace, args.prepare_regions, args.elf_source, args.iterate, args.board_mib, args.translation_tables, args.copy_stacks, args.boot_clocks, args.publish_request, args.startup_stage, board_page, args.hold_retry_clock, args.pjfs_sram_fill,
                    tuple(args.i2c_inputs) if args.i2c_inputs is not None else None, args.dhcp_counter, args.xeplat_selector,
                    network_sram_fill=args.network_sram_fill)
    if args.startup_stage in MANAGER_STAGES:
        print(f"Matched {args.startup_stage} after native ResourceManager creation")
        raise SystemExit(0)
    if args.startup_stage == "root-heap":
        print("Matched ResourceManager creation using stock heap initialization")
        raise SystemExit(0)
    if args.startup_stage == "root-handoff":
        print("Matched root ResourceManager creation failure and native Idle dispatch")
        raise SystemExit(0)
    if args.iterate:
        print(f"Matched native partition iteration on the {args.board_mib} MiB board fixture")
        raise SystemExit(0)
    print("Matched 124 root regions, both kernel task frames and the 7,550-page board reserve")
    if args.elf_source:
        print("Matched the ELF context and all PJFS region returns through constructor completion")
    elif args.prepare_regions:
        print("Matched 1,357 native region arrays and the first PJFS page-handle store")
    if args.elf and not args.elf_source:
        print("Matched PJFS namespace creation from the root reserve through its second region descriptor")
