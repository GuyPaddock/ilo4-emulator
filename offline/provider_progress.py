"""Observe stock svcsILO directory startup. This module never supplies guest state."""

from dataclasses import dataclass
from typing import Iterable

# Call arguments and return PCs from the independent stock partition-25 probes.
DIRECTORIES = (
    (0x100E4, 0x1033C, "cfg"),
    (0x100EC, 0x10348, "certs"),
    (0x100F4, 0x10358, "kerberos"),
    (0x100FC, 0x1036C, "kerberos/ticket"),
    (0x10104, 0x10384, "kerberos/rcache"),
    (0x1010C, 0x1039C, "kerberos/certs"),
)
PATHS = tuple(f"i:/vol0/{name}" for _, _, name in DIRECTORIES)
PATH_BYTES = tuple(path.encode("ascii") + bytes(1) for path in PATHS)
DIRECTORY_ENTRY = 0x10070
NEXT_CALL = 0x110A4
NEXT_ENTRY = 0x1F10C
CHECKPOINT = "provider third directory checkpoint"
HANDOFF = "provider entered call after directory setup"


@dataclass
class Countdown:
    """Check the observed timeout path. A different lookup outcome requires separate analysis."""

    started: int = 0
    finished: int = 0
    attempts: int = 0
    remaining: int = -1

    def begin(self, callers: str, seconds: int, intervals: int) -> None:
        assert self.started == self.finished < len(DIRECTORIES)
        lr, _, _ = DIRECTORIES[self.started]
        chain = [int(pc, 16) for pc in callers.split()]
        assert chain[6:9] == [0x100CC, lr, NEXT_CALL]
        assert (seconds, intervals) == (4, 32)
        self.started += 1
        self.remaining = intervals

    def call(self, remaining: int) -> None:
        assert self.started > self.finished and remaining == self.remaining >= 0
        self.attempts += 1
        self.remaining -= 1

    def returned(self, status: int) -> None:
        assert self.started > self.finished and self.remaining == -1 and status == 209
        self.finished += 1


def check_provider(events: Iterable[dict], provider: int) -> Countdown:
    """Require native call, PJFS, lookup, sleep and return witnesses in program order."""
    def relevant(row):
        kind = row["event"]
        if kind == "svcsILO filesystem header and path delivered" or kind.startswith("PJFS repost delivered queued svcsILO"):
            return row["client"] == provider
        if row.get("task") != provider:
            return False
        if kind == "runtime resource lookup reply":
            return row["name"] == "__ghs_VFSClientConnection"
        return kind.startswith("svcsILO VFS ") or kind in (
            "provider directory entry", "svcsILO filesystem request", "PJFS client reply completed",
            "provider directory routine returned", HANDOFF, CHECKPOINT)

    records = (row for row in events if relevant(row))

    def take(expected):
        row = next(records, None)
        assert row and row["event"] == expected, (expected, row)
        return row

    countdown = Countdown()
    for index, (lr, pointer, _) in enumerate(DIRECTORIES):
        entry = take("provider directory entry")
        assert (entry["pc"], entry["lr"], entry["pointer"]) == (DIRECTORY_ENTRY, lr, pointer)
        for command, path in ((6, PATHS[index]), (4, "")):
            sent = take("svcsILO filesystem request")
            assert (sent["command"], sent["path"]) == (command, path)
            header = next(records, None)
            assert header and header["event"] in (
                "svcsILO filesystem header and path delivered", f"PJFS repost delivered queued svcsILO command {command}")
            assert header["descriptor"] == sent["descriptor"] and header["header_bytes"] == 72
            assert header["path_bytes"] == (len(path) + 1 if path else 0)
            reply = take("PJFS client reply completed")
            assert reply["worker"] == header["worker"]
            assert (reply["status"], reply["first_bytes"], reply["second_bytes"]) == (0, 16, 0)
        budget = take("svcsILO VFS timer budget")
        countdown.begin(budget["callers"], budget["seconds"], budget["intervals"])
        while countdown.remaining >= 0:
            call = take("svcsILO VFS call")
            assert call["pointer"] == budget["pointer"]
            countdown.call(call["remaining"])
            assert take("runtime resource lookup reply")["response_word"] == 138
            if call["remaining"]:
                assert take("svcsILO VFS sleep")["remaining"] == call["remaining"]
                if countdown.attempts == 68:
                    assert take(CHECKPOINT)["retries"] == 66
            else:
                assert take("svcsILO VFS exhausted")["result"] == 138
        countdown.returned(take("svcsILO VFS helper return")["status"])
    returned = take("provider directory routine returned")
    entered = take(HANDOFF)
    assert (returned["pc"], entered["pc"], entered["lr"]) == (NEXT_CALL, NEXT_ENTRY, NEXT_CALL + 4)
    assert entered["sp"] == returned["sp"] and entered["sp"] % 4 == 0
    assert next(records, None) is None
    return countdown
