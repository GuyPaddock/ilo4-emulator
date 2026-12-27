"""Observe the USB power worker's first halfwords without simulating a device reply."""

from unicorn import UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from retry_lookup import word

PARENT = 0x234B9000
TASK = 0x234A1000
INTERRUPT = 0x2349F000
LOCAL = 0x1F06000
PHYSICAL = 0x80400000
CHILDREN = {
    155: (TASK, 0x17848, b"UHCI Wait Power Events", 190),
    174: (INTERRUPT, 0x17750, b"UHC Interrupt", 200),
}


def activation(cpu, handle, record, child, entry):
    task, start, label, priority = CHILDREN[handle]
    assert (child, entry) == (task, start)
    assert word(cpu, PARENT + 0x78) == word(cpu, child + 0x78)
    assert word(cpu, PARENT + 0x158) == word(cpu, child + 0x158) == 0
    assert word(cpu, record) == handle << 6 | 6 and word(cpu, record + 16) == child
    assert cpu.mem_read(word(cpu, child + 0xC4), word(cpu, child + 0xC8)) == label
    return priority


def interrupt_wait(cpu, selected, record):
    from chif_handler import device_wait

    driver = 0x200F4188
    assert selected == PARENT == word(cpu, 0x203B5B4C)
    assert word(cpu, driver + 68) == 9 and cpu.mem_read(word(cpu, driver + 64), 10) == b"IODUHCIHC\0"
    return device_wait(cpu, INTERRUPT, selected, record, handle=187, driver=driver,
                       priority=200, event="UHC interrupt wait")


def attach(cpu, guest, page, prefix, address, access, size, events):
    assert word(cpu, 0x203B5B4C) == TASK
    assert page == prefix + LOCAL and page_descriptor(cpu, page) == PHYSICAL | 0xFF2
    assert (address - page, access, size) == (0x22, UC_MEM_WRITE_UNMAPPED, 2)
    sequence = iter(((0x178D0, 0x22, 0x60C1), (0x178D8, 0x20, None),
                     (0x178E4, 0x28, 0), (0x17494, 0, None)))

    def observe(machine, offset, width, value):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert width == 2 and (pc, offset, value) == next(sequence, None)
        read = value is None
        events.append(dict(event="modeled UHCI read" if read else "discarded UHCI store",
                           task=TASK, physical=PHYSICAL + offset, pc=pc, width=width,
                           value=0 if read else value))

    def read(machine, offset, width, data):
        observe(machine, offset, width, None)
        return 0

    def write(machine, offset, width, value, data):
        observe(machine, offset, width, value)

    guest.mmio_map(page, 4096, read, None, write, None)
