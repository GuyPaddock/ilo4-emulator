"""Exploratory power-state monitor registers. No interrupts or host power changes."""

from dataclasses import dataclass

from unicorn.arm_const import UC_ARM_REG_PC

MONITOR = 0x23983000
PAGE = 0x1F02000
PHYSICAL = 0x80200000
MASK = 0x400303


@dataclass
class MonitorBoard:
    """Model pending bits as write-one-to-clear and remember the last enable word."""

    status: int
    enable: int | None = None
    selected: bool = False
    initialized: bool = False
    observed: int | None = None
    awaiting_sample: bool = False

    def __post_init__(self):
        assert 0 <= self.status < 1 << 32

    def read(self, pc, offset, width):
        assert (offset, width) == (0x70, 4)
        if pc == 0x21230:
            assert not self.selected
            self.selected = True
        else:
            assert pc == 0x1E040 and self.initialized and self.enable == 0
            assert self.awaiting_sample and self.observed is None
            self.observed = self.status & MASK or None
            self.awaiting_sample = self.observed is not None
        return self.status

    def write(self, pc, offset, width, value):
        assert width == 4 and self.selected
        if pc == 0x1DD68:
            assert not self.initialized and (offset, value) == (0x70, MASK)
            self.initialized = True
            self.status &= ~value
        elif pc == 0x1DFF4:
            assert offset == 0x70 and self.observed == value and value
            self.status &= ~value
            self.observed = None
        else:
            assert self.initialized and offset == 0x74 and self.observed is None
            assert (pc, value) in ((0x1DDD0, MASK), (0x1DFE8, 0))
            assert not self.awaiting_sample and self.enable != value
            if not value:
                assert self.enable == MASK
                self.awaiting_sample = True
            self.enable = value

    def bind(self, guest, page, prefix, task, events):
        assert page == prefix + PAGE and task == MONITOR

        def read(machine, offset, size, data):
            pc = machine.reg_read(UC_ARM_REG_PC)
            value = self.read(pc, offset, size)
            events.append(dict(event="modeled monitor read", task=task, pc=pc,
                               physical=PHYSICAL + offset, size=size, sample=value))
            return value

        def write(machine, offset, size, value, data):
            pc = machine.reg_read(UC_ARM_REG_PC)
            self.write(pc, offset, size, value)
            events.append(dict(event="monitor board store", task=task, pc=pc,
                               physical=PHYSICAL + offset, size=size, sample=value,
                               modeled_status=self.status, modeled_enable=self.enable))

        guest.mmio_map(page, 4096, read, None, write, None)


SHUTDOWN = 0x23978000
GPIO = 0x23240000


@dataclass
class ChildGPIO:
    """Check the observed read, write and readback through the shared GPIO worker."""

    sample: int
    completed: int = 0
    pending: bool = False
    accessed: bool = False

    def transfer(self, copy, events):
        if copy.sender == SHUTDOWN:
            assert not self.pending and self.completed < 3
            assert copy.receiver == GPIO
            expected = (b"\xe1\x0b\0\x07\x1b" + bytes(7) if self.completed == 1
                        else b"\xe1\x0c" + bytes(6) + b"\x07" + bytes(3))
            assert copy.payload == expected
            self.pending = True
        else:
            assert (copy.sender, copy.receiver) == (GPIO, SHUTDOWN)
            assert self.pending and self.accessed and len(copy.payload) == 515
            if self.completed != 1:
                assert copy.payload[259] == self.sample
            events.append(dict(event="power child GPIO completion", task=SHUTDOWN,
                               ordinal=self.completed, sample=self.sample))
            self.completed += 1
            self.pending = self.accessed = False

    def access(self, pc, width, events, store=None):
        assert self.pending and not self.accessed and width == 1
        if self.completed == 1:
            assert (pc, store) == (0x10B1C, 27)
            self.sample = store
        else:
            assert pc == 0x10AFC and store is None
        self.accessed = True
        events.append(dict(event="power child GPIO store" if store is not None else "power child GPIO read",
                           task=GPIO, physical=0xD1000007, pc=pc, sample=self.sample))
        return self.sample
