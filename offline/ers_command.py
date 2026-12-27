"""Observe command 10 inside the scheduled PJFS worker without supplying a result."""

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

from initial_task_services import page_descriptor
from retry_lookup import word


def observe(cpu, guest, task, prefix, events):
    """Follow the worker record, native helper call and returned error in one turn."""
    def read(local):
        entry = page_descriptor(cpu, (prefix + local) & ~4095)
        assert entry & 4095 == 0xffe and local % 4 == 0
        return word(cpu, (entry & ~4095) + local % 4096)

    worker = 0x45604
    header = worker + 132
    context = 0x45580
    points = (0x138e4, 0x13c50, 0x1db18, 0x1db84, 0x1db88, 0x13fc4)
    index = 0

    def visit(machine, pc, size, data):
        nonlocal index
        reg = machine.reg_read
        sp = reg(UC_ARM_REG_SP)
        if pc == points[0]:
            assert reg(UC_ARM_REG_R0) == worker
            if read(header) != 10:
                return
        elif not index:
            return
        assert pc == points[index]
        index += 1
        if pc == 0x138e4:
            assert read(worker) == context and read(header + 60) == 20
            events.append(dict(event="PJFS command 10 entry", task=task, worker_record=worker,
                               context=context, gate=read(context + 20), field=read(header + 68),
                               bound=read(0x3c528)))
        elif pc == 0x13c50:
            assert reg(UC_ARM_REG_R0) == context and reg(UC_ARM_REG_R1) == sp + 36
            assert reg(UC_ARM_REG_R2) == header + 12
        elif pc == 0x1db18:
            assert reg(UC_ARM_REG_R3) == 0
        elif pc == 0x1db84:
            assert reg(UC_ARM_REG_R3) == header + 12 and reg(UC_ARM_REG_R1) == context
            assert [read(sp + offset) for offset in (0, 4, 8)] == [1, 1, 2]
        elif pc == 0x1db88:
            assert reg(UC_ARM_REG_R0) == 0
            events.append(dict(event="PJFS command 10 helper return", task=task, pc=pc,
                               result=reg(UC_ARM_REG_R0), error=read(sp + 712)))
        else:
            assert [read(worker + offset) for offset in (204, 208, 212)] == [0xffffffff, 0xffffffff, 2]
            events.append(dict(event="PJFS command 10 result stored", task=task, pc=pc, output=worker + 204))
            index = 0

    for address in points:
        guest.hook_add(UC_HOOK_CODE, visit, begin=address, end=address)
