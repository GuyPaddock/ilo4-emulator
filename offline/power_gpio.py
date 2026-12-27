"""Keep provisional USB register effects separate from the scheduled GPIO messages."""

from unicorn import UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from retry_lookup import word


def attach(cpu, guest, task, page, prefix, address, access, size, events):
    """Admit only the observed byte and two halfword stores. No device acknowledgements."""
    assert word(cpu, 0x203B5B4C) == task == 0x234B9000
    first = page == prefix + 0x1F00000
    physical = 0x80000000 if first else 0x80400000
    assert page_descriptor(cpu, page) == physical | 0xFF2
    if first:
        assert (address - page, access, size) == (0xDE, UC_MEM_READ_UNMAPPED, 1)
    else:
        assert page == prefix + 0x1F06000
        assert (address - page, access, size) == (0x10, UC_MEM_WRITE_UNMAPPED, 2)
    observed = []

    def read(machine, offset, width, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert first and not observed and (pc, offset, width) == (0x195B0, 0xDE, 1)
        observed.append(offset)
        events.append(dict(event="modeled USB byte", task=task, physical=physical + offset, pc=pc, value=0))
        return 0

    def store(machine, offset, width, value, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        if first:
            assert observed == [0xDE] and (pc, offset, width, value) == (0x195C0, 0xDE, 1, 64)
        else:
            assert len(observed) < 2 and (pc, offset, width, value) == (0x19014, 16 + 2 * len(observed), 2, 138)
        observed.append(offset)
        events.append(dict(event="discarded USB register store", task=task, physical=physical + offset,
                           pc=pc, width=width, value=value))

    guest.mmio_map(page, 4096, read, None, store, None)
