"""Check the exploratory device contract independently of ARM call coverage."""

import struct
from types import SimpleNamespace
import unittest

from power_monitor import GPIO, MASK, SHUTDOWN, ChildGPIO, MonitorBoard


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.board = MonitorBoard(0x01000001)
        self.assertEqual(self.board.read(0x21230, 0x70, 4), 0x01000001)
        self.board.write(0x1DD68, 0x70, 4, MASK)

    def test_pending_flags_only_clear_when_acknowledged(self):
        self.board.write(0x1DDD0, 0x74, 4, MASK)
        self.board.status |= 0x101
        self.board.write(0x1DFE8, 0x74, 4, 0)
        self.assertEqual(self.board.read(0x1E040, 0x70, 4), 0x01000101)
        self.board.status |= 2
        with self.assertRaises(AssertionError):
            self.board.write(0x1DFF4, 0x70, 4, 0x103)
        self.board.write(0x1DFF4, 0x70, 4, 0x101)
        self.assertEqual(self.board.read(0x1E040, 0x70, 4), 0x01000002)
        self.board.write(0x1DFF4, 0x70, 4, 2)
        self.assertEqual(self.board.read(0x1E040, 0x70, 4), 0x01000000)
        self.board.write(0x1DDD0, 0x74, 4, MASK)
        self.assertEqual(self.board.enable, MASK)

    def test_reject_malformed_or_reordered_writes(self):
        for request in ((0x1DD68, 0x70, 4, MASK), (0x1DDD0, 0x70, 4, MASK),
                        (0x1DDD0, 0x74, 1, MASK), (0x1DDD0, 0x74, 4, 1),
                        (0x1DFE8, 0x74, 4, 0), (0x1DFF4, 0x70, 4, 1)):
            with self.subTest(request=request), self.assertRaises(AssertionError):
                self.board.write(*request)
        self.assertEqual(self.board.status, 0x01000000)
        self.assertIsNone(self.board.enable)

    def test_no_synthetic_wake_or_unordered_sampling(self):
        self.board.write(0x1DDD0, 0x74, 4, MASK)
        for request in ((0x21230, 0x70, 4), (0x1E040, 0x70, 4)):
            with self.assertRaises(AssertionError):
                self.board.read(*request)
        self.board.write(0x1DFE8, 0x74, 4, 0)
        with self.assertRaises(AssertionError):
            self.board.write(0x1DDD0, 0x74, 4, MASK)
        self.assertEqual(self.board.read(0x1E040, 0x70, 4), 0x01000000)


class ChildGPIOTests(unittest.TestCase):
    def test_read_write_readback(self):
        read = struct.pack("<III", 0xCE1, 0, 7)
        write = struct.pack("<HBBII", 0xBE1, 0, 7, 27, 0)
        for first in (0, 1, 27, 255):
            gpio = ChildGPIO(first)
            events = []
            for payload, value in ((read, first), (write, None), (read, 27)):
                gpio.transfer(SimpleNamespace(sender=SHUTDOWN, receiver=GPIO, payload=payload), events)
                reply = bytearray(515)
                if value is None:
                    gpio.access(0x10B1C, 1, events, store=27)
                else:
                    reply[259] = gpio.access(0x10AFC, 1, events)
                    self.assertEqual(reply[259], value)
                gpio.transfer(SimpleNamespace(sender=GPIO, receiver=SHUTDOWN, payload=reply), events)
            self.assertEqual(gpio.completed, 3)
            self.assertFalse(gpio.pending)
            self.assertEqual([row["sample"] for row in events], [first, first, 27, 27, 27, 27])

    def test_reject_unpaired_access_or_wrong_reply(self):
        gpio = ChildGPIO(9)
        with self.assertRaises(AssertionError):
            gpio.access(0x10AFC, 1, [])
        gpio.transfer(SimpleNamespace(sender=SHUTDOWN, receiver=GPIO, payload=struct.pack("<III", 0xCE1, 0, 7)), [])
        gpio.access(0x10AFC, 1, [])
        with self.assertRaises(AssertionError):
            gpio.transfer(SimpleNamespace(sender=GPIO, receiver=SHUTDOWN, payload=bytes(515)), [])
        self.assertTrue(gpio.pending)
        self.assertEqual(gpio.completed, 0)


if __name__ == "__main__":
    unittest.main()
