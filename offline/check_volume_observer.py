"""Exercise the directory and GPIO observers on isolated simulated pages."""

import os
import struct
import unittest
from unittest.mock import patch

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc

from volume_discovery import backlog, indexed_input, sample


class DiscoveryObserver(unittest.TestCase):
    """Represent a small service directory and the two pending GPIO clients."""

    def word(self, address: int, value: int) -> None:
        """Write one fixture field.

        Args:
            address: Location in the synthetic image.
            value: Unsigned word to set.
        """
        self.cpu.mem_write(address, struct.pack("<I", value))

    def setUp(self) -> None:
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x1000, 0x20000)
        self.tasks = {0x24BFE000: 34, 0x240A0000: 25, 0x22601000: 5, 0x23240000: 14}
        for page in (0x20009000, 0x200EF000, *self.tasks):
            self.cpu.mem_map(page, 4096)
        self.word(0x20009C00, 0x8000)
        self.word(0x200EF3DC, 99)
        self.word(0x200EF3E0, 17)
        self.word(0x1010, 0x2000)
        self.word(0x2010, 0x1000)
        self.word(0x200C, 0x3000)
        self.word(0x3034, 0x3134)
        for node, client, priority, parent in ((0x3000, 0x24BFE000, 127, 0x200C),
                                                (0x3100, 0x240A0000, 190, 0x3034)):
            self.word(node + 32, client >> 9)
            self.word(node + 40, priority)
            self.word(node + 60, parent)
            self.word(client + 0x90, priority)
            self.word(client + 0x124, node)
            self.word(client + 0x158, 21)
        self.word(0x4020, 0x22601000 >> 9)
        self.word(0x5020, 0x23240000 >> 9)
        self.word(0x4028, 0x5000)
        self.word(0x5028, 0x4000)
        self.word(0x22601124, 0x4000)

    def test_exact_name_and_last_slot(self) -> None:
        self.cpu.mem_write(0x8000, b"pwrmgr_api_queue\0")
        self.cpu.mem_write(0x8064, b"prefixiLOService\0")
        slot = 0x8000 + 1023 * 100
        self.cpu.mem_write(slot, b"hostService\0")
        self.word(slot + 88, 0x6000)
        self.word(0x6000, 131)
        self.word(0x6004, 0x1000)
        before = bytes(self.cpu.mem_read(0x1000, 0x20000))
        result = sample(self.cpu, "seven")
        self.assertEqual(result["now"], (99 << 32) + 17)
        self.assertEqual(result["services"]["hostService"],
                         dict(slot=1023, record=0x6000, kind=131, endpoint=0x1000, peer=0x2000))
        self.assertIsNone(result["services"]["pwrmgr_api"])
        self.assertIsNone(result["services"]["iLOService"])
        self.assertEqual(before, self.cpu.mem_read(0x1000, 0x20000))
        self.cpu.mem_write(0x8000, b"hostService\0")
        with self.assertRaises(AssertionError):
            sample(self.cpu, "six")

    def test_pair_is_separate_from_queued_senders(self) -> None:
        result = backlog(self.cpu, self.tasks, 0x1000, 0x2000, 0x3000, 0x5000)
        self.assertEqual(result["clients"], [[25, 0x240A0000, 0x3100], [34, 0x24BFE000, 0x3000]])
        self.assertEqual((result["tx"], result["rx"]), (0x4000, 0x5000))
        for address in (0x1010, 0x2010, 0x313C, 0x4020, 0x4028, 0x5020, 0x22601124):
            with self.subTest(address=address):
                saved = bytes(self.cpu.mem_read(address, 4))
                self.word(address, 0)
                with self.assertRaises(AssertionError):
                    backlog(self.cpu, self.tasks, 0x1000, 0x2000, 0x3000, 0x5000)
                self.cpu.mem_write(address, saved)

    def test_indexed_input_requires_explicit_selection(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(indexed_input())
            os.environ["REPLAY_VOLUME_GPIO"] = "indexed"
            self.assertTrue(indexed_input())
            os.environ["REPLAY_VOLUME_GPIO"] = "unknown"
            with self.assertRaises(AssertionError):
                indexed_input()


if __name__ == "__main__":
    unittest.main()
