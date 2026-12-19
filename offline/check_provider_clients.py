"""Exercise provider request trees, copied references and reply completion separately."""

from types import SimpleNamespace
import unittest

from unicorn import UC_MEM_READ_UNMAPPED

import check_provider_receive as fixtures
from check_provider_clients_trace import captured, check_clients
from provider_clients import EventReply, ProviderClients, ReferenceCall, queued


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.memory = fixtures.PostedReceiveTests()
        self.memory.setUp()
        m = self.memory
        self.tasks = {m.task, m.other}
        m.put(m.request + 52, m.leaf + 52)
        m.put(m.leaf + 60, m.request + 52)
        for owner, request in [(m.task, m.request), (m.other, m.leaf)]:
            m.put(owner + 0x124, request)
            m.put(owner + 0x158, 21)
            m.put(owner + 0x90, 127)
            m.put(request + 40, 127)

    def test_broken_queue_membership(self):
        m = self.memory
        self.assertEqual(queued(m.cpu, m.server, self.tasks), {m.request: m.task, m.leaf: m.other})
        for field, wrong in [(m.leaf + 60, m.server + 12), (m.leaf + 52, m.request + 52),
                             (m.other + 0x118, m.leaf), (m.other + 0x124, m.request),
                             (m.other + 0x158, 0), (m.leaf + 40, m.request), (m.request + 52, m.leaf)]:
            with self.subTest(field=field):
                original = bytes(m.cpu.mem_read(field, 4))
                m.put(field, wrong)
                with self.assertRaises(AssertionError):
                    queued(m.cpu, m.server, self.tasks)
                m.cpu.mem_write(field, original)

    def test_alias_must_resolve_to_bound_endpoint(self):
        m = self.memory
        peer = m.inline + 128
        m.put(peer, 3 << 6 | 2)
        m.put(peer + 16, m.server)
        m.put(m.server + 16, peer)
        m.put(m.inline, 1 << 6 | 1)
        m.put(m.inline + 16, m.namespace)
        m.put(m.inline + 32, peer)
        row = dict(event="client bound to queued provider receive", task=m.task, handle=4,
                   endpoint=peer, server=m.server, worker=m.other, name="iLOEvents")
        clients = ProviderClients([row, dict(event="provider event with endpoint transferred",
                                             task=m.other, tx=m.inline + 192), *[dict(event="other")] * 3])
        self.assertEqual(clients.sent(m.cpu, m.task, 1, m.request, self.tasks)["depth"], 2)
        m.put(m.inline + 32, m.server)
        self.assertIsNone(clients.resolve(m.cpu, m.task, 1))


class CopyTests(unittest.TestCase):
    def setUp(self):
        self.m = fixtures.OfferTests()
        self.m.setUp()

    def test_retained_object_and_new_reference(self):
        m = self.m
        m.put(m.source + 16, 67)
        call = ReferenceCall.capture(m.cpu, m.client, {1: m.post}, 0x2000000, 0x4007200,
                                     UC_MEM_READ_UNMAPPED, 4, 0x10000, 0x20000)
        m.put(m.tx + 36, 0x4120)
        m.put(m.rx + 36, 0x7220)
        m.put(m.target + 12, 40, 3, 4, 0, 1, 4, 0x7600, 22, 0)
        m.cpu.mem_write(0x19500, m.data)
        m.put(m.acquired, 4 << 6 | 1)
        m.put(m.acquired + 16, m.post.namespace)
        m.put(m.acquired + 32, m.offered)
        self.assertEqual(call.complete(m.cpu)["record"], m.offered)
        for field in (m.offered + 16, m.acquired + 32, m.source + 28, m.target + 128):
            with self.subTest(field=field):
                original = bytes(m.cpu.mem_read(field, 4))
                m.put(field, 1)
                with self.assertRaises(AssertionError):
                    call.complete(m.cpu)
                m.cpu.mem_write(field, original)

    def test_runnable_before_release_and_full_page_after_release(self):
        m = self.m
        # The reply flows from the fixture's tx owner to its rx owner.
        clients = SimpleNamespace(pending={m.server: m.rx}, post={m.client: SimpleNamespace(record=m.tx)})
        m.put(m.server + 0x124, m.rx)
        m.put(m.server + 0x118, m.rx)
        m.put(m.source, 128, 0, 22, 0)
        m.put(m.target, 128, 0, 0, 0)
        args = (m.cpu, m.client, clients, 0x2000000, 0x4007200, UC_MEM_READ_UNMAPPED, 4, 0x10000, 0x20000)
        m.put(m.server + 0x158, 21)
        with self.assertRaises(AssertionError):
            EventReply.capture(*args)
        m.put(m.server + 0x158, 0)
        reply = EventReply.capture(*args)
        m.put(m.target + 8, 22, 1)
        m.put(m.tx + 40, 0)
        with self.assertRaises(AssertionError):
            reply.complete(m.cpu)
        m.put(m.rx + 40, 0)
        self.assertEqual(reply.complete(m.cpu)["value"], 22)
        m.put(m.target + 80, 99)
        with self.assertRaises(AssertionError):
            reply.complete(m.cpu)


class ReplayTests(unittest.TestCase):
    def test_cross_dispatch_invariants(self):
        previous, rows = captured()
        check_clients(previous, rows)
        for event, key in [("provider client send", "depth"), ("provider client send", "original"),
                           ("provider client reply", "request"), ("provider client reply", "value"),
                           ("provider client reference", "handle"), ("provider client reference", "tx"),
                           ("resumed client BLACKBOX delivery", "length"), ("pending EEPROM clocks", "worker")]:
            i = next(i for i, r in enumerate(rows) if r["event"] == event)
            altered = rows.copy()
            altered[i] = dict(rows[i], **{key: rows[i][key] + 1})
            with self.subTest(event=event, field=key), self.assertRaises(AssertionError):
                check_clients(previous, altered)


if __name__ == "__main__":
    unittest.main()
