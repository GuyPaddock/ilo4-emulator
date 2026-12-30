"""Test the retry observer against synthetic tables with recorded request identities."""

import struct
import unittest

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc

import check_volume_timeout as timeout
from check_volume_interface import load_rows, matching, single
from volume_retry import sample_queue


class PendingPair(unittest.TestCase):
    """Model only the two client links, the object directory and the worker timer."""

    @classmethod
    def setUpClass(cls) -> None:
        smif = load_rows(timeout.SMIF)[-1]["events"]
        cls.pair = matching(smif, "native single-page service copy", length=1116, reply=0)[-1]
        cls.rtc = single(load_rows(timeout.EXPECTED), "RTC worker queued before idle")
        cls.events = [cls.pair, cls.rtc]

    def put(self, address: int, value: int) -> None:
        """Store one synthetic word.

        Args:
            address: Mapped byte address.
            value: Unsigned kernel field.
        """
        self.cpu.mem_write(address, struct.pack("<I", value))

    def setUp(self) -> None:
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.worker, self.client = self.pair["worker"], self.pair["task"]
        self.clock, self.queued = self.rtc["task"], self.rtc["request"]
        self.tx, self.rx = self.pair["tx"], self.pair["rx"]
        self.tasks = {self.worker: 9, self.client: 25, self.clock: 4}
        server, endpoint = self.rtc["server"], self.rtc["endpoint"]
        self.cpu.mem_map(0x1000, 0x20000)
        pages = (self.worker, self.client, self.clock, self.queued, self.tx, self.rx,
                 server, endpoint, 0x20009C00, 0x200EF3DC)
        for page in {address & ~4095 for address in pages}:
            self.cpu.mem_map(page, 4096)
        self.put(self.worker + 0x78, 0x1000)
        self.put(self.clock + 0x78, 0x2000)
        self.cpu.mem_write(0x1038, struct.pack("<4I", 197, 0x3000, 133, 0x6000))
        self.put(0x6000, server - 63 * 64)
        self.cpu.mem_write(0x2038, struct.pack("<4I", 94, 0x7000 - 93 * 64, 94, 0))
        self.put(0x7000, 94 << 6 | 1)
        self.put(0x7020, endpoint)
        self.put(endpoint, 2)
        self.put(endpoint + 16, server)
        self.put(server, 197 << 6 | 2)
        self.put(server + 16, endpoint)
        self.put(0x20009C00, 0x8000)
        self.cpu.mem_write(0x8000, b"I2CService\0")
        self.put(0x8058, 0x7300)
        self.put(0x7300, 3)
        self.put(0x7304, endpoint)
        self.put(self.clock + 0xC4, 0x7400)
        self.put(self.clock + 0xC8, 14)
        self.cpu.mem_write(0x7400, b"Realtime Clock")
        self.timer = 0x3000 + 46 * 64
        self.put(self.timer, 47 << 6 | 7)
        self.put(self.timer + 12, 0x5000)
        self.put(self.timer + 32, 500)
        self.put(self.timer + 36, 37)
        self.put(0x200EF3DC, 100)
        self.put(0x200EF3E0, 89)
        for task, pending in ((self.worker, 0x5000), (self.client, self.tx), (self.clock, self.queued)):
            self.put(task + 0x124, pending)
            self.put(task + 0x158, 21)
        self.put(self.tx + 32, self.client >> 9)
        self.put(self.rx + 40, self.tx)
        self.put(self.tx + 40, self.rx)
        self.put(server + 12, self.queued)
        self.put(self.queued + 32, self.clock >> 9)
        self.put(self.queued + 40, 127)
        self.put(self.clock + 0x90, 127)
        self.put(self.queued + 60, server + 12)

    def test_clock_waits_behind_eeprom(self) -> None:
        result = sample_queue(self.cpu, self.tasks, self.events, "initial")
        self.assertEqual((result["tx"], result["rx"], result["client"]), (self.tx, self.rx, self.client))
        self.assertEqual((result["queued"], result["waiting"]), (self.queued, self.clock))
        self.assertEqual((result["timer"], result["deadline"], result["now"]), (self.timer, (500 << 32) + 37, (100 << 32) + 89))

    def test_stale_pair_and_changed_queue_are_rejected(self) -> None:
        for field in (self.client + 0x124, self.tx + 32, self.tx + 40, self.rx + 40,
                      self.queued + 60, self.queued + 32, self.clock + 0x124, 0x7304):
            with self.subTest(field=field):
                saved = bytes(self.cpu.mem_read(field, 4))
                self.put(field, 0)
                with self.assertRaises(AssertionError):
                    sample_queue(self.cpu, self.tasks, self.events, "rearm")
                self.cpu.mem_write(field, saved)

    def test_detached_or_expired_timer_is_rejected(self) -> None:
        for field in (self.worker + 0x124, self.timer + 12, self.worker + 0x158, self.timer + 32):
            with self.subTest(field=field):
                saved = bytes(self.cpu.mem_read(field, 4))
                self.put(field, 0)
                with self.assertRaises(AssertionError):
                    sample_queue(self.cpu, self.tasks, self.events, "rearm")
                self.cpu.mem_write(field, saved)


if __name__ == "__main__":
    unittest.main()
