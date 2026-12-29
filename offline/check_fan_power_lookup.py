"""Synthetic kernel memory for the two scheduled HEALTH power service callers."""

import unittest
import check_split_lookup
from runtime_lookup import RuntimeLookup


class PowerLookup(unittest.TestCase):
    put = check_split_lookup.SplitLookup.put

    def setUp(self):
        check_split_lookup.SplitLookup.setUp(self)
        self.cpu.mem_map(0x20009000, 4096)
        self.cpu.mem_map(0x30000, 0x19000)
        self.put(0x20009C00, 0x30000)
        self.entry = 0x30000 + 241 * 100

    def client(self, task):
        self.task = task
        self.cpu.mem_map(task, 4096)
        check_split_lookup.SplitLookup.prepare(self, 0x200)
        packet = b"procure name=pwrmgr_api\0"
        self.put(0x14208, len(packet))
        self.cpu.mem_write(0x14200 + 92, packet)
        self.guest.mem_write(0x4000, bytes(self.cpu.mem_read(0x14000, 4096)))

    def register(self):
        self.cpu.mem_write(self.entry, b"pwrmgr_api\0")
        self.put(self.entry + 88, 0x16000)
        self.put(0x16000, 131, 0x17000)
        self.put(0x17000, 2)
        self.put(0x17010, 0x18000)
        self.put(0x18000, 255 << 6 | 2)
        self.put(0x18010, 0x17000)

    def capture(self):
        return RuntimeLookup.capture(self.cpu, self.guest, self.task, 0, self.local, 0x14000,
                                     8, "health.elf", observe_cold_absence=True, late_services=True)

    def reply(self, target=0x17000):
        self.put(0x13100, 65)
        self.put(0x13110, 0x13000)
        self.put(0x13120, target)
        self.put(0x14210, 0, 0, 1024, 1)
        self.put(0x14200 + 248, 130, 1, 0, 1)
        self.put(self.request + 36, self.nested + 16)

    def test_absent_or_queue_only(self):
        self.client(0x229EE000)
        self.cpu.mem_write(self.entry, b"pwrmgr_api_queue\0")
        lookup = self.capture()
        self.put(0x14210, 0, 138, 1024, 1)
        self.put(self.request + 36, self.local + 32)
        result = lookup.complete(self.cpu, self.task, self.request, 8)
        self.assertEqual(result["response_word"], 138)
        self.assertNotIn("handle", result)

    def test_reference_belongs_to_client(self):
        for task in (0x229EE000, 0x22A28000):
            with self.subTest(task=task):
                self.client(task)
                self.register()
                lookup = self.capture()
                self.reply()
                result = lookup.complete(self.cpu, task, self.request, 8)
                self.assertEqual((result["handle"], result["target"], result["reference"]), (1, 0x17000, 0x13100))

    def test_nonreciprocal_or_duplicate(self):
        self.client(0x229EE000)
        self.register()
        self.put(0x18010, 0x18000)
        with self.assertRaises(AssertionError):
            self.capture()
        self.register()
        self.cpu.mem_write(self.entry + 100, b"pwrmgr_api\0")
        with self.assertRaises(AssertionError):
            self.capture()

    def test_server_side_is_wrong_target(self):
        self.client(0x229EE000)
        self.register()
        lookup = self.capture()
        self.reply(0x18000)
        with self.assertRaises(AssertionError):
            lookup.complete(self.cpu, self.task, self.request, 8)


if __name__ == "__main__":
    unittest.main()
