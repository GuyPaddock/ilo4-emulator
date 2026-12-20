"""Exploratory NVDIMM ADR monitor inputs. No peripheral effects are simulated."""

from unicorn.arm_const import UC_ARM_REG_PC


def bind_adr(guest, prefix, task, events, *, status, control):
    """Recognize only the first ARM initialization sequence on the MR80000 page."""
    assert 0 <= status < 1 << 32 and 0 <= control < 1 << 32
    accesses = [(0x11E70, 0xB4, 4, None, status), (0x11E8C, 0xB0, 4, None, control)]
    if control & (1 << 30):
        accesses.append((0x11E94, 0xB4, 4, None, status))
    accesses.extend([
        (0x11EB8, 0x4E, 2, 6, None),
        (0x11EC0, 0x100, 4, 64, None),
        (0x11EC8, 0x4E, 2, 30, None),
        (0x11ED0, 0x100, 4, 1 << 30, None),
        (0x11EE0, 0x4E, 2, 31, None),
        (0x11EE8, 0x100, 4, 1 << 31, None),
    ])
    remaining = iter(accesses)

    def observe(machine, offset, size, written):
        pc = machine.reg_read(UC_ARM_REG_PC)
        step = next(remaining, None)
        assert step is not None and step[:4] == (pc, offset, size, written)
        events.append(dict(event="modeled ADR read" if written is None else "ADR store without effect",
                           task=task, pc=pc, physical=0x80000000 + offset, size=size,
                           value=step[4] if written is None else written))
        return step[4]

    def read(machine, offset, size, data):
        return observe(machine, offset, size, None)

    def write(machine, offset, size, value, data):
        observe(machine, offset, size, value)

    guest.mmio_map(prefix + 0x1F00000, 4096, read, None, write, None)
