"""Verify stock peer startup on the cold HEALTH path."""

import struct
from dataclasses import dataclass, field

from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from initial_task_services import page_descriptor
from retry_lookup import word


SVCSILO_PLATFORM_VIEWS = {0x1f14000: 0xd1000000, 0x1f00000: 0x80000000}
SVCSILO_PLATFORM_READS = {0x11824: 0xd1000012, 0x11834: 0xd1000010, 0x11844: 0x80000073}
SVCSILO_PLATFORM_WRITES = {0x11830: 0xd1000012, 0x1183c: 0xd1000010, 0x1184c: 0x80000073}
SVCSILO_BOARD_COUNTER_READS = {
    0x457a8: 0x88, 0x457ac: 0x8c, 0x457bc: 0x88, 0x457c0: 0x8c,
}


@dataclass
class SvcsIloStartupRegisters:
    """Retain the three observed platform bytes across scheduled svcsILO turns."""

    samples: dict[int, int] = field(default_factory=dict)

    def map_view(self, cpu: Uc, guest: Uc, task: int, page: int, physical: int,
                 events: list[dict[str, int | str]]) -> None:
        """Expose the translated byte registers to the observed stock instructions."""
        assert word(cpu, 0x203b5b4c) == task and page_descriptor(cpu, page) == physical | 0xff2

        def read(machine: Uc, offset: int, size: int, data: object) -> int:
            """Offer a retained byte, a boot-board sample or a declared synthetic input."""
            pc = machine.reg_read(UC_ARM_REG_PC)
            address = physical + offset
            assert size == 1 and address == SVCSILO_PLATFORM_READS[pc]
            if address not in self.samples:
                self.samples[address] = cpu.mem_read(address, 1)[0] if physical == 0xd1000000 else 0
            value = self.samples[address]
            events.append(dict(event="modeled svcsILO platform byte read", task=task, pc=pc,
                               physical=address, value=value))
            return value

        def write(machine: Uc, offset: int, size: int, value: int, data: object) -> None:
            """Retain the native store in the byte model without applying peripheral effects."""
            pc = machine.reg_read(UC_ARM_REG_PC)
            address = physical + offset
            assert size == 1 and address == SVCSILO_PLATFORM_WRITES[pc]
            previous = self.samples[address]
            assert value == {0xd1000012: 1, 0xd1000010: previous & 0xfb, 0x80000073: previous & 0xbf}[address]
            self.samples[address] = value
            events.append(dict(event="modeled svcsILO platform byte write", task=task, pc=pc,
                               physical=address, value=value))

        guest.mmio_map(page, 4096, read, None, write, None)


@dataclass
class BlackboxNotification:
    """Snapshot the submitted notification and follow its two native descriptor cursors."""

    parent: int
    request: int
    local: int
    rows: tuple[tuple[int, int, int, int], ...]
    receiver: int = 0
    receiver_request: int = 0
    receiver_local: int = 0
    receiver_physical: int = 0

    @classmethod
    def capture(cls, cpu: Uc, guest: Uc, parent: int, prefix: int, local: int) -> "BlackboxNotification":
        """Check the notice header and descriptor extent before the native send."""
        request = word(cpu, parent + 0x118)
        assert (word(cpu, request + 32) << 9) & 0xffffffff == parent
        assert word(cpu, parent + 0x1ec) <= local <= word(cpu, parent + 0x1f0) - 96
        rows = tuple(struct.iter_unpack("<4I", guest.mem_read(prefix + local, 96)))
        assert rows[0] == (0, 1, 15, 0)
        assert [row[0] for row in rows] == [0, 3, 3, 3, 3, 67]
        assert all(row[3] == 0 for row in rows)
        return cls(parent, request, local, rows)

    def backing(self, cpu: Uc, address: int) -> int:
        """Bind only the writable stack pages used by the reciprocal native requests."""
        sender = cpu.reg_read(UC_ARM_REG_R7)
        receive = cpu.reg_read(UC_ARM_REG_R6)
        assert sender == self.request and word(cpu, sender + 40) == receive and word(cpu, receive + 40) == sender
        assert word(cpu, sender + 36) == self.local
        handler = (word(cpu, receive + 32) << 9) & 0xffffffff
        assert handler != self.parent and word(cpu, self.parent + 0x78) == word(cpu, handler + 0x78)
        assert word(cpu, 0x203b5b4c) in (self.parent, handler)
        name, length = struct.unpack("<2I", cpu.mem_read(handler + 0xc4, 8))
        assert length == 18 and cpu.mem_read(name, length) == b"AspaceErrorHandler"
        pc = cpu.reg_read(UC_ARM_REG_PC)
        owner, operand, local = ((self.parent, UC_ARM_REG_R9, self.local) if pc == 0x200a38a0 else
                                  (handler, UC_ARM_REG_R10, word(cpu, receive + 36)))
        assert address == cpu.reg_read(operand) and address & 0x1ffffff == local
        assert word(cpu, owner + 0x1ec) <= local <= word(cpu, owner + 0x1f0) - 96
        assert local % 4096 <= 4096 - 96
        pte = page_descriptor(cpu, address & ~4095)
        assert pte & 4095 == 0xffe
        physical = pte & ~4095
        if pc == 0x200a38a8:
            assert not self.receiver_request
            self.receiver = handler
            self.receiver_request = receive
            self.receiver_local = local
            self.receiver_physical = physical
        else:
            assert tuple(struct.iter_unpack("<4I", cpu.mem_read(physical + local % 4096, 96))) == self.rows
        return physical

    def complete(self, cpu: Uc, selected: int) -> dict[str, int | str]:
        """Verify the native copied header, completed rows and blocked parent's request."""
        assert selected == self.receiver and word(cpu, self.parent + 0x158) == 21
        assert word(cpu, self.parent + 0x118) == 0 and word(cpu, self.parent + 0x124) == self.request
        assert word(cpu, self.request + 36) == self.local + 96
        assert word(cpu, self.request + 40) == self.receiver_request
        assert word(cpu, self.receiver_request + 36) == self.receiver_local + 96
        assert word(cpu, self.receiver_request + 40) == self.request
        delivered = list(struct.iter_unpack("<4I", cpu.mem_read(self.receiver_physical + self.receiver_local % 4096, 96)))
        assert delivered[0] == (0, 1, 15, 1)
        assert [row[0] for row in delivered[1:]] == [3, 3, 3, 3, 67]
        assert all(row[2:] == (0x45455246, 1) for row in delivered[1:])
        return dict(event="native BLACKBOX startup notice delivered", task=self.parent, handler=self.receiver,
                    request=self.request, receiver=self.receiver_request, words=24)
