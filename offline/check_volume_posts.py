"""Exercise receive ownership on isolated kernel pages without running a scheduler."""

import struct
import unittest

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc

from provider_receive import Receive
from volume_posts import PROVIDER, SERVICE, WAIT, observe_wait


class ReceiveWait(unittest.TestCase):
    """Keep the chosen next task fixed while changing the two receive records."""

    selected = 0x240B1000
    namespace = 0x1000
    table = 0x2000
    endpoint = table + (SERVICE - 1) * 64
    peer = 0xA000
    companion = table + 64
    records = (table + 183 * 64, table + 184 * 64)
    clients = (0x234B9000, 0x2384A000)
    requests = (0xB000, 0xB040)

    def write(self, address: int, value: int) -> None:
        """Set a word in the synthetic kernel fixture."""
        self.cpu.mem_write(address, struct.pack("<I", value))

    def setUp(self) -> None:
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(self.namespace, 0xC000)
        for page in (PROVIDER, self.selected, *self.clients, 0x203B5000):
            self.cpu.mem_map(page, 4096)
        self.cpu.mem_write(self.namespace + 0x38, struct.pack("<4I", 300, self.table, 300, 0))
        self.write(PROVIDER + 0x78, self.namespace)
        self.write(PROVIDER + 0x124, self.companion)
        self.write(PROVIDER + 0x158, 21)
        self.write(self.companion, 2 << 6 | 5)
        self.write(self.companion + 32, PROVIDER >> 9)
        self.write(0x203B5B4C, self.selected)
        self.write(self.peer, 11 << 6 | 2)
        self.write(self.peer + 16, self.endpoint)
        self.write(self.endpoint, SERVICE << 6 | 2)
        self.write(self.endpoint + 16, self.peer)
        self.posts = {}
        for i, record in enumerate(self.records):
            handle = 184 + i
            self.write(record, handle << 6 | 5)
            self.write(record + 32, PROVIDER >> 9)
            self.posts[PROVIDER, handle] = Receive.resolve(self.cpu, PROVIDER, handle, SERVICE)
            tx, client = self.requests[i], self.clients[i]
            self.write(tx, 3 << 6 | 5)
            self.write(tx + 32, client >> 9)
            self.write(tx + 40, record)
            self.write(client + 0x158, 21)
            self.write(client + 0x124, tx)
            self.write(record + 40, tx)

    def queue(self, index: int) -> None:
        """Make one receive the only request in its endpoint tree."""
        record = self.records[index]
        self.write(record + 40, 127)
        self.write(self.endpoint + 12, record)
        self.write(record + 60, self.endpoint + 12)

    def observe(self) -> dict:
        """Check the records without altering the guest's object table."""
        before = self.cpu.mem_read(self.namespace, 0xC000)
        report = observe_wait(self.cpu, self.posts, self.selected)
        self.assertEqual(self.cpu.mem_read(self.namespace, 0xC000), before)
        return report

    def test_both_posts_paired(self) -> None:
        expected = [[184 + i, self.records[i], self.requests[i], self.clients[i]] for i in (0, 1)]
        self.assertEqual(self.observe(), dict(event=WAIT, task=PROVIDER, selected=self.selected,
                                             endpoint=self.endpoint, peer=self.peer,
                                             companion=self.companion, records=expected, queue=[]))

    def test_first_queued(self) -> None:
        self.queue(0)
        self.assertEqual(self.observe()["records"], [[184, self.records[0], None, None],
                                                     [185, self.records[1], self.requests[1], self.clients[1]]])

    def test_second_queued(self) -> None:
        self.queue(1)
        self.assertEqual(self.observe()["queue"], [self.records[1]])
        self.assertEqual(self.observe()["records"][0], [184, self.records[0], self.requests[0], self.clients[0]])

    def test_both_queued(self) -> None:
        self.queue(0)
        first, second = self.records
        self.write(self.endpoint + 12, first | 1)
        self.write(first + 52, second + 52)
        self.write(second + 60, first + 52)
        self.write(second + 40, 127)
        self.assertEqual(self.observe()["queue"], [first, second])
        self.write(second + 56, first + 52)
        with self.assertRaises(AssertionError):
            self.observe()

    def test_reject_inconsistent_links_and_owners(self) -> None:
        self.queue(1)
        for address, value in (
            (self.requests[0] + 40, self.records[1]), (self.requests[0] + 32, PROVIDER >> 9),
            (self.clients[0] + 0x124, self.requests[1]), (self.clients[0] + 0x158, 0),
            (self.endpoint + 12, 0), (self.records[1] + 60, self.peer + 12),
            (self.records[1] + 32, self.selected >> 9), (self.peer + 16, self.peer),
            (PROVIDER + 0x124, self.records[0]), (PROVIDER + 0x118, self.companion),
            (0x203B5B4C, PROVIDER), (self.endpoint, SERVICE << 6 | 9),
        ):
            with self.subTest(address=hex(address)):
                original = bytes(self.cpu.mem_read(address, 4))
                self.write(address, value)
                with self.assertRaises(AssertionError):
                    self.observe()
                self.cpu.mem_write(address, original)

    def test_forgotten_receive(self) -> None:
        del self.posts[PROVIDER, 185]
        with self.assertRaises(AssertionError):
            self.observe()


if __name__ == "__main__":
    unittest.main()
