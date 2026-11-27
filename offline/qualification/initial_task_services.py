"""Follow synchronous libc startup requests on a loader-constructed kernel namespace."""

import struct

from unicorn import UC_HOOK_MEM_UNMAPPED, UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R12, UC_ARM_REG_SP)

from child_association import enter_task_supervisor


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
        assert not aliases and address & 0x1ffffff == destination
        first = int.from_bytes(machine.mem_read(0xa0004000 + (alias >> 20) * 4, 4), "little")
        assert first & 3 == 1
        slot = (first & ~1023) + ((alias >> 12) & 255) * 4
        assert int.from_bytes(machine.mem_read(slot, 4), "little") == physical | 0xffe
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
    payload = struct.pack("<II", 0, 1) if operation == 45 else path
    if operation == 95:
        assert after == original
    expected = bytearray(original)
    expected[offset:offset + len(payload)] = payload
    assert after == expected
    return dict(event="native buffer transfer", destination=destination, alias=aliases[0],
                physical=physical, operation=operation, payload=payload.hex())


def check_startup_services(cpu: Uc, guest: Uc, partition: int, task: int,
                           namespace: int, buffer_pages: dict[int, tuple[int, int]]) -> list[dict[str, int | str]]:
    """Select one initial task and execute stock supervisor entry through each user return."""
    cpu.mem_write(0x203b5b4c, struct.pack("<I", task))
    cpu.mem_write(0x203b5b50, struct.pack("<I", namespace))
    events: list[dict[str, int | str]] = []
    table = int.from_bytes(cpu.mem_read(namespace + 0x3c, 4), "little")
    allocations = (2, 5, 7, 8) if partition == 8 else (2, 5, 7, 8, 9)
    expected = [(4, 30), (2, 7), (3, 72), (6, 72)] + [(1, 93)] * len(allocations)
    expected.append((4, 94 if partition == 8 else 116))
    if partition == 8:
        expected.extend([(4, 94), (4, 45), (4, 104), (4, 34), (1, 24), (9, 35), (9, 95)])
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
            if (op == 94 and guest.reg_read(UC_ARM_REG_R3) != 0) or op in (45, 95):
                physical, backing = buffer_pages[guest.reg_read(UC_ARM_REG_R3) & ~4095]
                events.append(check_buffer_transfer(cpu, guest, pc, physical, backing, op))
            else:
                cpu.emu_start(0x20001008, pc, count=4096)
            assert cpu.reg_read(UC_ARM_REG_PC) == pc and cpu.reg_read(UC_ARM_REG_CPSR) == status
            assert cpu.reg_read(UC_ARM_REG_SP) == sp and cpu.reg_read(UC_ARM_REG_LR) == lr
            result = cpu.reg_read(UC_ARM_REG_R0)
            assert result == {7: 5, 116: 2}.get(op, 0)
            row = dict(event="native supervisor return", partition=partition, object=obj, operation=op, status=result)
            value = cpu.reg_read(UC_ARM_REG_R3)
            if op in (30, 72):
                assert value == (0x180f if op == 30 else 5)
                row.update(value=value)
            if op in (104, 34):
                second = cpu.reg_read(UC_ARM_REG_R5)
                assert (value, second) == ((0x152000, 0x157000) if op == 104 else (255, 255))
                row.update(r3=value, r5=second)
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
                assert (value, companion) == (9, 43)
                assert cpu.mem_read(obj_addr, 4) == struct.pack("<I", value << 6 | 6)
                assert cpu.mem_read(companion_addr, 4) == struct.pack("<I", companion << 6 | 5)
                assert cpu.mem_read(child + 0x88, 4) == struct.pack("<I", obj_addr)
                assert cpu.mem_read(child + 0x78, 4) == struct.pack("<I", namespace)
                assert cpu.mem_read(child + 0x124, 4) == struct.pack("<I", companion_addr)
                row.update(child=value, companion=companion)
            if op == 93:
                assert value == allocations[index - 4]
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
        assert (obj, op) == ((9, 92) if partition == 8 else (4, 162))
        if partition == 8:
            name = b"AspaceErrorHandler"
            assert guest.mem_read(guest.reg_read(UC_ARM_REG_R3), len(name) + 1) == name + bytes(1)
        events.append(dict(event="pending supervisor request", partition=partition, operation=guest.reg_read(UC_ARM_REG_R1),
                           object=guest.reg_read(UC_ARM_REG_R0), pc=guest.reg_read(UC_ARM_REG_PC), argument=guest.reg_read(UC_ARM_REG_R3)))
    finally:
        cpu.mem_unmap(pc_page, 4096)
    return events
