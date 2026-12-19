"""Exercise task and queue checks with synthetic and captured emulator events."""

import gzip
import json
from pathlib import Path
import unittest

from provider_tasks import MONITOR, SERVICE, check_launch, check_lifecycle, verify_queue


def records(launch, preempt):
    yield dict(event="provider constructor arguments", name=launch.name, entry=launch.entry, task=12,
               priority=launch.priority, stack=launch.stack, pc=0x17A54D8, lr=launch.callers[0])
    yield dict(event="provider task operation completed", operation=24, state=4, task=12, handle=81, child=13)
    yield dict(event="provider activation request", task=12, name=launch.name, child=13, handle=81,
               entry=launch.entry, priority=launch.priority, sp=0x5000, bottom=0x4000, top=0x5000, state=4)
    if not preempt:
        yield dict(event="provider task operation completed", operation=54, state=0, task=12, handle=81, child=13)
    yield dict(event="native task switch", task=12, operation=54 if preempt else 153,
               handle=81 if preempt else 9, next_task=13, pc=launch.entry, sp=0x5000)
    yield dict(event="provider child first instruction", task=13, pc=launch.entry, sp=0x5000)


class LaunchChecks(unittest.TestCase):
    def test_immediate_and_deferred_selection(self):
        for launch, preempt in ((MONITOR, True), (SERVICE, False)):
            with self.subTest(task=launch.name):
                self.assertEqual(check_launch(list(records(launch, preempt)), 12, launch), 13)

    def test_created_task_is_not_evidence_of_execution(self):
        rows = list(records(SERVICE, False))
        self.assertEqual(check_launch(rows[:-2], 12, SERVICE), 13)
        with self.assertRaises(AssertionError):
            check_launch(rows[:2], 12, SERVICE)

    def test_inconsistent_identity_state_and_context(self):
        for index, key, value in (
            (0, "lr", 0), (0, "priority", 127), (0, "stack", 8192),
            (1, "handle", 80), (1, "state", 0), (1, "child", 14),
            (2, "task", 13), (2, "state", 0), (2, "top", 0x4FFC),
            (3, "next_task", 14), (3, "pc", SERVICE.entry), (3, "sp", 0),
            (4, "sp", 0x4000), (4, "pc", SERVICE.entry)
        ):
            rows = list(records(MONITOR, True))
            rows[index][key] = value
            with self.subTest(index=index, key=key), self.assertRaises(AssertionError):
                check_launch(rows, 12, MONITOR)


class ReplayChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        evidence = Path(__file__).resolve().parents[1] / "evidence/lifecycle/health-provider-tasks.ndjson.gz"
        with gzip.open(evidence, "rt") as stream:
            cls.rows = [json.loads(line) for line in stream]

    def test_original_handoff_through_tick_wait(self):
        check_lifecycle(self.rows)

    def test_corrupted_observations_are_rejected(self):
        for event, field in (
            ("provider startup call returned", "sp"),
            ("provider task operation completed", "state"),
            ("provider activation request", "handle"),
            ("provider child first instruction", "pc"),
            ("native task list insertion above PJFS stack", "after"),
            ("native iLOEvents send", "endpoint"),
            ("provider callback entry", "saved_sp"),
            ("provider callback return", "sp"),
            ("native single-page service copy", "length"),
            ("I2C service counter sample", "physical"),
            ("provider standard tick wait", "clock"),
            ("I2C request at provider tick wait", "peer"),
            ("I2C request at provider tick wait", "health_state"),
            ("I2C request at provider tick wait", "reverse"),
        ):
            rows = self.rows.copy()
            index = next(i for i, row in enumerate(rows) if row["event"] == event)
            rows[index] = rows[index] | {field: rows[index][field] ^ 4}
            with self.subTest(event=event, field=field), self.assertRaises(AssertionError):
                check_lifecycle(rows)


class QueueChecks(unittest.TestCase):
    def setUp(self):
        self.server, self.root, self.leaf = 0x1000, 0x2000, 0x2040
        self.tasks = {0x4000: 25, 0x5000: 25}
        self.words = {
            self.server + 12: self.root + 52,
            self.root + 52: self.leaf + 52,
            self.root + 60: self.server + 12,
            self.leaf + 60: self.root + 52,
        }
        for node, sender in zip((self.root, self.leaf), self.tasks):
            self.words[node + 32] = sender >> 9
            self.words[node + 40] = 127
            self.words[sender + 0x124] = node

    def check(self):
        return verify_queue(lambda address: self.words.get(address, 0), self.server, self.leaf, self.tasks)

    def test_queued_request_reachable_through_another_sender(self):
        self.assertEqual(self.check(), 2)

    def test_inconsistent_queue_is_rejected(self):
        for address, bad_value in (
            (self.root + 52, 0), (self.root + 52, self.leaf),
            (self.leaf + 56, self.root + 52), (self.leaf + 60, self.server + 12),
            (self.leaf + 40, 0), (0x5124, self.root),
        ):
            original = self.words.get(address, 0)
            self.words[address] = bad_value
            with self.subTest(address=address, value=bad_value), self.assertRaises(AssertionError):
                self.check()
            self.words[address] = original

    def test_wrong_partition_is_rejected(self):
        self.tasks[0x5000] = 9
        with self.assertRaises(AssertionError):
            self.check()


if __name__ == "__main__":
    unittest.main()
