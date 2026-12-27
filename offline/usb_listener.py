"""Bound the CD-ROM register model and verify native USB reference waits."""

from unicorn import UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from retry_lookup import word

CDROM = 0x23499000
FLOPPY = 0x23493000


def attach(cpu, guest, page, address, access, size, events):
    assert (access, address - page, size) == (UC_MEM_READ_UNMAPPED, 0x332, 2)
    assert page_descriptor(cpu, page) == 0xC0010FF2
    expected = iter(((0x1C044, 0x332, None), (0x1C088, 0x92, None), (0x1C098, 0x92, 0)))

    def observe(machine, offset, width, value):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert width == 2 and word(cpu, 0x203B5B4C) == CDROM
        assert (pc, offset, value) == next(expected, None)
        events.append(dict(event="USB modeled CDROM halfword", task=CDROM, pc=pc,
                           offset=offset, action="read zero" if value is None else "discard zero"))

    def read(machine, offset, width, data):
        observe(machine, offset, width, None)
        return 0

    def write(machine, offset, width, value, data):
        observe(machine, offset, width, value)

    guest.mmio_map(page, 4096, read, None, write, None)


def reference_wait(cpu, task, handle, slot, selected):
    assert selected == 0x234B9000 and handle == {CDROM: 277, FLOPPY: 302}[task]
    target = word(cpu, slot + 32)
    node = word(cpu, task + 0x124)
    assert word(cpu, slot) == handle << 6 | 1
    assert word(cpu, slot + 16) == word(cpu, task + 0x78)
    assert word(cpu, target) & 63 == 9 and word(cpu, target + 28) == 0xFFFFFFFF
    assert word(cpu, target + 32) == 0 and word(cpu, target + 12) == node
    assert word(cpu, task + 0x158) == 21 and word(cpu, node + 32) << 9 & 0xFFFFFFFF == task
    assert word(cpu, node + 40) == word(cpu, task + 0x90)
    assert word(cpu, node + 60) & ~3 == target + 12
    return dict(event="USB semaphore reference wait", task=task, handle=handle,
                reference=slot, target=target, node=node, selected=selected)
