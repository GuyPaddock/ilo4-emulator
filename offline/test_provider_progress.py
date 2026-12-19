"""Validate the observer with archived records and separately constructed test cases."""

import unittest
from pathlib import Path

from provider_progress import (
    CHECKPOINT, DIRECTORIES, HANDOFF, NEXT_CALL, NEXT_ENTRY, PATH_BYTES, Countdown, check_provider,
)

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence/lifecycle"


def records(name, tag):
    for line in (EVIDENCE / f"health-{name}.log").read_text().splitlines():
        if line.startswith(tag + " "):
            yield line.split()[1:]


def calls():
    for _, lr, pointer, name in records("provider-vfs", "ISOLATED_DIRECTORY_CALL"):
        yield int(lr, 16), int(pointer, 16), name


class ArchivedRecords(unittest.TestCase):
    def test_call_sites_match_the_independent_arm_probes(self):
        self.assertEqual(tuple(calls()), DIRECTORIES)
        self.assertIn([hex(NEXT_CALL), hex(NEXT_ENTRY)], list(records("idle-clock", "ISOLATED_PROVIDER_CALL")))
        self.assertEqual([len(p) for p in PATH_BYTES], [12, 14, 17, 24, 24, 23])
        self.assertEqual(len(set(PATH_BYTES)), 6)

    def test_continuous_recordings_stop_during_third_countdown(self):
        # The idle log repeats the provider prefix. The third log starts after it.
        attempts = [int(r[0]) for r in records("idle-clock", "VFS_CALL")]
        first = [int(r[0]) for r in records("provider-vfs", "VFS_CALL")]
        self.assertEqual(attempts[:len(first)], first)
        attempts.extend(int(r[0]) for r in records("third-directory", "VFS_CALL"))
        budgets = []
        returns = []
        for name in ("provider-vfs", "third-directory"):
            budgets.extend(records(name, "VFS_BUDGET"))
            returns.extend(records(name, "VFS_RETURN"))
        self.assertEqual((len(attempts), len(budgets), len(returns)), (68, 3, 2))
        state = Countdown()
        for value in attempts:
            if state.finished == state.started:
                _, seconds, intervals, *chain = budgets[state.started]
                state.begin(" ".join(chain), int(seconds), int(intervals))
            state.call(value)
            if value == 0:
                state.returned(int(returns[state.finished][1]))
        self.assertEqual((state.finished, state.started, state.remaining), (2, 3, 30))
        with self.assertRaises(AssertionError):
            state.returned(209)

    def test_archived_timeouts_precede_the_next_call(self):
        state = Countdown()
        pointer = None
        checkpoint_task = None
        handoff = None
        path = EVIDENCE / "health-provider-directories.log"
        for line in path.read_text().splitlines():
            tag, *fields = line.split()
            self.assertIsNone(handoff)
            if tag == "VFS_BUDGET":
                pointer, seconds, intervals, *chain = fields
                state.begin(" ".join(chain), int(seconds), int(intervals))
            elif tag == "VFS_CALL":
                self.assertEqual(fields[1], pointer)
                state.call(int(fields[0]))
            elif tag == "VFS_RETURN":
                state.returned(int(fields[1]))
            elif tag == "THIRD_PATH":
                self.assertEqual((state.attempts, state.finished), (68, 2))
                self.assertEqual(fields[:2], ["66", "3"])
                checkpoint_task = fields[2]
            elif tag == "DIRECTORY_HANDOFF":
                self.assertEqual((state.attempts, state.finished), (198, 6))
                handoff = fields
        self.assertEqual(handoff, ["196", "6", checkpoint_task])


def synthetic_events():
    """Exercise possible future traces without using them as stock execution evidence."""
    for i, (lr, pointer, name) in enumerate(calls()):
        yield dict(event="provider directory entry", task=25, pc=0x10070, lr=lr, pointer=pointer)
        for command, path in [(6, f"i:/vol0/{name}"), (4, "")]:
            yield dict(event="svcsILO filesystem request", task=25, command=command, path=path, descriptor=42)
            label = (f"PJFS repost delivered queued svcsILO command {command}" if i % 2
                     else "svcsILO filesystem header and path delivered")
            yield dict(event=label, worker=12, client=25, descriptor=42,
                       header_bytes=72, path_bytes=len(path) + int(bool(path)))
            yield dict(event="PJFS client reply completed", task=25, worker=12, status=0, first_bytes=16, second_bytes=0)
        chain = f"0x48d18 0x48f08 0x4b6f8 0x4b76c 0x17ab9f8 0x17ac8f4 0x100cc {lr:#x} 0x110a4"
        yield dict(event="svcsILO VFS timer budget", task=25, pointer=99, callers=chain, seconds=4, intervals=32)
        for remaining in range(32, -1, -1):
            yield dict(event="svcsILO VFS call", task=25, pointer=99, remaining=remaining)
            yield dict(event="runtime resource lookup reply", task=8, name="iLOService", response_word=138)
            yield dict(event="runtime resource lookup reply", task=25, name="__ghs_VFSClientConnection",
                       response_word=138)
            if remaining:
                yield dict(event="svcsILO VFS sleep", task=25, remaining=remaining)
                if (i, remaining) == (2, 31):
                    yield dict(event=CHECKPOINT, task=25, retries=66)
        yield dict(event="svcsILO VFS exhausted", task=25, result=138)
        yield dict(event="svcsILO VFS helper return", task=25, status=209)
    yield dict(event="provider directory routine returned", task=25, sp=400, pc=0x110A4)
    yield dict(event=HANDOFF, task=25, sp=400, pc=0x1F10C, lr=0x110A8)


class SyntheticEvents(unittest.TestCase):
    def test_both_delivery_routes_and_interleaved_health_requests(self):
        state = check_provider(synthetic_events(), 25)
        self.assertEqual((state.finished, state.attempts), (6, 198))

    def test_incomplete_trace_is_not_a_handoff(self):
        rows = list(synthetic_events())
        for stop in (0, rows.index(next(r for r in rows if r["event"] == CHECKPOINT)) + 1, -2, -1):
            with self.subTest(stop=stop), self.assertRaises(AssertionError):
                check_provider(rows[:stop], 25)

    def test_wrong_witnesses_fail_closed(self):
        for kind, field, value in [
                ("provider directory entry", "pointer", 0x10384),
                ("svcsILO filesystem request", "path", "i:/vol0/kerberos/rcache"),
                ("PJFS repost delivered queued svcsILO command 6", "descriptor", 43),
                ("svcsILO filesystem header and path delivered", "path_bytes", 0),
                ("PJFS client reply completed", "worker", 13),
                ("svcsILO VFS timer budget", "intervals", 31),
                ("svcsILO VFS call", "remaining", 30),
                ("svcsILO VFS call", "pointer", 100),
                ("runtime resource lookup reply", "response_word", 0),
                ("svcsILO VFS sleep", "remaining", 31),
                ("svcsILO VFS helper return", "status", 0),
                (CHECKPOINT, "retries", 67),
                (HANDOFF, "lr", 0x110A4), (HANDOFF, "sp", 404), (HANDOFF, "task", 26)]:
            rows = list(synthetic_events())
            bad = next(r for r in rows if r["event"] == kind and r.get("task", 25) == 25)
            bad[field] = value
            with self.subTest(kind=kind, field=field), self.assertRaises(AssertionError):
                check_provider(rows, 25)


if __name__ == "__main__":
    unittest.main()
