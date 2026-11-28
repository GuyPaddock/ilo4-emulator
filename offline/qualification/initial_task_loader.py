"""Replay the stock initial-task loop with scoped aliases for its stack copies."""

import ctypes
import struct

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_LR, UC_ARM_REG_R5, UC_ARM_REG_SP, UC_CPU_ARM_926


from health_lifecycle import map_partition
from initial_task_activation import check_activation
from fan_reload import check_fan_reload, check_path_registration
from fan_worker_creation import check_fan_creation, check_platform_region
from fan_sleep import check_fan_sleep, check_scan_receive
from initial_task_services import check_frame_admission, check_startup_services
from dispatched_startup import check_dispatched_startup
from xeplat_receive import HealthStartupBoundary


def check_task_entry(image: bytes, partition: int, partitions: int, pc: int, sp: int,
                     local_pages: dict[int, int], buffer_pages: dict[int, int], dram: ctypes.Array[ctypes.c_char],
                     dram_base: int) -> tuple[Uc, dict[str, int | str]]:
    """Enter the saved PC/SP in a separate application machine backed by the constructed stack."""
    guest = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    guest.ctl_set_cpu_model(UC_CPU_ARM_926)
    map_partition(guest, image, 0x16596fc - 0x3d85000, partitions, partition)
    lower = min(local_pages)
    guest.mem_unmap(lower, sp - lower)
    for local, physical in local_pages.items():
        guest.mem_map_ptr(local, 4096, 3, ctypes.addressof(dram) + physical - dram_base)
    for local, physical in buffer_pages.items():
        backing = ctypes.addressof(dram) + physical - dram_base
        assert bytes(guest.mem_read(local, 4096)) == ctypes.string_at(backing, 4096)
        guest.mem_unmap(local, 4096)
        guest.mem_map_ptr(local, 4096, 3, backing)
    before = bytes(guest.mem_read(lower, sp - lower))
    guest.reg_write(UC_ARM_REG_SP, sp)
    requests: list[tuple[int, int]] = []

    def first_request(machine: Uc, number: int, data: object) -> None:
        """Capture the first native supervisor request without supplying a return."""
        assert number == 2
        requests.append((machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)))
        machine.emu_stop()

    guest.hook_add(UC_HOOK_INTR, first_request)
    guest.emu_start(pc, 0, count=200000)
    assert requests == [(4, 30)]
    after = bytes(guest.mem_read(lower, sp - lower))
    changed = sum(a != b for a, b in zip(before, after, strict=True))
    assert changed > 0
    for local, physical in local_pages.items():
        offset = local - lower
        assert after[offset:offset + 4096] == ctypes.string_at(ctypes.addressof(dram) + physical - dram_base, 4096)
    return guest, dict(event="initial application request", partition=partition, entry=pc, initial_sp=sp,
                pc=guest.reg_read(UC_ARM_REG_PC), sp=guest.reg_read(UC_ARM_REG_SP),
                object=requests[0][0], operation=requests[0][1], changed_stack_bytes=changed)


def construct_initial_tasks(cpu: Uc, image: bytes, metadata: int, partitions: int, dram_base: int,
                            dram: ctypes.Array[ctypes.c_char], publish_request: bool = False,
                            startup_stage: str | None = None, hold_retry_clock: bool = False, sram_fill: int | None = None,
                            i2c_inputs: tuple[int, int] | None = None, dhcp_counter: int | None = None,
                            xeplat_selector: int | None = None, inet_server: int = 0,
                            explore_health_to: HealthStartupBoundary | None = None) -> list[dict[str, int | str]]:
    """Verify native stack initialization and the saved frames in their owning spaces."""
    bind_companions = startup_stage is not None
    activate_initial = startup_stage in ("activate-initial", "schedule-root", "fan-sleep", "scan-endpoint", "scan-receive", "fan-epoch", "fan-create", "fan-region-child", "fan-platform", "fan-reload", "fan-path", "fan-broker")
    schedule_root = startup_stage == "schedule-root"
    events: list[dict[str, int | str]] = []
    task_count, tasks = struct.unpack("<II", cpu.mem_read(metadata + 8, 8))
    active = -1
    pending: tuple[int, int, int, int, bytes] | None = None
    copied = [0] * task_count
    pages: dict[tuple[int, int], int] = {}
    calls = 0
    health_buffer: set[int] = set()
    child_stack_pages: dict[int, int] = {}

    def word(address: int) -> int:
        """Read a little-endian guest word."""
        return int.from_bytes(cpu.mem_read(address, 4), "little")

    def select_task(machine: Uc, pc: int, size: int, data: object) -> None:
        """Track the actual iteration index before the constructor consumes its record."""
        nonlocal active
        index = machine.reg_read(UC_ARM_REG_R0)
        assert pending is None and index == active + 1
        active = index

    def begin_copy(machine: Uc, pc: int, size: int, data: object) -> None:
        """Rewalk both guest descriptors for this invocation of the native copy."""
        nonlocal pending
        destination = machine.reg_read(UC_ARM_REG_R0)
        source = machine.reg_read(UC_ARM_REG_R1)
        length = machine.reg_read(UC_ARM_REG_R2)
        page = destination & ~4095
        offset = destination - page
        assert pending is None and active >= 0 and length == 128 and offset + length <= 4096
        first = word(0xa0004000 + (page >> 20) * 4)
        assert first & 3 == 1
        second = word((first & ~1023) + ((page >> 12) & 255) * 4)
        assert second & 0xfff == 0xffe
        physical = second & ~4095
        assert dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
        assert pages.setdefault((active, page), physical) == physical
        expected = bytearray(machine.mem_read(physical, 4096))
        expected[offset:offset + length] = machine.mem_read(source, length)
        machine.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + physical - dram_base)
        pending = (page, physical, first, second, bytes(expected))

    def end_copy(machine: Uc, pc: int, size: int, data: object) -> None:
        """Check the copy and neighboring bytes through both views and retire the alias."""
        nonlocal pending, calls
        assert pending is not None
        page, physical, first, second, expected = pending
        assert word(0xa0004000 + (page >> 20) * 4) == first
        assert word((first & ~1023) + ((page >> 12) & 255) * 4) == second
        assert machine.mem_read(physical, 4096) == machine.mem_read(page, 4096) == expected
        if active == 7 and page & 0x1ffffff == 0x156000:
            health_buffer.add(word((first & ~1023) + (((page >> 12) & 255) + 1) * 4))
            if startup_stage == "fan-region-child":
                for delta in (2, 3):
                    descriptor = word((first & ~1023) + (((page >> 12) & 255) + delta) * 4)
                    assert descriptor & 4095 == 0xffe
                    backing = descriptor & ~4095
                    assert dram_base <= backing <= dram_base + ctypes.sizeof(dram) - 4096
                    assert child_stack_pages.setdefault(0x156000 + 4096 * delta, backing) == backing
        machine.mem_unmap(page, 4096)
        copied[active] += 128
        pending = None
        calls += 1

    hooks = [cpu.hook_add(UC_HOOK_CODE, callback, begin=pc, end=pc) for pc, callback in
             ((0x2008aae0, select_task), (0x200a7554, begin_copy), (0x200a7558, end_copy))]
    if startup_stage == "manager-load":
        idle = word(0x203b5b4c)
        peer = word(0x203b33a0)
        receiver = word(peer + 12)
        assert word(idle + 28) == 0x200b72fc and receiver and word(receiver + 60) & ~63 == peer
        events.append(dict(event="loader selected at Idle with receive pending", idle=idle, peer=peer,
                           receiver=receiver))

        def observe_rejection(machine: Uc, pc: int, size: int, data: object) -> None:
            """Check the caller timing words rejected while constructing the nineteenth record."""
            assert active == 18 and word(0x203b5b4c) == idle
            assert machine.reg_read(UC_ARM_REG_R0) == idle + 0xdc
            assert struct.unpack("<II", machine.mem_read(idle + 0xdc, 8)) == (0, 1)
            assert machine.mem_read(machine.reg_read(UC_ARM_REG_SP), 8) == bytes(8)
            events.append(dict(event="task timing rejected", task_index=active, partition=word(tasks + 64 * active),
                               caller=idle, caller_high=0, caller_low=1, requested_high=0, requested_low=0))

        hooks.append(cpu.hook_add(UC_HOOK_CODE, observe_rejection, begin=0x200abba4, end=0x200abba4))
    native_caller = startup_stage == "image-buffer"
    entry, stop = (0x2000d2cc, 0x2000d2d0) if native_caller else (0x2008aaa4, 0x11000)
    if native_caller:
        assert cpu.reg_read(UC_ARM_REG_PC) == entry
    try:
        cpu.emu_start(entry, stop, count=60000000)
    finally:
        for hook in hooks:
            cpu.hook_del(hook)
    if startup_stage == "manager-load":
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 28
        assert len(events) == 2 and pending is None and word(peer + 12) == receiver
        events.append(dict(event="initial task construction returned", status=28, stack_copies=calls))
        return events
    assert cpu.reg_read(UC_ARM_REG_PC) == stop and cpu.reg_read(UC_ARM_REG_R0) == 0
    assert active + 1 == task_count == 49 and pending is None
    assert calls == 3328 and len(pages) == len(set(pages.values())) == 104
    launches: list[tuple[int, int, int, dict[int, int]]] = []
    for index in range(task_count):
        record = tasks + 64 * index
        partition, entry, stack_index, priority = struct.unpack("<4I", cpu.mem_read(record, 16))
        descriptor = partitions + 64 * partition
        stack = word(descriptor + 8) + 32 * stack_index
        lower, length = struct.unpack("<II", cpu.mem_read(stack + 8, 8))
        owner = word(descriptor + 24)
        namespace = word(owner + 16)
        obj = word(record + 40)
        task = word(obj + 16)
        assert word(obj) & 63 == 6 and word(task + 0x88) == obj and word(task + 0x78) == namespace
        sp, pc = struct.unpack("<II", cpu.mem_read(task + 24, 8))
        assert (sp, pc) == (lower + length, entry) and word(task + 0x90) == priority
        assert cpu.mem_read(task + 0x1ec, 8) == struct.pack("<II", lower, sp)
        local_pages = {page & 0x1ffffff: physical for (i, page), physical in pages.items() if i == index}
        assert set(local_pages) == set(range(lower, sp, 4096)) and copied[index] == length
        events.append(dict(event="initial task frame", index=index, partition=partition, task=task,
                           object=obj, namespace=namespace, pc=pc, sp=sp, lower=lower, priority=priority,
                           copied=copied[index]))
        if partition in (8, 12):
            launches.append((partition, pc, sp, local_pages))
    events.append(dict(event="task loader return", status=0, copies=calls, physical_pages=len(pages)))
    if native_caller:
        loader = word(0x203b5b4c)
        cpu.emu_start(stop, 0x2000d308, count=80000000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2000d308 and word(0x203b5b4c) == loader
        assert cpu.reg_read(UC_ARM_REG_R0) == 0
        events.append(dict(event="native object-binding return", task=loader, status=0))
        cpu.emu_start(0x2000d308, 0x2000d434, count=80000000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2000d434 and word(0x203b5b4c) == loader
        assert cpu.reg_read(UC_ARM_REG_R0) == 0
        assert all(word(tasks + index * 64 + 44) == 2 for index in range(task_count))
        events.append(dict(event="native companion-binding return", task=loader, status=0))
        cpu.emu_start(0x2000d434, 0x2000d9a4, count=5000000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2000d9a4 and word(0x203b5b4c) == loader
        assert cpu.reg_read(UC_ARM_REG_R0) == metadata and cpu.reg_read(UC_ARM_REG_R1) == 0xffffffff
        entry = word(tasks + 4)

        def stop_before_application(machine: Uc, pc: int, size: int, data: object) -> None:
            """Stop before fetching application instructions from the kernel scratch mapping."""
            machine.emu_stop()

        hook = cpu.hook_add(UC_HOOK_CODE, stop_before_application, begin=entry, end=entry)
        try:
            cpu.emu_start(0x2000d9a4, entry, count=5000000)
        finally:
            cpu.hook_del(hook)
        selected = word(0x203b5b4c)
        assert selected == word(word(tasks + 40) + 16) and word(tasks) == 1
        sp = cpu.reg_read(UC_ARM_REG_SP)
        assert cpu.reg_read(UC_ARM_REG_PC) == entry and sp == word(selected + 0x1f0)
        events.append(dict(event="first partition dispatch", partition=1, task=selected, pc=entry, sp=sp))
        events.extend(check_dispatched_startup(cpu, image, partitions, tasks, dram_base, dram, hold_retry_clock,
                                              sram_fill, i2c_inputs, dhcp_counter, xeplat_selector, inet_server,
                                              explore_health_to=explore_health_to))
        return events
    guests: dict[int, Uc] = {}
    assert len(health_buffer) == 1
    descriptor = health_buffer.pop()
    physical = descriptor & ~4095
    assert descriptor & 4095 == 0xffe and dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
    def enter_applications() -> None:
        """Enter HEALTH and PJFS with the saved launch frames and coherent stack backing."""
        for partition, pc, sp, local_pages in launches:
            buffer_pages = {sp: physical, **child_stack_pages} if partition == 8 else {}
            guests[partition], event = check_task_entry(image, partition, partitions, pc, sp, local_pages,
                                                        buffer_pages, dram, dram_base)
            events.append(event)

    if not bind_companions:
        enter_applications()
    # On the kernel machine, continue at the caller's next object-binding pass.
    names: list[bytes] = []

    def failed_name(machine: Uc, pc: int, size: int, data: object) -> None:
        """Read the name from the register retained across the failed registry lookup."""
        pointer = machine.reg_read(UC_ARM_REG_R5)
        names.append(bytes(machine.mem_read(pointer, 32)).split(b"\0", 1)[0])

    clocks = word(0x203b5b14)
    assert clocks in (0, 2)
    hook = cpu.hook_add(UC_HOOK_CODE, failed_name, begin=0x200b7254, end=0x200b7254)
    cpu.reg_write(UC_ARM_REG_R0, metadata)
    cpu.reg_write(UC_ARM_REG_R1, partitions)
    cpu.reg_write(UC_ARM_REG_R2, tasks)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    try:
        cpu.emu_start(0x2008c5cc, 0x11000, count=80000000)
    finally:
        cpu.hook_del(hook)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
    if clocks:
        assert cpu.reg_read(UC_ARM_REG_R0) == 0 and names == []
        events.append(dict(event="object binding return", status=0, clock_count=clocks))
        has_broker = startup_stage == "fan-broker"
        if has_broker:
            peer, endpoint = struct.unpack("<II", cpu.mem_read(0x203b33a0, 8))
            assert peer != endpoint and word(peer) & 63 == word(endpoint) & 63 == 2
            for partition in (8, 12):
                namespace = word(word(partitions + 64 * partition + 24) + 16)
                slot = word(namespace + 0x3c) + 4 * 64
                assert word(slot) == (5 << 6) | 1 and word(slot + 32) == endpoint
                events.append(dict(event="loader bound root endpoint", partition=partition, handle=5,
                                   target=endpoint, peer=peer))
        if bind_companions:
            original_companions: list[int] = []
            for index in range(task_count):
                record = tasks + 64 * index
                task = word(word(record + 40) + 16)
                request = word(record + 44)
                assert request == word(task + 0x118) == word(task + 0x124)
                assert word(request) & 63 == 5
                original_companions.append(request)
            cpu.reg_write(UC_ARM_REG_R0, metadata)
            cpu.reg_write(UC_ARM_REG_R1, 0xffffffff)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(0x2008c720, 0x11000, count=8000000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
            for index, original in enumerate(original_companions):
                record = tasks + 64 * index
                task = word(word(record + 40) + 16)
                namespace = word(task + 0x78)
                handle = word(record + 44)
                companion = word(task + 0x118)
                assert handle == 2 and companion != original and companion == word(task + 0x124)
                assert companion == word(namespace + 0x3c) + 64 and word(companion) == handle << 6 | 5
                events.append(dict(event="bound initial companion", partition=word(record), handle=handle,
                                   original=original, companion=companion))
            if activate_initial:
                task_records = [word(word(tasks + index * 64 + 40) + 16) for index in range(task_count)]
                assert all(word(task + 0x158) == 4 for task in task_records)
                cpu.reg_write(UC_ARM_REG_R0, metadata)
                cpu.reg_write(UC_ARM_REG_R1, 0xffffffff)
                cpu.reg_write(UC_ARM_REG_LR, 0x11000)
                cpu.emu_start(0x2008a8cc, 0x11000, count=8000000)
                assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
                assert all(word(task + 0x158) == 0 for task in task_records)
                queue = word(0x203b5b48)
                head = word(queue)
                member = head
                ordered: list[int] = []
                while member:
                    assert member not in ordered and len(ordered) <= task_count
                    assert word(member + 0xa8) == (ordered[-1] if ordered else 0)
                    ordered.append(member)
                    member = word(member + 0xa4)
                assert word(queue + 4) == ordered[-1]
                assert ordered == [head, *task_records] and head not in task_records
                events.append(dict(event="initial task activation pass", activated=len(task_records), priority_255_members=len(ordered),
                                   selected_task=word(word(0x203b5b48)), reschedule=word(0x203b5b34)))
            enter_applications()
        cpu.mem_map(0xa0003000, 4096, 3)
        health_buffers = {}
        for partition, _, sp, local_pages in launches:
            namespace = word(word(partitions + 64 * partition + 24) + 16)
            inline = word(namespace + 0x3c)
            slots = word(namespace + 0x38)
            assert slots == {8: 291, 12: 288}[partition]
            assert word(inline + 64) & 63 == (5 if bind_companions else 0)
            assert word(inline + 4 * 64) & 63 == int(has_broker)
            assert word(inline + 3 * 64) == 4 << 6 | 1
            target = word(inline + 3 * 64 + 32)
            assert word(target) & 63 == 6 and word(word(target + 16) + 0x78) == namespace
            assert word(tasks + (partition - 1) * 64 + 40) == target
            tick, high_res = (word(inline + (slot - 1) * 64 + 0x30) for slot in (3, 6))
            assert (tick, high_res) == (0x203b65b4, 0x200ef33c)
            events.append(dict(event="bound task namespace", partition=partition, slots=slots,
                               task_reference=target, standard_tick=tick, high_res_timer=high_res))
            shared = dict(local_pages)
            if partition == 8:
                shared[sp] = physical
                shared.update(child_stack_pages)
            buffers = {local: (page, ctypes.addressof(dram) + page - dram_base) for local, page in shared.items()}
            if partition == 8:
                health_buffers = buffers
            events.extend(check_startup_services(cpu, guests[partition], partition, word(target + 16),
                                                 namespace, buffers, bind_companions, schedule_root, has_broker))
            if partition == 8 and startup_stage in ("fan-path", "fan-broker"):
                events.extend(check_path_registration(cpu, guests[partition], buffers, has_broker))
                return events
            if partition == 8 and startup_stage == "fan-reload":
                events.extend(check_fan_reload(cpu, guests[partition], buffers))
                return events
            if partition == 8 and startup_stage == "fan-platform":
                events.extend(check_platform_region(cpu, guests[partition], buffers))
                return events
            if partition == 8 and startup_stage in ("fan-create", "fan-region-child"):
                events.extend(check_fan_creation(cpu, guests[partition], buffers, startup_stage == "fan-region-child"))
                return events
            if partition == 8 and startup_stage in ("scan-endpoint", "scan-receive"):
                events.extend(check_scan_receive(cpu, guests[partition], buffers, startup_stage == "scan-endpoint"))
                return events
            if partition == 8 and startup_stage in ("fan-sleep", "fan-epoch"):
                events.extend(check_fan_sleep(cpu, guests[partition], buffers, startup_stage == "fan-epoch"))
                return events
        health_object = word(tasks + 7 * 64 + 40)
        health_task = word(health_object + 16)
        pjfs_task = word(word(tasks + 11 * 64 + 40) + 16)
        previous_request = word(pjfs_task + 0x118) if schedule_root else 0
        events.extend(check_frame_admission(cpu, guests[8], health_task, word(health_task + 0x78), health_buffers, publish_request, previous_request))
        if publish_request:
            events.extend(check_activation(cpu, guests[8], word(health_task + 0x78), startup_stage))
        return events
    assert cpu.reg_read(UC_ARM_REG_R0) == 182
    assert names == [b"StandardTick"]
    for partition, _, _, _ in launches:
        owner = word(partitions + 64 * partition + 24)
        assert word(word(owner + 16) + 0x38) == 0
    events.append(dict(event="object binding return", status=182, missing=names[0].decode(),
                       clock_count=word(0x203b5b14)))
    return events
