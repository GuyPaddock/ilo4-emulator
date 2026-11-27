"""Join two HEALTH synchronization calls to its fan constructor on one native namespace."""

import struct

from unicorn import Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R11,
                               UC_ARM_REG_SP)

from fan_sleep import return_task_service, word
from initial_task_services import publish_current_request


def check_fan_creation(cpu: Uc, guest: Uc, buffers: dict[int, tuple[int, int]]) -> list[dict[str, int | str]]:
    """Select native initializer slices and verify the activated child's first fan wait."""
    events: list[dict[str, int | str]] = []
    bias = 0xe150d0 - 0x390d0
    parent = word(cpu, 0x203b5b4c)
    parent_frame = guest.context_save()
    for site, slot in ((0xe40440, 0xc2e94), (0xe40460, 0xc8a6c)):
        guest.emu_start(site - bias, 0, count=10000)
        assert guest.reg_read(UC_ARM_REG_R1) == 93
        status, handle = return_task_service(cpu, guest, buffers, 93, site + 8 - bias)
        assert status == 0 and word(guest, slot) == handle
        events.append(dict(event="native semaphore publication", site=site - bias, slot=slot, handle=handle))
    guest.context_restore(parent_frame)
    fan_sem = word(guest, 0xc8a6c)
    assert fan_sem != word(guest, 0xc2e94)
    guest.emu_start(0xe1afac - bias, 0xe1afc4 - bias, count=16)
    assert guest.reg_read(UC_ARM_REG_PC) == 0xe1afc4 - bias and word(guest, 0x17d81dc) == 0
    guest.emu_start(0xe1afe4 - bias, 0, count=100000)
    publish_current_request(cpu, parent)
    task_handle = 0
    for op in (94, 94, 45, 34, 24, 35, 95, 92, 33, 46, 105, 179, 179, 52, 116, 57, 133, 141, 137, 54):
        target = guest.reg_read(UC_ARM_REG_R0)
        assert guest.reg_read(UC_ARM_REG_R1) == op
        if op == 92:
            assert bytes(guest.mem_read(guest.reg_read(UC_ARM_REG_R3), 4)) == b"fan\0"
        status, value = return_task_service(cpu, guest, buffers, op)
        assert status == 0
        events.append(dict(event="fan constructor service", operation=op, target=target, status=status, result=value))
        if op == 24:
            task_handle = value
        if op == 54:
            assert target == task_handle
    table = word(cpu, word(cpu, parent + 0x78) + 0x3c)
    child = word(cpu, table + (task_handle - 1) * 64 + 16)
    entry, sp, lr = (word(cpu, child + offset) for offset in (0x1c, 0x18, 0x14))
    lower, upper = struct.unpack("<II", cpu.mem_read(child + 0x1ec, 8))
    assert entry == 0x390d0 and upper - lower == 8192 and sp == upper - 4
    assert word(cpu, child + 0xac) == 127 and word(cpu, child + 0x158) == 0
    events.append(dict(event="activated fan task", owner=parent, task=child, handle=task_handle, priority=127,
                       entry=entry, sp=sp, stack_lower=lower, stack_upper=upper))
    # Model selection on the same address space. Use saved callee registers and clear scratch registers.
    cpu.mem_write(0x203b5b4c, struct.pack("<I", child))
    publish_current_request(cpu, child)
    for register in range(UC_ARM_REG_R0, UC_ARM_REG_R3 + 1):
        guest.reg_write(register, 0)
    for register in range(UC_ARM_REG_R4, UC_ARM_REG_R11 + 1):
        guest.reg_write(register, word(cpu, child + 0x38 + 4 * (register - UC_ARM_REG_R4)))
    guest.reg_write(UC_ARM_REG_SP, sp)
    guest.reg_write(UC_ARM_REG_LR, lr)
    guest.emu_start(entry, 0, count=100000)
    assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (5, 152)
    status, _ = return_task_service(cpu, guest, buffers, 152)
    assert status == 12
    events.append(dict(event="child startup service", target=5, operation=152, status=status))
    assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (fan_sem, 153)
    assert guest.reg_read(UC_ARM_REG_R2) == 0x39118
    events.append(dict(event="child fan wait requested", owner=child, target=fan_sem, operation=153, caller=0x39118))
    semaphore_record = table + (fan_sem - 1) * 64
    other_record = table + (word(guest, 0xc2e94) - 1) * 64
    before = struct.unpack("<16I", cpu.mem_read(semaphore_record, 64))
    service_before = bytes(cpu.mem_read(other_record, 64))
    status, _ = return_task_service(cpu, guest, buffers, 153, 0x39118)
    after = struct.unpack("<16I", cpu.mem_read(semaphore_record, 64))
    assert before[7:9] == (0, 0) and after[7:9] == (1, child)
    assert bytes(cpu.mem_read(other_record, 64)) == service_before
    for index, (old, new) in enumerate(zip(before, after, strict=True)):
        if old != new:
            events.append(dict(event="fan semaphore word changed", offset=index * 4, old=old, new=new))
    assert status == 0 and guest.reg_read(UC_ARM_REG_PC) == 0x39118
    events.append(dict(event="child fan wait returned", owner=child, target=fan_sem, status=status))
    return events
