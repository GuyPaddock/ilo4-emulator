"""Trace HEALTH child activation against the loader's existing kernel queues."""

import struct

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R12, UC_ARM_REG_SP)

from child_association import enter_task_supervisor


def check_activation(cpu: Uc, guest: Uc, namespace: int, startup_stage: str | None) -> list[dict[str, int | str]]:
    """Run the parent's synchronous calls up to IPC or the failed companion lookup."""
    def word(address: int) -> int:
        """Read a little-endian kernel word."""
        return int.from_bytes(cpu.mem_read(address, 4), "little")

    bound = startup_stage is not None
    activated = startup_stage in ("activate-initial", "schedule-root")
    schedule_root = startup_stage == "schedule-root"
    child_handle, companion = (43, 44) if bound else (9, 43)
    endpoint = companion + 1
    table = word(namespace + 0x3c)

    def slot(handle: int) -> int:
        """Locate one of the inline records used in this startup prefix."""
        assert 0 < handle <= 51
        return table + (handle - 1) * 64

    child = word(slot(child_handle) + 16)
    parent = word(0x203b5b4c)
    buckets = word(0x200c2e24)
    selected_queue = buckets + 255 * 16
    selected_task = word(selected_queue)
    name, length = struct.unpack("<II", cpu.mem_read(selected_task + 0xc4, 8))
    assert length == 7 and cpu.mem_read(name, length + 1) == b"Initial\0"
    assert selected_task != parent and word(selected_task + 0x1c) == 0x2009d6e0
    assert word(0x203b5b48) == selected_queue and word(0x203b5b34) == 0
    child_queue = buckets + 190 * 16
    assert word(child_queue) == 0 and word(child + 0x158) == 4
    expected = [(child_handle, 52), (child_handle, 116), (child_handle, 57), (companion, 133),
                (child_handle, 141), (child_handle, 137), (1, 58), (child_handle, 54), (1, 93), (4, 116)]
    if bound:
        expected.extend([(1, 58), (1, 58)])
    events: list[dict[str, int | str]] = []
    code = guest.reg_read(UC_ARM_REG_PC) & ~4095
    cpu.mem_map(code, 4096, 5)
    cpu.mem_write(code, bytes(guest.mem_read(code, 4096)))
    try:
        for obj, op in expected:
            assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (obj, op)
            saved = cpu.context_save()
            selected, pc, sp, lr, status = enter_task_supervisor(cpu, guest)
            assert selected == parent and pc & ~4095 == code
            cpu.emu_start(0x20001008, pc, count=20000)
            assert cpu.reg_read(UC_ARM_REG_PC) == pc and cpu.reg_read(UC_ARM_REG_CPSR) == status
            assert cpu.reg_read(UC_ARM_REG_SP) == sp and cpu.reg_read(UC_ARM_REG_LR) == lr
            result = cpu.reg_read(UC_ARM_REG_R0)
            assert result == (2 if (obj, op) == (4, 116) and not bound else 0)
            value = cpu.reg_read(UC_ARM_REG_R3)
            row = dict(event="parent activation service", object=obj, operation=op, status=result)
            if op == 52:
                assert word(child + 0x38) == 1405572
            elif op == 116 and result == 0:
                assert value == (companion if obj == child_handle else 2)
                owner = parent if obj == 4 else child
                assert word(owner + 0x124) == slot(value) and word(slot(value)) == value << 6 | 5
                row.update(companion=value)
            elif op == 57:
                assert cpu.mem_read(child + 0x13c, 8) == struct.pack("<II", 0x17a3f04, 1)
            elif op == 58:
                other = cpu.reg_read(UC_ARM_REG_R5)
                assert word(slot(value)) == value << 6 | 2 and word(slot(other)) == other << 6 | 2
                assert word(slot(value) + 16) == slot(other) and word(slot(other) + 16) == slot(value)
                row.update(first=value, second=other)
            elif op == 54:
                assert cpu.mem_read(child_queue, 8) == struct.pack("<II", child, child)
                assert word(child + 0x158) == 0 and word(child + 0xac) == 190
                assert word(0x203b5b48) == selected_queue and word(selected_queue) == selected_task
                assert word(0x203b5b34) == 0
                row.update(ready_child=child, selected_task=selected_task, selected_name="Initial",
                           child_priority=190, selected_priority=255)
            elif op == 93:
                assert value == endpoint + 2 and word(slot(value)) == value << 6 | 9
                row.update(semaphore=value)
            events.append(row)
            for register in range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1):
                guest.reg_write(register, cpu.reg_read(register))
            cpu.context_restore(saved)
            guest.emu_start(pc, 0, count=20000)
    finally:
        cpu.mem_unmap(code, 4096)
    obj, op, packet = (guest.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3))
    assert (obj, op) == ((endpoint, 152) if bound else (4, 162))
    events.append(dict(event="next activation request", object=obj, operation=op, argument=packet))
    if bound:
        rows = list(struct.iter_unpack("<4I", guest.mem_read(packet, 112)))
        assert [row[0] for row in rows] == [0, 3, 3, 3, 3, 67, 128]
        assert rows[-1] == (128, 1, 2, 0)
        parent_state = word(parent + 0x158)
        request = word(parent + 0x118)
        assert word(slot(endpoint + 1) + 12) == 0
        _, pc, sp, lr, status = enter_task_supervisor(cpu, guest)
        cpu.mem_map(code, 4096, 5)
        cpu.mem_write(code, bytes(guest.mem_read(code, 4096)))
        stop = 0x200b0a00 if activated else pc
        try:
            cpu.emu_start(0x20001008, stop, count=4096)
        finally:
            cpu.mem_unmap(code, 4096)
        assert cpu.reg_read(UC_ARM_REG_PC) == stop
        assert parent_state == (0 if activated else 4)
        assert word(parent + 0x158) == (21 if activated else 4)
        assert word(0x203b5b34) == int(activated) and word(word(0x203b5b48)) == selected_task
        assert word(parent + 0x118) == 0
        if activated:
            assert word(parent) == 58
            assert word(parent + 0x1c) == pc
            expected_handoff = struct.pack("<II", 0x1803fa4, 0x2009f428) if schedule_root else bytes(8)
            assert cpu.mem_read(0x200c2eb8, 8) == expected_handoff
        else:
            assert cpu.reg_read(UC_ARM_REG_CPSR) == status and cpu.reg_read(UC_ARM_REG_LR) == lr
            assert cpu.reg_read(UC_ARM_REG_SP) == sp and cpu.reg_read(UC_ARM_REG_R0) == 58
        assert word(slot(endpoint + 1) + 12) == request
        events.append(dict(event="parent send outcome", peer=endpoint + 1, request=request, pc=stop,
                           before_state=parent_state, after_state=word(parent + 0x158),
                           reschedule=word(0x203b5b34), selected_task=word(word(0x203b5b48))))
        if schedule_root:
            cpu.emu_start(stop, 0x2009ee24, count=4096)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009ee24
            assert cpu.reg_read(UC_ARM_REG_SP) == 0x1803fa4
            entry = word(selected_task + 0x1c)
            expected_sp = word(selected_task + 0x18)

            def stop_at_entry(machine: Uc, address: int, size: int, data: object) -> None:
                """Stop before reexecuting root initialization after the modeled task selection."""
                machine.emu_stop()

            def record_scheduler_frame(machine: Uc, address: int, size: int, data: object) -> None:
                """Verify the bank and continuation used for a native task return."""
                mode = machine.reg_read(UC_ARM_REG_CPSR) & 31
                stack = machine.reg_read(UC_ARM_REG_SP)
                link = machine.reg_read(UC_ARM_REG_LR)
                assert (mode, stack, link) == (31, 0x1803fa4, 0x2009f428)
                events.append(dict(event="scheduler frame at task dispatch", mode=mode, sp=stack, lr=link,
                                   selected=machine.reg_read(UC_ARM_REG_R0)))

            dispatch_hook = cpu.hook_add(UC_HOOK_CODE, record_scheduler_frame, begin=0x200b0a0c, end=0x200b0a0c)
            hook = cpu.hook_add(UC_HOOK_CODE, stop_at_entry, begin=entry, end=entry)
            try:
                cpu.emu_start(0x2009ee24, entry, count=20000)
            finally:
                cpu.hook_del(hook)
                cpu.hook_del(dispatch_hook)
            assert events[-1]["event"] == "scheduler frame at task dispatch" and events[-1]["selected"] == selected_task
            assert cpu.reg_read(UC_ARM_REG_PC) == entry and cpu.reg_read(UC_ARM_REG_SP) == expected_sp
            assert word(0x203b5b4c) == selected_task and word(parent + 0x158) == 21
            events.append(dict(event="native scheduler return to root Initial", task=selected_task, pc=entry,
                               sp=expected_sp, blocked_parent=parent, ready_child=child))
    return events
