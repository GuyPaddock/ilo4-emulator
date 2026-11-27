"""Follow synchronous libc startup requests on a loader-constructed kernel namespace."""

import struct

from unicorn import Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R12, UC_ARM_REG_SP)

from child_association import enter_task_supervisor


def check_startup_services(cpu: Uc, guest: Uc, partition: int, task: int,
                           namespace: int) -> list[dict[str, int | str]]:
    """Select one initial task and execute stock supervisor entry through each user return."""
    cpu.mem_write(0x203b5b4c, struct.pack("<I", task))
    cpu.mem_write(0x203b5b50, struct.pack("<I", namespace))
    events: list[dict[str, int | str]] = []
    table = int.from_bytes(cpu.mem_read(namespace + 0x3c, 4), "little")
    allocations = (2, 5, 7, 8) if partition == 8 else (2, 5, 7, 8, 9)
    expected = [(4, 30), (2, 7), (3, 72), (6, 72)] + [(1, 93)] * len(allocations)
    expected.append((4, 94 if partition == 8 else 116))
    pc_page = guest.reg_read(UC_ARM_REG_PC) & ~4095
    cpu.mem_map(pc_page, 4096, 5)
    cpu.mem_write(pc_page, bytes(guest.mem_read(pc_page, 4096)))
    try:
        for index, (obj, op) in enumerate(expected):
            actual = guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)
            assert actual == (obj, op), (partition, index, actual, (obj, op), hex(guest.reg_read(UC_ARM_REG_PC)))
            saved = cpu.context_save()
            selected, pc, sp, lr, status = enter_task_supervisor(cpu, guest)
            assert selected == task and pc_page <= pc < pc_page + 4096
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
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (4, 94 if partition == 8 else 162)
        events.append(dict(event="pending supervisor request", partition=partition, operation=guest.reg_read(UC_ARM_REG_R1),
                           pc=guest.reg_read(UC_ARM_REG_PC), argument=guest.reg_read(UC_ARM_REG_R3)))
    finally:
        cpu.mem_unmap(pc_page, 4096)
    return events
