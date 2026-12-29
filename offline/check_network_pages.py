"""Synthetic memory controls for the partition 44 split reply descriptor."""

import struct
import unittest

from unicorn import UC_ARCH_ARM, UC_MEM_READ_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_PC

from network_message import NetworkMessage, SIZE

WORKER, CLIENT = 0x2250F000, 0x25E86000
SEND, RECEIVE = 0x2251DD40, 0x25E89140
SOURCE, PAYLOAD = 0x224D2000, 0x224D3000
FIRST, SECOND = 0x25E88000, 0x25E87000
ADDRESS = 0x1811AFF4


class SplitReply(unittest.TestCase):
    def put(self, address, *words):
        self.cpu.mem_write(address, struct.pack(f"<{len(words)}I", *words))

    def setUp(self):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for address in (0x10000, 0x11000, 0xA0004000, 0x203B5000, WORKER, CLIENT,
                        SEND & ~4095, RECEIVE & ~4095, SOURCE, PAYLOAD, FIRST, SECOND):
            self.cpu.mem_map(address, 4096)
        self.put(0xA0004000 + 0x1E0 * 4, 0x10001)
        self.put(0xA0004000 + 0x181 * 4, 0x11001)
        self.put(0x10000 + 0x40 * 4, SOURCE | 0xFFE, PAYLOAD | 0xFFE)
        self.put(0x11000 + 0x1A * 4, FIRST | 0xFFE, SECOND | 0xFFE)
        self.put(0x203B5B4C, WORKER)
        self.put(WORKER + 0x118, SEND | 1)
        self.put(SEND + 32, WORKER >> 9, 0x40DFC, RECEIVE)
        self.put(RECEIVE + 32, CLIENT >> 9, 0x11AFF4, SEND)
        self.put(SOURCE + 0xDFC, 145, 0x41228, SIZE, 0)
        self.put(FIRST + 0xFF4, 145, 0x11B040, SIZE)
        self.put(SECOND, 0)
        self.payload = bytes(i % 251 for i in range(SIZE))
        self.cpu.mem_write(PAYLOAD + 0x228, self.payload)
        self.cpu.reg_write(UC_ARM_REG_PC, 0x200B3018)

    def capture(self):
        return NetworkMessage.capture(self.cpu, WORKER, {WORKER: 2, CLIENT: 44}, 0x22000000, 0x26000000,
                                      66, {(CLIENT, 397): 0x2637E3C0}, 0x1E000000, ADDRESS)

    def test_reject_wrong_owner_link_page_and_pending_count(self):
        for address, bad in ((RECEIVE + 32, WORKER >> 9), (RECEIVE + 40, 0),
                             (0x11000 + 0x1B * 4, FIRST | 0xFFE), (SECOND, 1)):
            with self.subTest(address=address):
                saved = bytes(self.cpu.mem_read(address, 4))
                self.put(address, bad)
                with self.assertRaises(AssertionError):
                    self.capture()
                self.cpu.mem_write(address, saved)

    def test_reply_order_cursors_and_both_page_boundaries(self):
        with self.assertRaises(AssertionError):
            self.capture().map_fault(self.cpu, ADDRESS + 12, UC_MEM_READ_UNMAPPED, 4)
        witness = self.capture()
        for pc, address, page in ((0x200B3018, ADDRESS, FIRST), (0x200B3034, ADDRESS + 12, SECOND),
                                  (0x200A38A0, 0x1E040DFC, SOURCE), (0x200B2FE8, 0x1E041228, PAYLOAD)):
            self.cpu.reg_write(UC_ARM_REG_PC, pc)
            self.assertEqual(witness.map_fault(self.cpu, address, UC_MEM_READ_UNMAPPED, 4), page)
        self.put(SEND + 36, 0x40E0C, 0)
        self.put(RECEIVE + 36, 0x11B004, 0)
        self.put(CLIENT + 0x118, RECEIVE)
        self.put(SECOND, SIZE)
        self.cpu.mem_write(SECOND + 0x40, self.payload)
        self.assertEqual(witness.complete(self.cpu)["pages"], 4)
        for address in (RECEIVE + 36, FIRST + 0xFF3, SECOND, SECOND + 0x40 + SIZE):
            with self.subTest(address=address):
                saved = bytes(self.cpu.mem_read(address, 1))
                self.cpu.mem_write(address, bytes([saved[0] ^ 1]))
                with self.assertRaises(AssertionError):
                    witness.complete(self.cpu)
                self.cpu.mem_write(address, saved)


if __name__ == "__main__":
    unittest.main()
