"""Stress the nested event-copy observer with unrelated synthetic task and page addresses."""

import struct
import unittest

from unicorn import UC_ARCH_ARM, UC_MEM_READ_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from provider_i2c import EventCopy


class TransferChecks(unittest.TestCase):
    client, logger, events = 0x10000, 0x11000, 0x12000
    outer, peer = 0x13000, 0x13040
    tx, rx = 0x13100, 0x13140
    source, destination = 0x14100, 0x19200
    data = bytes(range(40))

    def put(self, address, *values):
        self.cpu.mem_write(address, struct.pack(f"<{len(values)}I", *values))

    def setUp(self):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x10000, 0x10000)
        self.cpu.mem_map(0x203B5000, 4096)
        self.cpu.mem_map(0xA0004000, 4096)
        self.put(0xA0004080, 0x16001)
        self.put(0xA0004100, 0x17001)
        self.put(0x16010, 0x14FFE)
        self.put(0x1701C, 0x19FFE)
        self.put(self.client + 0x124, self.outer)
        self.put(self.client + 0x158, 21)
        self.put(self.outer + 32, self.client >> 9, 0x3300, self.peer)
        self.put(self.peer + 32, self.logger >> 9, 0x2200, self.outer)
        self.put(self.tx + 32, self.logger >> 9, 0x4100, self.rx)
        self.put(self.rx + 32, self.events >> 9, 0x7200, self.tx)
        self.put(self.source, 1, 0x4300, 40, 0, 64, 0, 0, 0, 128, 0, 0, 0)
        self.cpu.mem_write(0x14300, self.data)
        self.put(self.destination, 1, 0x7500, 40, 0, 4, 0x7600, 22, 0)
        self.replies = {self.outer: (self.client, 0x4000000, 0x3300, 0x1AFFE)}

    def capture(self, reply=False):
        tasks = {self.logger: 34, self.client: 25, self.events: 25}
        if reply:
            sender, tx, rx, src, dst = self.events, self.rx, self.tx, 0x4007220, 0x2004120
        else:
            sender, tx, rx, src, dst = self.logger, self.tx, self.rx, 0x2004100, 0x4007200
        self.put(0x203B5B4C, sender)
        for reg, value in ((UC_ARM_REG_R7, tx), (UC_ARM_REG_R6, rx), (UC_ARM_REG_R9, src), (UC_ARM_REG_R10, dst)):
            self.cpu.reg_write(reg, value)
        return EventCopy.capture(self.cpu, sender, tasks, src & ~0x1FFFFFF, dst, UC_MEM_READ_UNMAPPED,
                                 4, reply, self.replies, 0x10000, 0x20000)

    def deliver(self):
        transfer = self.capture()
        self.put(self.tx + 36, 0x4120)
        self.put(self.rx + 36, 0x7220)
        self.put(self.destination + 12, 40, 0, 0, 0, 1, 4, 0x7600, 22, 0)
        self.cpu.mem_write(0x19500, self.data)
        return transfer

    def prepare_reply(self):
        transfer = self.deliver()
        self.assertEqual(transfer.complete(self.cpu)["advance"], 32)
        self.put(self.destination + 32, 128, 0, 22, 0)
        return self.capture(reply=True)

    def test_return_unpairs_only_the_inner_call(self):
        reply = self.prepare_reply()
        self.put(self.source + 40, 22, 1)
        self.put(self.tx + 40, 0)
        self.put(self.rx + 40, 0)
        result = reply.complete(self.cpu)
        self.assertEqual((result["task"], result["receiver"], result["value"]), (self.events, self.logger, 22))
        self.assertEqual(set(self.replies), {self.outer})
        self.put(self.peer + 40, 0)
        with self.assertRaises(AssertionError):
            reply.complete(self.cpu)

    def test_unrelated_page_write_fails_even_when_message_matches(self):
        transfer = self.deliver()
        self.cpu.mem_write(0x19FFF, b"X")
        with self.assertRaises(AssertionError):
            transfer.complete(self.cpu)

    def test_reply_value_alone_does_not_release_client(self):
        reply = self.prepare_reply()
        self.put(self.source + 40, 22, 1)
        with self.assertRaises(AssertionError):
            reply.complete(self.cpu)

    def test_wrong_owner_or_changed_mapping(self):
        for address, value in (
            (self.client + 0x124, self.tx), (self.outer + 36, 0x3310),
            (self.tx + 40, self.peer), (self.rx + 40, self.outer), (self.peer + 32, self.client >> 9),
            (self.source + 4, 0x5000), (0x1701C, 0x14FFE),
        ):
            saved = bytes(self.cpu.mem_read(address, 4))
            self.put(address, value)
            with self.subTest(address=address), self.assertRaises(AssertionError):
                self.capture()
            self.cpu.mem_write(address, saved)


if __name__ == "__main__":
    unittest.main()
