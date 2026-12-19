"""Exploratory partition 47 input. Check only the observed five-access sequence."""

from unicorn.arm_const import UC_ARM_REG_PC


def bind(guest, page, prefix, task, events, first=0, second=0):
    """Supply two explicit board samples. Observe all three stores without effects."""
    assert page == prefix + 0x1F00000
    steps = iter((
        (0x1350C, 0x11C, None, first),
        (0x13528, 0x11C, first | 0x100, None),
        (0x1352C, 0xFC, None, second),
        (0x13540, 0xFC, second & ~0x100, None),
        (0x13548, 0x11C, first, None),
    ))

    def observe(machine, offset, size, written):
        expected = next(steps, None)
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert expected and size == 4 and expected[:3] == (pc, offset, written), (pc, offset, size, written)
        events.append(dict(event="modeled NVDIMM word" if written is None else "NVDIMM store without effect",
                           task=task, pc=pc, physical=0x80000000 + offset,
                           value=expected[3] if written is None else written))
        return expected[3]

    def read(machine, offset, size, data):
        return observe(machine, offset, size, None)

    def write(machine, offset, size, value, data):
        observe(machine, offset, size, value)

    guest.mmio_map(page, 4096, read, None, write, None)
