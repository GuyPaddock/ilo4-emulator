"""Exercise event and PJFS reply checks with independent, synthetic ARM pages."""

import struct
import unittest

from unicorn import UC_ARCH_ARM, UC_MEM_WRITE_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_PC

from pjfs_destination import SplitDestination
from pjfs_receive import ClientSend, WaitingReceive
from provider_feeder import LocalReply
from provider_receive import Receive


class TransferPages(unittest.TestCase):
    worker, client = 0x10000, 0x11000
    namespace, slots, table = 0x12000, 0x13000, 0x14000
    first, second, source = 0x15000, 0x17000, 0x18000
    prefix = 0x2000000

    def put(self, address, *values):
        self.cpu.mem_write(address, struct.pack(f"<{len(values)}I", *values))

    def setUp(self):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(self.worker, 0x10000)
        self.cpu.mem_map(0xA0004000, 4096)
        self.cpu.mem_map(0x203B5000, 4096)
        self.put(0xA0004080, self.table | 1)
        self.put(self.table + 9 * 4, self.first | 0xFFE, self.second | 0xFFE, self.source | 0xFFE)
        self.put(self.worker + 0x78, self.namespace)
        self.put(self.client + 0x78, self.namespace)
        self.put(self.namespace + 0x38, 3, self.slots, 3, 0)
        self.rx, self.tx = self.slots, self.slots + 128
        self.put(self.rx, 1 << 6 | 5)
        self.put(self.slots + 64, 2 << 6 | 2)
        self.put(self.tx, 3 << 6 | 5)
        self.put(self.rx + 32, self.worker >> 9, 0x9100, self.tx)
        self.put(self.tx + 32, self.client >> 9, 0xB180, self.rx)


class LocalReplyTests(TransferPages):
    def setUp(self):
        super().setUp()
        self.put(self.client + 0x158, 21)
        self.put(self.client + 0x124, self.tx)
        self.put(self.first + 0x100, 128, 11, 37, 0)
        self.put(self.source + 0x180, 128, 0, 0, 0)
        self.post = Receive.resolve(self.cpu, self.worker, 1, 2)

    def capture(self):
        return LocalReply.capture(self.cpu, self.post, self.prefix, 0x10000, 0x20000)

    def test_worker_fields_and_surrounding_client_memory(self):
        witness = self.capture()
        self.put(self.tx + 40, 0)
        self.put(self.rx + 40, 0)
        self.put(self.client + 0x158, 0)
        self.put(self.client + 0x118, self.tx)
        self.put(self.client + 28, 0x1780A28)
        self.put(self.source + 0x180, 128, 11, 37, 1)
        result = witness.complete(self.cpu)
        self.assertEqual((result["pointer"], result["value"], result["client"]), (11, 37, self.client))
        for offset in (0x188, 0x1A0, 4095):
            with self.subTest(offset=offset):
                address = self.source + offset
                saved = bytes(self.cpu.mem_read(address, 1))
                self.cpu.mem_write(address, b"\xff")
                with self.assertRaises(AssertionError):
                    witness.complete(self.cpu)
                self.cpu.mem_write(address, saved)

    def test_stale_client_and_reused_record(self):
        self.put(self.client + 0x124, self.rx)
        with self.assertRaises(AssertionError):
            self.capture()
        self.put(self.client + 0x124, self.tx)
        self.put(self.tx + 40, 127)
        with self.assertRaises(AssertionError):
            self.capture()


class SplitDestinationTests(TransferPages):
    def setUp(self):
        super().setUp()
        self.put(0x203B5B4C, self.client)
        self.cpu.reg_write(UC_ARM_REG_PC, 0x200B301C)
        self.put(self.first + 0x100, 1, 0x9200, 72, 0, 17, 0x9300, 512, 0)
        self.put(self.first + 0x130, 81, 0x9AE0, 2048, 0)
        self.cpu.mem_write(self.second, b"\xaa" * 4096)
        self.receiver = WaitingReceive(self.worker, self.rx, 0x9100, self.first,
                                       bytes(self.cpu.mem_read(self.first, 4096)))
        payload = bytes(range(256)) * 5 + bytes(range(48))
        self.sender = ClientSend(self.client, self.tx, 0xB180, self.source, bytes(4096), bytes(range(72)),
                                 0, 0, 0, {}, payload, path=b"example\0")
        self.cpu.mem_write(self.first + 0xAE0, payload[:1312])

    def capture(self):
        return SplitDestination.capture(self.cpu, self.receiver, self.sender, {self.prefix + 0x9000},
                                        self.prefix + 0xA000, UC_MEM_WRITE_UNMAPPED, 4, 0x10000, 0x20000)

    def test_payload_with_noncontiguous_backing_and_no_collateral_writes(self):
        witness = self.capture()
        self.cpu.mem_write(self.first + 0x200, self.sender.header)
        self.cpu.mem_write(self.first + 0x300, self.sender.path)
        self.cpu.mem_write(self.second, self.sender.request_data[1312:])
        self.put(self.first + 0x10C, 72)
        self.put(self.first + 0x11C, 8)
        self.put(self.first + 0x13C, 1328)
        self.put(self.rx + 36, 0x9140)
        self.put(self.tx + 36, 0xB1C0)
        result = witness.complete(self.cpu)
        self.assertEqual((result["first"], result["second"], result["physical"]), (1312, 16, self.second))
        for address in (self.first, self.first + 4095, self.second, self.second + 16, self.second + 4095):
            with self.subTest(address=address):
                saved = bytes(self.cpu.mem_read(address, 1))
                self.cpu.mem_write(address, bytes([saved[0] ^ 1]))
                with self.assertRaises(AssertionError):
                    witness.complete(self.cpu)
                self.cpu.mem_write(address, saved)

    def test_rejects_alias_read_only_destination_and_wrong_owner(self):
        for descriptor in (self.first | 0xFFE, self.source | 0xFFE, self.second | 0xAAE):
            self.put(self.table + 40, descriptor)
            with self.subTest(descriptor=descriptor), self.assertRaises(AssertionError):
                self.capture()
        self.put(self.table + 40, self.second | 0xFFE)
        self.put(0x203B5B4C, self.worker)
        with self.assertRaises(AssertionError):
            self.capture()


if __name__ == "__main__":
    unittest.main()
