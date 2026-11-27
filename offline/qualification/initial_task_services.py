"""Follow synchronous libc startup requests on a loader-constructed kernel namespace."""

import struct

from unicorn import UC_HOOK_MEM_UNMAPPED, UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R12, UC_ARM_REG_SP)

from child_association import enter_task_supervisor


def page_descriptor(cpu: Uc, page: int) -> int:
    """Read the active coarse-table descriptor for a kernel-side user buffer."""
    first = int.from_bytes(cpu.mem_read(0xa0004000 + (page >> 20) * 4, 4), "little")
    assert first & 3 == 1
    slot = (first & ~1023) + ((page >> 12) & 255) * 4
    return int.from_bytes(cpu.mem_read(slot, 4), "little")


def check_buffer_transfer(cpu: Uc, guest: Uc, return_pc: int, physical: int,
                          backing: int, operation: int) -> dict[str, int | str]:
    """Run one native transfer and verify that both views agree across the entire page."""
    destination = guest.reg_read(UC_ARM_REG_R3)
    local = destination & ~4095
    original = bytes(guest.mem_read(local, 4096))
    assert original == cpu.mem_read(physical, 4096)
    aliases: list[int] = []

    def bind_buffer(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> bool:
        """Expose the page after checking the active native translation on first access."""
        alias = address & ~4095
        assert access == (UC_MEM_WRITE_UNMAPPED if operation == 94 else UC_MEM_READ_UNMAPPED)
        assert not aliases and (address & 0x1ffffff) == destination + (12 if operation == 46 else 0)
        assert page_descriptor(machine, alias) == physical | 0xffe
        machine.mem_map_ptr(alias, 4096, 3, backing)
        aliases.append(alias)
        return True

    hook = cpu.hook_add(UC_HOOK_MEM_UNMAPPED, bind_buffer)
    try:
        cpu.emu_start(0x20001008, return_pc, count=4096)
    finally:
        cpu.hook_del(hook)
        for alias in aliases:
            cpu.mem_unmap(alias, 4096)
    assert len(aliases) == 1
    path = rb"C:\ilo4\r277\health\bin\health.elf"
    offset = destination - local
    after = bytes(guest.mem_read(local, 4096))
    assert after == cpu.mem_read(physical, 4096)
    payload = struct.pack("<II", 0, 1) if operation in (45, 46) else path
    if operation in (46, 95):
        assert after == original
    expected = bytearray(original)
    expected[offset:offset + len(payload)] = payload
    assert after == expected
    return dict(event="native buffer transfer", destination=destination, alias=aliases[0],
                physical=physical, operation=operation, payload=payload.hex())


def check_child_name(cpu: Uc, guest: Uc, return_pc: int, child: int) -> dict[str, int | str]:
    """Allow the kernel to read the ELF name page and verify its child-owned copy."""
    source = guest.reg_read(UC_ARM_REG_R3)
    local = source & ~4095
    text = bytes(guest.mem_read(local, 4096))
    name = b"AspaceErrorHandler"
    assert guest.mem_read(source, len(name) + 1) == name + bytes(1)
    # The read-only copy remains valid only during this synchronous supervisor call.
    mappings: dict[int, int] = {}

    def map_source(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> bool:
        """Check both views of the selected read-only page before exposing it."""
        assert not mappings and access == UC_MEM_READ_UNMAPPED and address & 0x1ffffff == source
        page = address & ~4095
        descriptor = page_descriptor(machine, page)
        physical = descriptor & ~4095
        assert descriptor & 4095 == 0xaae and machine.mem_read(physical, 4096) == text
        machine.mem_map(page, 4096, 1)
        machine.mem_write(page, text)
        mappings[page] = physical
        return True

    hook = cpu.hook_add(UC_HOOK_MEM_UNMAPPED, map_source)
    try:
        cpu.emu_start(0x20001008, return_pc, count=4096)
    finally:
        cpu.hook_del(hook)
        for page in mappings:
            cpu.mem_unmap(page, 4096)
    assert len(mappings) == 1
    physical = next(iter(mappings.values()))
    assert cpu.mem_read(physical, 4096) == guest.mem_read(local, 4096) == text
    address, capacity, size = struct.unpack("<III", cpu.mem_read(child + 0xc4, 12))
    assert capacity == size == len(name) and cpu.mem_read(address, size + 1) == name + bytes(1)
    return dict(event="native child name copy", source=source, physical=physical, name=name.decode())


def publish_current_request(cpu: Uc, task: int) -> int:
    """Execute the dispatcher's request publication for the selected task."""
    saved = cpu.context_save()
    try:
        cpu.reg_write(UC_ARM_REG_R6, 0x203b5b30)
        cpu.reg_write(UC_ARM_REG_R7, task)
        cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
        cpu.emu_start(0x2009f05c, 0x2009f070, count=5)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009f070, (hex(cpu.reg_read(UC_ARM_REG_PC)), hex(cpu.reg_read(UC_ARM_REG_CPSR)), hex(task))
        request = int.from_bytes(cpu.mem_read(task + 0x118, 4), "little") & ~63
        assert request and cpu.mem_read(0x203b5b40, 4) == struct.pack("<I", request)
        return request
    finally:
        cpu.context_restore(saved)


def check_startup_services(cpu: Uc, guest: Uc, partition: int, task: int,
                           namespace: int, buffer_pages: dict[int, tuple[int, int]], bound: bool = False,
                           schedule_root: bool = False, has_broker: bool = False) -> list[dict[str, int | str]]:
    """Select one initial task and execute stock supervisor entry through each user return."""
    cpu.mem_write(0x203b5b4c, struct.pack("<I", task))
    cpu.mem_write(0x203b5b50, struct.pack("<I", namespace))
    events: list[dict[str, int | str]] = []
    if schedule_root:
        previous = int.from_bytes(cpu.mem_read(0x203b5b40, 4), "little")
        selected_request = publish_current_request(cpu, task)
        assert selected_request != previous and previous != 0
        events.append(dict(event="explicit application selection", partition=partition, task=task,
                           previous_request=previous, selected_request=selected_request))
    table = int.from_bytes(cpu.mem_read(namespace + 0x3c, 4), "little")
    allocations = (2, 5, 7, 8) if partition == 8 else (2, 5, 7, 8, 9)
    if bound:
        allocations = (5, 7, 8, 9) if partition == 8 else (5, 7, 8, 9, 40)
    child_handle = 43 if bound else 9
    if has_broker:
        assert partition == 8 and bound
        allocations = (7, 8, 9, 43)
        child_handle = 44
    expected = [(4, 30), (2, 7), (3, 72), (6, 72)] + [(1, 93)] * len(allocations)
    expected.append((4, 94 if partition == 8 else 116))
    if partition == 8:
        expected.extend([(4, 94), (4, 45), (4, 104), (4, 34), (1, 24)])
        expected.extend((child_handle, op) for op in (35, 95, 92, 33, 46, 105))
    child = 0
    pc_page = guest.reg_read(UC_ARM_REG_PC) & ~4095
    cpu.mem_map(pc_page, 4096, 5)
    cpu.mem_write(pc_page, bytes(guest.mem_read(pc_page, 4096)))
    try:
        for index, (obj, op) in enumerate(expected):
            actual = guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)
            assert actual == (obj, op), (partition, index, actual, (obj, op), hex(guest.reg_read(UC_ARM_REG_PC)))
            if op == 35:
                assert cpu.mem_read(task + 0x9c, 4) == struct.pack("<I", 255)
                assert cpu.mem_read(child + 0x9c, 4) == bytes(4)
            saved = cpu.context_save()
            selected, pc, sp, lr, status = enter_task_supervisor(cpu, guest)
            assert selected == task and pc_page <= pc < pc_page + 4096
            if (op == 94 and guest.reg_read(UC_ARM_REG_R3) != 0) or op in (45, 46, 95):
                physical, backing = buffer_pages[guest.reg_read(UC_ARM_REG_R3) & ~4095]
                events.append(check_buffer_transfer(cpu, guest, pc, physical, backing, op))
            elif op == 92:
                events.append(check_child_name(cpu, guest, pc, child))
            else:
                cpu.emu_start(0x20001008, pc, count=4096)
            assert cpu.reg_read(UC_ARM_REG_PC) == pc and cpu.reg_read(UC_ARM_REG_CPSR) == status
            assert cpu.reg_read(UC_ARM_REG_SP) == sp and cpu.reg_read(UC_ARM_REG_LR) == lr
            result = cpu.reg_read(UC_ARM_REG_R0)
            assert result == {7: 12 if bound else 5, 116: 0 if bound else 2}.get(op, 0)
            row = dict(event="native supervisor return", partition=partition, object=obj, operation=op, status=result)
            value = cpu.reg_read(UC_ARM_REG_R3)
            if op == 116 and bound:
                assert value == 2
                row.update(companion=value)
            if op in (30, 72):
                assert value == (0x180f if op == 30 else 5)
                row.update(value=value)
            if op in (104, 34):
                second = cpu.reg_read(UC_ARM_REG_R5)
                assert (value, second) == ((0x152000, 0x157000) if op == 104 else (255, 255))
                row.update(r3=value, r5=second)
            if op == 33:
                assert cpu.mem_read(child + 0xac, 4) == struct.pack("<I", 190)
                row.update(priority=190)
            if op == 46:
                assert cpu.mem_read(child + 0xdc, 8) == struct.pack("<II", 0, 1)
            if op == 105:
                lower, upper = struct.unpack("<II", cpu.mem_read(child + 0x1ec, 8))
                assert (lower, upper) == (1405060, 1405572)
                row.update(lower=lower, upper=upper)
            if op == 95:
                address, length = struct.unpack("<II", cpu.mem_read(child + 0xd0, 8))
                source = guest.reg_read(UC_ARM_REG_R3)
                assert length == 34 and cpu.mem_read(address, length) == guest.mem_read(source, length)
                row.update(file_bytes=length, child_file=address)
            if op == 35:
                assert child
                parent_share = int.from_bytes(cpu.mem_read(task + 0x9c, 4), "little")
                child_share = int.from_bytes(cpu.mem_read(child + 0x9c, 4), "little")
                assert (parent_share, child_share) == (254, 1)
                row.update(parent_share=parent_share, child_share=child_share)
            if op == 24:
                companion = cpu.reg_read(UC_ARM_REG_R5)
                obj_addr = table + (value - 1) * 64
                companion_addr = table + (companion - 1) * 64
                child = int.from_bytes(cpu.mem_read(obj_addr + 16, 4), "little")
                assert (value, companion) == (child_handle, child_handle + 1 if bound else 43)
                assert cpu.mem_read(obj_addr, 4) == struct.pack("<I", value << 6 | 6)
                assert cpu.mem_read(companion_addr, 4) == struct.pack("<I", companion << 6 | 5)
                assert cpu.mem_read(child + 0x88, 4) == struct.pack("<I", obj_addr)
                assert cpu.mem_read(child + 0x78, 4) == struct.pack("<I", namespace)
                assert cpu.mem_read(child + 0x124, 4) == struct.pack("<I", companion_addr)
                row.update(child=value, companion=companion)
            if op == 93:
                assert value == allocations[index - 4], (partition, value, allocations)
                assert int.from_bytes(cpu.mem_read(table + (value - 1) * 64, 4), "little") == value << 6 | 9
                row.update(allocated=value)
            events.append(row)
            for register in range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1):
                guest.reg_write(register, cpu.reg_read(register))
            guest.reg_write(UC_ARM_REG_CPSR, status)
            guest.reg_write(UC_ARM_REG_SP, sp)
            guest.reg_write(UC_ARM_REG_LR, lr)
            cpu.context_restore(saved)
            guest.emu_start(pc, 0, count=20000)
        obj, op = guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)
        next_request = (child_handle, 179) if partition == 8 else (4, 57 if bound else 162)
        assert (obj, op) == next_request
        events.append(dict(event="pending supervisor request", partition=partition, operation=guest.reg_read(UC_ARM_REG_R1),
                           object=guest.reg_read(UC_ARM_REG_R0), pc=guest.reg_read(UC_ARM_REG_PC), argument=guest.reg_read(UC_ARM_REG_R3)))
    finally:
        cpu.mem_unmap(pc_page, 4096)
    return events


def check_frame_admission(cpu: Uc, guest: Uc, task: int, namespace: int,
                          buffers: dict[int, tuple[int, int]], publish: bool, previous_request: int = 0) -> list[dict[str, int | str]]:
    """Compare native context submission before and after the request publication slice."""
    cpu.mem_write(0x203b5b4c, struct.pack("<II", task, namespace))
    request = int.from_bytes(cpu.mem_read(task + 0x118, 4), "little")
    assert request and cpu.mem_read(task + 0x124, 4) == struct.pack("<I", request)
    assert cpu.mem_read(0x203b5b40, 4) == struct.pack("<I", previous_request)
    if publish:
        assert publish_current_request(cpu, task) == request
    events: list[dict[str, int | str]] = []
    for index in range(2):
        handle, operation = guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)
        packet = guest.reg_read(UC_ARM_REG_R3)
        assert handle in (9, 43) and operation == 179
        size = 16 if index == 0 else 128
        before = bytes(guest.mem_read(packet, size))
        assert struct.unpack_from("<4I", before) == ((384, 40, 0, 0) if index == 0 else (257, 40, 16, 0))
        local = packet & ~4095
        expected_page = bytearray(guest.mem_read(local, 4096))
        saved = cpu.context_save()
        _, pc, sp, lr, status = enter_task_supervisor(cpu, guest)
        stop = 0x200adf3c
        cpu.emu_start(0x20001008, stop, count=4096)
        assert cpu.reg_read(UC_ARM_REG_PC) == stop
        assert cpu.mem_read(stop, 4) == struct.pack("<I", 0xe5950028)
        record = cpu.reg_read(UC_ARM_REG_R5)
        slot = cpu.reg_read(UC_ARM_REG_R7) + 16
        assert slot == 0x203b5b40 and record == (request if publish else 0)
        events.append(dict(event="context submission request lookup", partition=8, child=handle,
                           packet=packet, kernel_pc=stop, task_request=request, current_request=record))
        if not publish:
            break
        page = pc & ~4095
        cpu.mem_map(page, 4096, 5)
        cpu.mem_write(page, bytes(guest.mem_read(page, 4096)))
        aliases: list[int] = []

        def map_packet(machine: Uc, access: int, address: int, width: int, value: int, data: object) -> bool:
            """Expose only stock translations that select a known shared application page."""
            alias = address & ~4095
            physical, backing = buffers[alias & 0x1ffffff]
            assert page_descriptor(machine, alias) == physical | 0xffe
            machine.mem_map_ptr(alias, 4096, 3, backing)
            aliases.append(alias)
            return True

        hook = cpu.hook_add(UC_HOOK_MEM_UNMAPPED, map_packet)
        try:
            cpu.emu_start(stop, pc, count=20000)
        finally:
            cpu.hook_del(hook)
            for alias in aliases:
                cpu.mem_unmap(alias, 4096)
            cpu.mem_unmap(page, 4096)
        after = bytes(guest.mem_read(packet, size))
        rows = list(struct.iter_unpack("<4I", before))
        replies = list(struct.iter_unpack("<4I", after))
        if index == 0:
            assert replies == [(384, 40, 16, 1)]
        else:
            assert [row[0] for row in rows] == [257] * 6 + [259, 391]
            assert all(row[3] == 0 for row in rows)
            expected = [(a, b, c, 1) for a, b, c, _ in rows]
            expected[6] = (259, rows[6][1] + 4, 0, 1)
            assert replies == expected
            table = int.from_bytes(cpu.mem_read(namespace + 0x3c, 4), "little")
            child = int.from_bytes(cpu.mem_read(table + (handle - 1) * 64 + 16, 4), "little")
            child_sp, entry = struct.unpack("<II", cpu.mem_read(child + 0x18, 8))
            assert (entry, child_sp) == (rows[1][2], rows[2][2]) == (0xb2ee4, 0x157280)
            events.append(dict(event="saved child context", child=handle, entry=entry, sp=child_sp))
        offset = packet - local
        expected_page[offset:offset + size] = after
        physical, _ = buffers[local]
        assert guest.mem_read(local, 4096) == cpu.mem_read(physical, 4096) == expected_page
        assert cpu.reg_read(UC_ARM_REG_PC) == pc and cpu.reg_read(UC_ARM_REG_CPSR) == status
        assert cpu.reg_read(UC_ARM_REG_SP) == sp and cpu.reg_read(UC_ARM_REG_LR) == lr
        assert cpu.reg_read(UC_ARM_REG_R0) == 0
        for register in range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1):
            guest.reg_write(register, cpu.reg_read(register))
        cpu.context_restore(saved)
        guest.emu_start(pc, 0, count=20000)
        events.append(dict(event="native descriptor return", packet=packet, size=size, contents=after.hex()))
    if publish:
        obj, op = guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)
        assert (obj, op) == (handle, 52)
        events.append(dict(event="next parent request", object=obj, operation=op, argument=guest.reg_read(UC_ARM_REG_R3)))
    return events
