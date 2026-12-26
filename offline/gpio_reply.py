"""Observe GPIO service transfers after the first brownout reply, with synthetic byte inputs."""

import json
import os
import struct
import sys

from health_interface import Interface
from retry_lookup import word
from single_page_service import ServiceCopy
from smif_transfer import compare_pages
from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R3

BROWNOUT = bytes.fromhex("e10b00370100000000000000")
OTHER = bytes.fromhex("e10e00000000000000000000")
PROVIDER = bytes.fromhex("e10d00008000000004000000")
FOLLOWUP = bytes.fromhex("e10301010000000000000000")


def compare_bytes() -> int:
    """Branch before processing any more clients. Keep zero as the continuing case."""
    sys.stdout.flush()
    for sample in (0xA5, 0xFF):
        pid = os.fork()
        if pid == 0:
            return sample
        assert os.waitpid(pid, 0) == (pid, 0)
    return 0


class Replies:
    def __init__(self, interface: Interface, start: int):
        self.sample = compare_bytes()
        self.interface = interface
        self.start = start
        self.clients = {r["partition"]: r for r in interface.pair["members"]}
        assert len(self.clients) == 5 and self.clients[8]["task"] == interface.parent
        self.sequence = [(20, BROWNOUT), (20, BROWNOUT), (49, OTHER), (8, interface.packet),
                         (34, OTHER), (25, PROVIDER), (8, FOLLOWUP)]
        self.index = 0
        self.reply = self.read = self.direct = False

    def expected(self, operation: int) -> tuple[int, int, int]:
        client, _ = self.sequence[self.index]
        assert operation == (66 if self.reply else 152 if self.direct else 59)
        return (14, client, 515) if self.reply else (client, 14, 12)

    def complete(self, cpu: Uc, copy: ServiceCopy, events: list[dict]) -> None:
        partition, packet = self.sequence[self.index]
        peer = self.clients[partition]
        gpio = self.interface.pair
        tasks = (peer["task"], gpio["worker"])
        pair = (peer["request"], gpio["rx"])
        assert copy.reply is self.reply
        assert (copy.sender, copy.receiver) == (tasks[::-1] if copy.reply else tasks)
        assert (copy.tx, copy.rx) == (pair[::-1] if copy.reply else pair)
        if not self.reply:
            assert copy.payload == packet
            events.append(dict(event="GPIO packet delivered", task=peer["task"], request=copy.tx,
                               partition=partition, direct=self.direct, payload=packet.hex()))
        else:
            expected = bytes(515)
            if partition == 8:
                assert self.read and self.direct == (self.index == 6)
                expected = bytes([0, self.sample]) + bytes(513)
                parent = self.interface
                compare_pages(cpu, self.pages)
                assert parent.page.data(cpu, parent.output, 515) == expected
                events.append(dict(event="HEALTH GPIO reply checked", task=parent.parent, length=515,
                                   sample=self.sample, descriptor=parent.local, output=parent.output,
                                   pages=sorted(self.pages)))
            assert copy.payload == expected
            self.index += 1
        self.reply = not self.reply

    def begin_followup(self, cpu: Uc) -> None:
        """Predict the second reply from a separate synthetic register sample."""
        assert self.direct and self.reply and self.index == 6 and self.read and self.sample == 0
        self.interface.snapshot = self.interface.page.expected(cpu, [])
        self.read = False
        self.sample = 0x5A

    def map_byte(self, cpu: Uc, guest: Uc, page: int, task: int, events: list[dict]) -> None:
        packet = FOLLOWUP if self.direct else self.interface.packet
        assert self.reply and not self.read and self.sequence[self.index] == (8, packet)
        assert self.interface.page.data(cpu, self.interface.body, 12) == packet
        register = 0x40 + int(self.direct)
        parent = self.interface
        compare_pages(cpu, parent.snapshot)
        self.pages = parent.page.expected(cpu, [
            (parent.local + 44, struct.pack("<I", 515)), (parent.output, bytes([0, self.sample]) + bytes(513)),
        ])

        def read(machine, offset, width, data):
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert not self.read and (pc, offset, width) == (0x100F4, register, 1)
            self.read = True
            events.append(dict(event="modeled GPIO byte read", task=task, pc=pc, physical=0x80000000 + register,
                               width=width, value=self.sample))
            return self.sample

        def reject_store(machine, offset, width, value, data):
            raise AssertionError((offset, width, value))

        guest.mmio_map(page, 4096, read, None, reject_store, None)

    def next_send(self, cpu: Uc, guest: Uc, prefix: int) -> None:
        parent = self.interface
        assert not self.reply and self.index == 6 and not self.direct
        assert word(cpu, parent.server + 12) == parent.pair["rx"]
        assert guest.reg_read(UC_ARM_REG_R3) == parent.local
        parent.page.verify(cpu, prefix)
        rows = list(struct.iter_unpack("<4I", guest.mem_read(prefix + parent.local, 48)))
        assert rows == [(0, 256, 0, 0), (65, parent.body, 12, 0), (145, parent.output, 515, 0)]
        assert parent.page.data(cpu, parent.body, 12) == FOLLOWUP
        self.direct = True

    def finish(self, events: list[dict]) -> None:
        assert self.direct and self.reply and self.index == 6
        print("GPIO_REPLY", json.dumps(dict(sample=self.sample, events=events[self.start:])), flush=True)
        if self.sample:
            os._exit(0)
