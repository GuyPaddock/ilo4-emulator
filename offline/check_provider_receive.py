"""Check request identity across task changes and reject stale or broken queue links."""

import gzip
import json
from pathlib import Path
import struct
import unittest

from unicorn import UC_ARCH_ARM, UC_MEM_READ_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from provider_receive import EventOffer, Receive, observe_result, owned_requests, waiting_receive
from check_provider_receive_trace import check_receives, last_posts


class PostedReceiveTests(unittest.TestCase):
    task, other = 0x11000, 0x12000
    namespace, inline, directory, leaf = 0x13000, 0x14000, 0x15000, 0x16000
    server, request = inline + 64, leaf + 64

    def put(self, address, *words):
        self.cpu.mem_write(address, struct.pack(f"<{len(words)}I", *words))

    def setUp(self):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x10000, 0x8000)
        self.put(self.task + 0x78, self.namespace)
        self.put(self.namespace + 0x38, 8, self.inline, 4, self.directory)
        self.put(self.directory, self.leaf)
        self.put(self.server, 2 << 6 | 2)
        self.put(self.server + 12, self.request)
        for handle, address, owner in [(1, self.inline, self.task), (5, self.leaf, self.other),
                                       (6, self.request, self.task), (7, self.leaf + 128, self.task)]:
            self.put(address, handle << 6 | 5)
            self.put(address + 32, owner >> 9)
        self.put(self.request + 40, 127)
        self.put(self.request + 60, self.server + 12)
        self.post = Receive.resolve(self.cpu, self.task, 6, 2)

    def test_one_live_receive_among_three_owned_requests(self):
        self.put(self.task + 0x158, 21)
        self.put(self.task + 0x124, self.inline)
        tracked = {(self.task, 6): self.post}
        wait = waiting_receive(self.cpu, tracked, self.task, self.other)
        self.assertEqual(wait["handles"], [1, 6, 7])
        for field, value in [(self.task + 0x124, self.request), (self.task + 0x118, self.inline),
                             (self.task + 0x158, 0), (self.leaf + 128 + 40, self.inline),
                             (self.leaf + 128 + 60, self.server + 12)]:
            original = bytes(self.cpu.mem_read(field, 4))
            self.put(field, value)
            with self.subTest(field=field), self.assertRaises(AssertionError):
                waiting_receive(self.cpu, tracked, self.task, self.other)
            self.cpu.mem_write(field, original)

    def test_queue_is_distinct_from_ownership(self):
        self.assertEqual(owned_requests(self.cpu, self.task),
                         {1: self.inline, 6: self.request, 7: self.leaf + 128})
        self.post.queued(self.cpu)
        self.put(self.leaf + 128 + 40, 127)
        with self.assertRaises(AssertionError):
            Receive.resolve(self.cpu, self.task, 7, 2).queued(self.cpu)

    def test_recheck_live_object_and_reciprocal_links(self):
        for address, value in [(self.request, 5), (self.server, 2), (self.server + 12, self.leaf),
                               (self.request + 32, self.other >> 9), (self.request + 40, self.leaf),
                               (self.request + 60, self.server + 16)]:
            with self.subTest(address=address):
                original = bytes(self.cpu.mem_read(address, 4))
                self.put(address, value)
                with self.assertRaises(AssertionError):
                    self.post.queued(self.cpu)
                self.cpu.mem_write(address, original)

    def test_slot_rebinding_with_identical_contents(self):
        new_leaf = self.leaf + 4096
        self.cpu.mem_write(new_leaf, bytes(self.cpu.mem_read(self.leaf, 4096)))
        self.put(self.directory, new_leaf)
        self.put(self.server + 12, new_leaf + 64)
        with self.assertRaises(AssertionError):
            self.post.queued(self.cpu)

    def test_superseded_post_is_not_retained_as_a_second_waiter(self):
        for op, handle, result in [(64, 6, 0), (66, 6, 0), (63, 1, 6)]:
            posts = {}
            observe_result(self.cpu, posts, self.task, 59, 6, 2)
            observe_result(self.cpu, posts, self.task, 59, 6, 2)
            observe_result(self.cpu, posts, self.other, 66, 6, 0)
            self.assertEqual(posts, {(self.task, 6): self.post})
            observe_result(self.cpu, posts, self.task, op, handle, result)
            self.assertEqual(posts, {})

    def test_dispatch_ownership_repost_and_retirement(self):
        def selected(task):
            return dict(event="partition resumed with verified initial mapping", task=task)

        def response(operation, handle=6, output=2, status=0):
            return dict(event="initial task supervisor reply", partition=25, operation=operation,
                        handle=handle, r3=output, status=status)

        rows = [selected(self.task), response(59), selected(self.other), response(66),
                selected(self.task), response(59, output=3), response(66, status=8)]
        self.assertEqual(last_posts(rows, self.task), {6: 3})
        for retire in [response(66), response(64), response(63, handle=1, output=6)]:
            self.assertEqual(last_posts(rows + [retire], self.task), {})


class OfferTests(unittest.TestCase):
    client, server, tx, rx = 0x10000, 0x11000, 0x14000, 0x15000
    retained, offered, acquired = 0x14040, 0x14080, 0x150C0
    source, target = 0x18100, 0x19200
    data = bytes(range(40))

    def put(self, address, *values):
        self.cpu.mem_write(address, struct.pack(f"<{len(values)}I", *values))

    def setUp(self):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x10000, 0x10000)
        self.cpu.mem_map(0xA0004000, 4096)
        self.put(0xA0004080, 0x16001)
        self.put(0xA0004100, 0x17001)
        self.put(0x16010, 0x18FFE)
        self.put(0x1701C, 0x19FFE)
        for task, ns, table in [(self.client, 0x12000, self.tx), (self.server, 0x13000, self.rx)]:
            self.put(task + 0x78, ns)
            self.put(ns + 0x38, 4, table, 4, 0)
            self.put(table, 1 << 6 | 5)
        self.put(self.tx + 32, self.client >> 9, 0x4100, self.rx)
        self.put(self.rx + 32, self.server >> 9, 0x7200, self.tx)
        self.put(self.rx + 64, 2 << 6 | 2)
        self.put(self.offered, 3 << 6 | 2)
        self.put(self.retained, 2 << 6 | 2)
        self.put(self.retained + 16, self.offered)
        self.put(self.offered + 16, self.retained)
        self.put(self.acquired, 4 << 6)
        self.put(self.source, 1, 0x4400, 40, 0, 66, 3, 0, 0, 128, 0, 0, 0)
        self.put(self.target, 1, 0x7500, 40, 0, 4, 0x7600, 22, 0)
        self.cpu.mem_write(0x18400, self.data)
        for reg, value in [(UC_ARM_REG_R6, self.rx), (UC_ARM_REG_R7, self.tx),
                           (UC_ARM_REG_R9, 0x2004100), (UC_ARM_REG_R10, 0x4007200)]:
            self.cpu.reg_write(reg, value)
        self.post = Receive.resolve(self.cpu, self.server, 1, 2)

    def capture(self):
        return EventOffer.capture(self.cpu, self.client, {(self.server, 1): self.post}, 0x2000000,
                                  0x4007200, UC_MEM_READ_UNMAPPED, 4, 0x10000, 0x20000)

    def complete(self):
        self.put(self.tx + 36, 0x4120)
        self.put(self.rx + 36, 0x7220)
        self.put(self.offered, 3 << 6)
        self.put(self.acquired, 4 << 6 | 2)
        self.put(self.retained + 16, self.acquired)
        self.put(self.acquired + 16, self.retained)
        self.put(self.source + 28, 1)
        self.put(self.target + 12, 40, 2, 4, 0, 1, 4, 0x7600, 22, 0)
        self.cpu.mem_write(0x19500, self.data)

    def test_both_pages_cursors_pair_and_endpoint_ownership(self):
        offer = self.capture()
        self.complete()
        self.assertEqual(offer.complete(self.cpu)["acquired"], 4)
        for address, value in [(0x18FFC, 1), (0x19504, 0), (0x19FFC, 1), (self.tx + 40, 0),
                               (self.rx + 36, 0x8220), (self.tx + 36, 0x3120), (self.retained + 16, self.offered),
                               (self.acquired + 16, 0), (self.offered, 3 << 6 | 2), (self.target + 20, 3)]:
            original = bytes(self.cpu.mem_read(address, 4))
            self.put(address, value)
            with self.subTest(address=address), self.assertRaises(AssertionError):
                offer.complete(self.cpu)
            self.cpu.mem_write(address, original)

    def test_receiver_slot_must_have_been_free_before_transfer(self):
        self.put(self.acquired, 4 << 6 | 2)
        offer = self.capture()
        self.complete()
        with self.assertRaises(AssertionError):
            offer.complete(self.cpu)


class TraceTests(unittest.TestCase):
    def test_dispatch_and_response_mutations(self):
        def load(name):
            source = Path(__file__).resolve().parents[1] / "evidence" / "lifecycle"
            with gzip.open(source / f"health-provider-{name}.ndjson.gz") as data:
                return list(map(json.loads, data))

        prefix = load("tasks")[:-1] + load("i2c")
        rows = load("receive")
        check_receives(prefix, rows)
        for event, field in [("provider wait after earlier receive", "task"),
                             ("log sender ready behind peer", "selected"), ("nested event reply", "peer"),
                             ("log sender paired again", "request"), ("client bound to queued provider receive", "server"),
                             ("provider endpoint queued at HEALTH deadline", "request"),
                             ("provider event with endpoint transferred", "rx")]:
            index = next(i for i, r in enumerate(rows) if r["event"] == event)
            changed = rows.copy()
            changed[index] = dict(rows[index], **{field: 0})
            with self.subTest(event=event, field=field), self.assertRaises(AssertionError):
                check_receives(prefix, changed)


if __name__ == "__main__":
    unittest.main()
