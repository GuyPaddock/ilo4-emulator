"""Observe the two clock domains and nested event traffic during the pending EEPROM read."""

from dataclasses import dataclass
import struct

from unicorn import UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10


def clock_sample(cpu, pair, ticker, tasks):
    from retry_lookup import local_slot, word
    from root_timer import q32

    def waiting(task, handle, clock):
        timer = local_slot(cpu, word(cpu, task + 0x78), handle)
        assert word(cpu, timer) == handle << 6 | 7 and word(cpu, timer + 48) == clock
        assert word(cpu, task + 0x158) == 21
        assert word(cpu, task + 0x124) == word(cpu, timer + 12) != 0
        assert word(cpu, word(cpu, timer + 12) + 60) & ~3 == timer + 12
        return q32(cpu, timer + 32)

    tx, rx = pair["tx"], pair["rx"]
    assert tasks[pair["worker"]] == 9 and tasks[pair["task"]] == tasks[ticker] == 25
    assert word(cpu, pair["task"] + 0x124) == tx and word(cpu, pair["task"] + 0x158) == 21
    assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
    tick, fast = 0x203B65B4, 0x200EF33C
    assert word(cpu, tick + 8) == 0x200B69AC and word(cpu, tick + 0x5C) == 1
    return dict(event="pending EEPROM clocks", client=pair["task"], worker=pair["worker"], ticker=ticker,
                standard=q32(cpu, tick + 0x60), high_res=q32(cpu, 0x200EF3DC),
                tick_deadline=waiting(ticker, pair.get("tick_handle", 192), tick), i2c_deadline=waiting(pair["worker"], 47, fast),
                health_deadline=waiting(pair["health"], 66, fast),
                counter=int.from_bytes(cpu.mem_read(0xC0000098, 8), "little"))


@dataclass(frozen=True)
class EventCopy:
    """One direction of an event RPC, while an unrelated log return is outstanding."""

    sender: int
    receiver: int
    tx: int
    rx: int
    source: int
    destination: int
    after: bytes
    physical: int
    reply: bool
    outer: int
    original_peer: int

    @classmethod
    def capture(cls, cpu, task, tasks, prefix, address, access, size, reply, reply_pages, low, high):
        from initial_task_services import page_descriptor
        from retry_lookup import word

        tx, rx, src, dst = (cpu.reg_read(r) for r in (UC_ARM_REG_R7, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_R10))
        sender, receiver = ((word(cpu, req + 32) << 9) & 0xFFFFFFFF for req in (tx, rx))
        assert sender == task and word(cpu, 0x203B5B4C) == sender
        assert (tasks[sender], tasks[receiver]) == ((25, 34) if reply else (34, 25))
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        source, destination = word(cpu, tx + 36), word(cpu, rx + 36)
        assert src == prefix + source and dst == address and address & 0x1FFFFFF == destination
        assert access == UC_MEM_READ_UNMAPPED and size == 4
        outer, = reply_pages
        client, _, cursor, _ = reply_pages[outer]
        peer = word(cpu, outer + 40)
        assert word(cpu, client + 0x124) == outer and word(cpu, client + 0x158) == 21
        assert word(cpu, outer + 36) == cursor and word(cpu, peer + 40) == outer
        assert len({outer, peer, tx, rx}) == 4
        assert (word(cpu, peer + 32) << 9) & 0xFFFFFFFF == (receiver if reply else sender)
        pages = []
        for location in (src, dst):
            descriptor = page_descriptor(cpu, location & ~4095)
            assert descriptor & 4095 == 0xFFE and low <= descriptor & ~4095 <= high - 4096
            pages.append(descriptor & ~4095)
        assert pages[0] != pages[1]
        start, end = src % 4096, dst % 4096
        origin, target = (bytes(cpu.mem_read(p, 4096)) for p in pages)
        expected = bytearray(target)
        if reply:
            assert struct.unpack_from("<4I", origin, start) == (128, 0, 22, 0)
            assert struct.unpack_from("<4I", target, end) == (128, 0, 0, 0)
            struct.pack_into("<4I", expected, end, 128, 0, 22, 1)
        else:
            kind, payload, length, used = struct.unpack_from("<4I", origin, start)
            assert (kind, length, used) == (1, 40, 0)
            assert struct.unpack_from("<8I", origin, start + 16) == (64, 0, 0, 0, 128, 0, 0, 0)
            kind, output, capacity, done = struct.unpack_from("<4I", target, end)
            assert (kind, capacity, done) == (1, 40, 0)
            extra = struct.unpack_from("<4I", target, end + 16)
            assert (extra[0], extra[2], extra[3]) == (4, 22, 0)
            assert payload // 4096 == source // 4096 and output // 4096 == destination // 4096
            assert max(payload % 4096, output % 4096) <= 4096 - length
            expected[output % 4096:output % 4096 + length] = origin[payload % 4096:payload % 4096 + length]
            struct.pack_into("<5I", expected, end + 12, 40, 0, 0, 0, 1)
            struct.pack_into("<4I", expected, end + 32, *extra)
        return cls(sender, receiver, tx, rx, source, destination, bytes(expected), pages[1], reply, outer, peer)

    def complete(self, cpu):
        from retry_lookup import word

        assert word(cpu, self.outer + 40) == self.original_peer and word(cpu, self.original_peer + 40) == self.outer
        advance = 0 if self.reply else 32
        assert word(cpu, self.tx + 36) == self.source + advance
        assert word(cpu, self.rx + 36) == self.destination + advance
        assert word(cpu, self.tx + 40) == (0 if self.reply else self.rx)
        assert word(cpu, self.rx + 40) == (0 if self.reply else self.tx)
        actual = cpu.mem_read(self.physical, 4096)
        assert actual == self.after
        return dict(event="nested event reply" if self.reply else "nested event delivery", task=self.sender,
                    receiver=self.receiver, tx=self.tx, rx=self.rx, log=self.outer, peer=self.original_peer,
                    advance=advance, value=22 if self.reply else 40)
