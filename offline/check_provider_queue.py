"""Exercise held log requests separately from the application dispatch loop."""

from types import SimpleNamespace
import unittest

import check_provider_receive as fixtures
from provider_queue import LogReply, backlog, refresh_listener, shared_binding, filesystem_waiters
from xeplat_receive import PlatformReceive
from check_provider_queue_trace import captured, check_queue


class LogReplyTests(unittest.TestCase):
    def setUp(self):
        # Reverse the fixture roles. The sender here is the service replying.
        m = self.m = fixtures.OfferTests()
        m.setUp()
        m.put(m.server + 0x124, m.rx)
        m.put(m.server + 0x118, m.rx)
        m.put(m.source, 145, 0x4400, 4, 0)
        m.put(m.target, 145, 0xA041, 2120, 0)
        m.put(0x17028, 0x1BFFE)

    def capture(self):
        m = self.m
        return LogReply.capture(m.cpu, m.client, m.server, m.tx, m.rx, 0x2000000, 0x10000, 0x20000)

    def test_count_release_and_separate_output_page(self):
        m = self.m
        reply = self.capture()
        m.put(m.tx + 40, 0)
        m.put(m.rx + 40, 0)
        m.put(m.target + 12, 4)
        m.cpu.mem_write(0x1B041, m.data[:4])
        self.assertEqual(reply.complete(m.cpu, 4)["task"], m.server)
        with self.assertRaises(AssertionError):
            reply.complete(m.cpu, 3)
        for field in (m.tx + 40, m.rx + 40, m.server + 0x118, m.server + 0x158,
                      m.target + 12, 0x1B041, 0x1B045, m.target + 16):
            original = bytes(m.cpu.mem_read(field, 1))
            m.cpu.mem_write(field, bytes([original[0] ^ 1]))
            with self.subTest(field=field), self.assertRaises(AssertionError):
                reply.complete(m.cpu, 4)
            m.cpu.mem_write(field, original)

    def test_identity_capacity_and_translation(self):
        m = self.m
        for field, wrong in ((m.tx + 32, m.server >> 9), (m.rx + 40, 0), (m.server + 0x118, m.tx),
                             (m.source + 8, 5), (m.target + 4, 0x7200), (m.target + 8, 4),
                             (0x17028, 0x18FFE), (0x17028, 0x1BFF2), (0x17028, 0x20FFE)):
            original = bytes(m.cpu.mem_read(field, 4))
            m.put(field, wrong)
            with self.subTest(field=field, wrong=wrong), self.assertRaises(AssertionError):
                self.capture()
            m.cpu.mem_write(field, original)


class BacklogTests(unittest.TestCase):
    def setUp(self):
        m = self.m = fixtures.PostedReceiveTests()
        m.setUp()
        self.client, self.waiter = m.other, 0x17000
        self.first, self.second = m.leaf, m.leaf + 128
        self.clients = SimpleNamespace(
            bindings={(t, 9): dict(name="iLOEvents", task=t, server=m.server,
                                    worker=m.task, receive=m.request) for t in (self.client, self.waiter)},
            post={m.task: m.post}, routes={self.client: m.request, self.waiter: m.request},
            pending={self.client: self.first, self.waiter: self.second})
        for task, request in self.clients.pending.items():
            m.put(task + 0x124, request)
            m.put(task + 0x158, 21)
            m.put(task + 0x90, 127)
            m.put(request + 32, task >> 9)
        m.put(m.request + 40, self.first)
        m.put(self.first + 40, m.request)
        m.put(m.server + 12, self.second)
        m.put(self.second + 40, 127)
        m.put(self.second + 60, m.server + 12)

    def sample(self):
        return backlog(self.m.cpu, self.clients, {self.client, self.waiter, self.m.task})

    def test_paired_queued_and_empty(self):
        m = self.m
        self.assertEqual(self.sample()["client"], self.client)
        self.assertEqual(self.sample()["waiting"], 1)
        del self.clients.pending[self.waiter]
        del self.clients.routes[self.waiter]
        with self.assertRaises(AssertionError):
            self.sample()
        m.put(m.server + 12, 0)
        self.assertEqual(self.sample()["waiting"], 0)
        m.put(m.request + 40, 127)
        m.put(m.server + 12, m.request)
        with self.assertRaises(AssertionError):
            self.sample()
        self.clients.pending.clear()
        self.clients.routes.clear()
        self.assertEqual(self.sample()["client"], 0)

    def test_wrong_request_for_paired_or_waiting_task(self):
        for client in (self.client, self.waiter):
            original = self.clients.pending[client]
            self.clients.pending[client] = self.m.inline
            with self.subTest(client=client), self.assertRaises(AssertionError):
                self.sample()
            self.clients.pending[client] = original


    def test_same_sender_reuses_request_for_another_service(self):
        m = self.m
        m.put(m.server + 12, 0)
        self.clients.routes[self.waiter] = m.inline
        self.assertEqual(self.sample()["waiting"], 0)
        self.clients.routes[self.waiter] = m.request
        with self.assertRaises(AssertionError):
            self.sample()

    def test_shared_reference_requires_the_same_namespace_and_endpoint(self):
        m = self.m
        endpoint = m.inline + 128
        m.put(m.inline, 1 << 6 | 1)
        m.put(m.inline + 16, m.namespace)
        m.put(m.inline + 32, endpoint)
        m.put(endpoint + 16, m.server)
        m.put(m.server + 16, endpoint)
        row = dict(task=m.task, handle=1, endpoint=endpoint, server=m.server)
        clients = SimpleNamespace(bindings={(m.task, 1): row})
        m.put(self.client + 0x78, m.namespace)
        result = shared_binding(m.cpu, clients, self.client, 1)
        self.assertEqual(result["original_task"], m.task)
        self.assertEqual(result["task"], self.client)
        m.put(m.task + 0x78, m.namespace + 128)
        self.assertIsNone(shared_binding(m.cpu, clients, self.client, 1))
        m.put(m.task + 0x78, m.namespace)
        m.put(m.inline + 32, m.server)
        self.assertIsNone(shared_binding(m.cpu, clients, self.client, 1))

    def test_filesystem_queue_rechecks_latest_descriptor_and_entire_page(self):
        m = self.m
        endpoint = m.inline + 128
        m.put(endpoint + 16, m.server)
        m.put(m.server + 16, endpoint)
        m.put(self.second + 36, 0x200)
        m.cpu.mem_map(0x18000, 4096)
        sends = [SimpleNamespace(task=self.client, request=self.first),
                 SimpleNamespace(task=self.waiter, request=self.second, descriptor=0x100),
                 SimpleNamespace(task=self.waiter, request=self.second, descriptor=0x200,
                                 physical=0x18000, page=bytes(4096))]
        args = (m.cpu, endpoint, SimpleNamespace(request=m.request, worker=m.task), sends, {self.client, self.waiter})
        self.assertEqual(filesystem_waiters(*args)["waiting"], [self.second])
        m.put(0x18FFC, 123)
        with self.assertRaises(AssertionError):
            filesystem_waiters(*args)
        m.put(0x18FFC, 0)
        m.put(self.second + 36, 0x100)
        with self.assertRaises(AssertionError):
            filesystem_waiters(*args)

    def test_shared_page_refresh_rejects_descriptor_buffer_and_link_changes(self):
        m = self.m
        m.cpu.mem_map(0x18000, 4096)
        m.put(m.server + 12, m.request)
        m.put(m.request + 36, 0x6100, 127)
        listener = PlatformReceive(m.task, m.server, m.request, 0x6100, 0x18000, bytes(4096), 0x6200)
        m.put(0x18300, 7)
        self.assertEqual(refresh_listener(m.cpu, listener)["changed"], 1)
        for field in (0x18100, 0x1812C, 0x18200, 0x18230, m.request + 40):
            original = bytes(m.cpu.mem_read(field, 4))
            before = listener.page
            m.put(field, 99)
            with self.subTest(field=field), self.assertRaises(AssertionError):
                refresh_listener(m.cpu, listener)
            self.assertEqual(listener.page, before)
            m.cpu.mem_write(field, original)


class ReplayTests(unittest.TestCase):
    def test_reject_inconsistent_trace(self):
        previous, rows = captured()
        for label, field in (("event backlog checked", "waiting"),
                             ("resumed client BLACKBOX reply", "count"),
                             ("provider client send", "depth"),
                             ("provider client reply", "value"),
                             ("native single-page service copy", "rx"),
                             ("PJFS pending tree checked", "paired"),
                             ("idle xeplat receive checked", "changed"),
                             ("xeplat native platform reply copied", "receiver"),
                             ("native semaphore wait on unowned object", "selected"),
                             ("pending EEPROM clocks", "i2c_deadline")):
            i = next(i for i, r in enumerate(rows) if r["event"] == label)
            altered = rows.copy()
            altered[i] = dict(rows[i], **{field: rows[i][field] + 1})
            with self.subTest(event=label, field=field), self.assertRaises(AssertionError):
                check_queue(previous, altered)


if __name__ == "__main__":
    unittest.main()
