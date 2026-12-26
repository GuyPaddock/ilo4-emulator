"""Observe the remaining GPIO reads between PMCI registration and PECI activation."""

import struct

from unicorn import Uc, UC_HOOK_MEM_READ
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R3

from gpio_reply import Replies
from retry_lookup import word
from single_page_service import ServiceCopy
from smif_transfer import Events, compare_pages

OFFSETS = (0x40, 0x41, 0x42, 0x43, 0x60, 0x61, 0x62, 0x63)
BLACKBOX = bytes.fromhex("e10a00000000000002000000")


class Scan:
    """Track a single outstanding GPIO transaction and its subsequent caller reads."""

    def __init__(self, prior: Replies) -> None:
        assert prior.index == 7 and prior.direct and not prior.reply and prior.sample == 0x5A
        self.prior = prior
        self.parent = prior.interface
        self.index = 1
        self.phase = "blackbox"
        self.sample = prior.sample
        self.pages = prior.pages
        self.consumed = False

    def expected(self, operation: int) -> tuple[int, int, int]:
        """Choose the wire contract from the previous completed transfer."""
        op, sender, receiver, size = {
            "blackbox": (59, 34, 14, 12),
            "indexed": (66, 14, 34, 515),
            "sending": (152, 8, 14, 12),
            "sampled": (66, 14, 8, 515),
        }[self.phase]
        assert operation == op
        return sender, receiver, size

    def observe(self, cpu: Uc, guest: Uc, prefix: int, events: Events) -> None:
        """Check the physical reply before observing the guest's byte load."""
        if self.consumed:
            return
        assert self.phase == "returned"
        compare_pages(cpu, self.pages)
        parent = self.parent
        parent.page.verify(cpu, prefix)
        local = parent.output + 1

        def read(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            if self.consumed:
                return
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert (address, size, pc) == (prefix + local, 1, 0x84800)
            assert machine.mem_read(address, 1)[0] == self.sample
            events.append(dict(event="HEALTH GPIO byte consumed", task=parent.parent, pc=pc, index=self.index,
                               local=local, sample=self.sample, prefix=prefix))
            self.consumed = True

        guest.hook_add(UC_HOOK_MEM_READ, read, begin=prefix + local, end=prefix + local)

    def packet(self) -> bytes:
        return bytes((0xE1, 3, 1, self.index)) + bytes(8)

    def sending(self, cpu: Uc, guest: Uc, prefix: int) -> None:
        """Validate the waiting server, descriptor list and request bytes on each send."""
        assert self.consumed and self.phase == "returned" and self.index < 7
        parent = self.parent
        assert word(cpu, parent.server + 12) == parent.pair["rx"]
        assert guest.reg_read(UC_ARM_REG_R3) == parent.local
        parent.page.verify(cpu, prefix)
        rows = list(struct.iter_unpack("<4I", guest.mem_read(prefix + parent.local, 48)))
        assert rows == [(0, 256, 0, 0), (65, parent.body, 12, 0), (145, parent.output, 515, 0)]
        self.index += 1
        assert parent.page.data(cpu, parent.body, 12) == self.packet()
        self.phase = "sending"

    def bind_byte(self, cpu: Uc, guest: Uc, page: int, task: int, events: Events) -> None:
        """Expose only the requested byte, with a synthetic zero for indices two through seven."""
        parent = self.parent
        assert self.phase == "delivered" and task == parent.pair["worker"]
        compare_pages(cpu, self.pages)
        self.sample = 0
        self.pages = parent.page.expected(cpu, [(parent.local + 44, struct.pack("<I", 515)),
                                                 (parent.output, bytes(515))])

        def read(machine: Uc, offset: int, width: int, data: object) -> int:
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert self.phase == "delivered" and (offset, width, pc) == (OFFSETS[self.index], 1, 0x100F4)
            self.phase = "sampled"
            events.append(dict(event="modeled GPIO byte read", task=task, index=self.index, pc=pc,
                               physical=0x80000000 + offset, width=width, value=self.sample))
            return self.sample

        def reject(machine: Uc, offset: int, width: int, value: int, data: object) -> None:
            raise AssertionError((offset, width, value))

        guest.mmio_map(page, 4096, read, None, reject, None)

    def complete(self, cpu: Uc, copy: ServiceCopy, events: Events) -> None:
        """Require the kernel to copy between the original request and receive records."""
        parent = self.parent
        client = 34 if self.phase in ("blackbox", "indexed") else 8
        peer = self.prior.clients[client]
        tasks = peer["task"], parent.pair["worker"]
        records = peer["request"], parent.pair["rx"]
        assert copy.reply == (self.phase in ("indexed", "sampled"))
        assert (copy.sender, copy.receiver) == (tasks[::-1] if copy.reply else tasks)
        assert (copy.tx, copy.rx) == (records[::-1] if copy.reply else records)
        if copy.reply:
            assert copy.payload == bytes(515)
            if client == 8:
                compare_pages(cpu, self.pages)
                self.consumed = False
            self.phase = "returned"
        else:
            assert copy.payload == (BLACKBOX if client == 34 else self.packet())
            events.append(dict(event="GPIO packet delivered", task=peer["task"], request=copy.tx,
                               partition=client, direct=client == 8, payload=copy.payload.hex()))
            if client == 8:
                self.pages = parent.page.expected(cpu, [])
            self.phase = "indexed" if client == 34 else "delivered"
