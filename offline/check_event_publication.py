"""Reconcile HEALTH's event wait with the provider on the same cold schedule."""

import gzip
import json
from pathlib import Path
import sys

from check_health_events import EXPECTED as PREVIOUS, LOOKUP, RESUME, Row as TimerRow, continuation
from check_provider_receive_trace import last_posts, matching
from provider_progress import Countdown, DIRECTORIES, HANDOFF

EXPECTED = PREVIOUS.with_name("health-event-publication.ndjson.gz")


class Row(TimerRow, total=False):
    """Additional fields linking provider startup, publication and receive ownership."""

    name: str
    callers: str
    seconds: int
    intervals: int
    remaining: int
    child: int
    transferred: int
    target: int
    server: int
    endpoint: int
    paired: int
    receiver: int
    worker: int
    request: int
    retries: int
    output: int


def read_continuation(path: Path, prior: list[Row]) -> list[Row]:
    """Require every previously observed row before accepting a new suffix."""
    rows = continuation(path)
    assert rows[:len(prior)] == prior
    return rows[len(prior):]


def check_directories(rows: list[Row], previous: list[Row], provider: int) -> None:
    """Reconstruct the third through sixth directory countdowns in execution order."""
    third = matching(previous, "provider directory entry", task=provider)[-1]
    state = Countdown(started=2, finished=2)
    path = []
    lookup = False
    for row in previous[previous.index(third):] + rows:
        if row.get("task") != provider:
            continue
        event = row["event"]
        if event == "provider directory entry":
            path.append((row["lr"], row["pointer"]))
        elif event == "svcsILO VFS timer budget":
            state.begin(row["callers"], row["seconds"], row["intervals"])
        elif event == "svcsILO VFS call":
            assert not lookup
            state.call(row["remaining"])
            lookup = True
        elif event == LOOKUP and row["name"] == "__ghs_VFSClientConnection":
            assert lookup and row["response_word"] == 138
            lookup = False
        elif event == "svcsILO VFS helper return":
            assert not lookup
            state.returned(row["status"])
        elif event == HANDOFF:
            assert state.finished == 6 and state.attempts == 132
            assert path == [(lr, pointer) for lr, pointer, _ in DIRECTORIES[2:]]
            return
    raise AssertionError("No directory handoff on the HEALTH event schedule")


def check_health(rows: list[Row], start: Row, counter: int) -> None:
    """Require two more expired native waits and a live third while the provider starts."""
    health = start["task"]
    prior = start["deadline"]
    task_rows = [r for r in rows if r.get("task") == health]
    expired = matching(task_rows, "HEALTH event timer elapsed")
    pending = matching(task_rows, "HEALTH event timer pending")
    lookups = matching(task_rows, LOOKUP)
    assert len(expired) == len(pending) == len(lookups) == 2
    for attempt, (wake, wait, reply) in enumerate(zip(expired, pending, lookups, strict=True), 3):
        assert wake["attempt"] == attempt and wait["attempt"] == attempt + 1
        assert wake["frame"] == wait["frame"] == start["frame"]
        assert wake["timer"] == wait["timer"] == start["timer"]
        assert wake["deadline"] == prior and wake["now"] >= prior
        assert wait["deadline"] - wait["now"] == 5 << 32
        assert wait["descriptor"] == reply["descriptor"] == start["descriptor"]
        assert reply["name"] == "iLOEvents" and reply["response_word"] == 138
        lo, hi = task_rows.index(wake), task_rows.index(wait)
        assert task_rows[lo + 1]["event"] == RESUME and task_rows[lo + 1]["entry"] == wake["frame"][1]
        assert any(r is reply for r in task_rows[lo + 1:hi])
        assert wake["now"] == wait["now"] and wake["counter"] == counter + (attempt - 2) * 5_000_000
        prior = wait["deadline"]
    assert rows[-1]["deadline"] == prior and rows[-1]["timer"] == start["timer"]
    assert 0 < rows[-1]["remaining_q32"] <= 5 << 32


def check_publication(rows: list[Row], provider: int) -> None:
    """Trace a local feeder's reference to the receiver that actually accepted the send."""
    handoff, = matching(rows, HANDOFF, task=provider)
    tail = rows[rows.index(handoff):]
    restart, = matching(tail, "supervisor restart", task=provider, operation=94)
    assert restart["next_r3"] - restart["prior_r3"] == 36
    completed = matching(tail, "provider operation completed before switch", task=provider, operation=94)
    assert [(r["handle"], r["status"]) for r in completed] == [(4, 0), (4, 0)]
    assert tail.index(completed[0]) < tail.index(restart) < tail.index(completed[1])
    assert completed[1]["output"] == restart["next_r3"]
    children = matching(tail, "provider activation request", task=provider)
    assert len({r["child"] for r in children}) == len(children) == 12
    worker, = [r["child"] for r in children if r["name"] == "EventServiceTask"]
    feeder, = [r["child"] for r in children if r["name"] == "ILOEVENTS BB Feeder"]
    assert worker != feeder
    for task in (worker, feeder):
        created, = matching(tail, "provider task operation completed", task=provider, child=task, operation=24)
        active, = matching(tail, "provider task operation completed", task=provider, child=task, operation=54)
        assert created["handle"] == active["handle"] and tail.index(created) < tail.index(active)
    submitted, = matching(tail, "iLOEvents registration submitted", task=worker, name="iLOEvents")
    registered, = matching(tail, "iLOEvents registration reply", task=worker, name="iLOEvents")
    assert submitted["operation"] == 152 and registered["response_word"] == 0 and registered["transferred"] == 1
    lookup, = matching(tail, LOOKUP, task=feeder, name="iLOEvents")
    binding, = matching(tail, "provider lookup before receive", task=feeder, name="iLOEvents")
    send, = matching(tail, "native iLOEvents send", task=feeder)
    done = tail[-1]
    assert lookup["response_word"] == 0 and lookup["target"] == binding["endpoint"] == send["endpoint"]
    assert lookup["handle"] == binding["handle"] == send["handle"]
    assert binding["server"] == send["server"] == done["endpoint"]
    assert done["worker"] == send["receiver"] == worker
    assert done["request"] == send["paired"] and done["handle"] == 110
    assert tail.index(submitted) < tail.index(registered) < tail.index(lookup) < tail.index(binding)
    assert not last_posts(tail[:tail.index(binding)], worker)
    assert last_posts(tail, worker) == {110: 108}
    assert tail[-2] is send and tail[-3]["task"] == feeder and tail[-3]["operation"] == 152


def check(rows: list[Row], prior: list[Row]) -> None:
    """Both tasks must reach this checkpoint together on the same schedule."""
    wait, previous = prior[-2:]
    assert wait["attempt"] == 3 and previous["deadline"] == wait["deadline"]
    last_wake = matching(prior, "HEALTH event timer elapsed")[-1]
    assert rows[-1]["event"] == "provider event paired during HEALTH wait"
    assert rows[-1]["task"] == wait["task"] and rows[-1]["retries"] == 4
    check_health(rows, wait, last_wake["counter"])
    check_directories(rows, prior, previous["provider"])
    check_publication(rows, previous["provider"])


def check_controls(rows: list[Row], prior: list[Row]) -> None:
    """Exercise the semantic checks independently of full archived-row equality."""
    for label, key in (
        ("HEALTH event timer elapsed", "timer"),
        ("HEALTH event timer pending", "descriptor"),
        ("svcsILO VFS call", "remaining"),
        ("iLOEvents registration reply", "response_word"),
        ("provider lookup before receive", "endpoint"),
        ("native iLOEvents send", "receiver"),
        ("provider event paired during HEALTH wait", "request"),
    ):
        index = next(i for i, row in enumerate(rows) if row["event"] == label)
        changed = rows.copy()
        changed[index] = dict(rows[index], **{key: rows[index][key] + 1})
        try:
            check(changed, prior)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted changed {label} field {key}")


if __name__ == "__main__":
    with gzip.open(PREVIOUS, "rt") as source:
        previous_rows = [json.loads(line) for line in source]
    with gzip.open(EXPECTED, "rt") as source:
        archived = [json.loads(line) for line in source]
    observed = read_continuation(Path(sys.argv[1]), previous_rows) if len(sys.argv) == 2 else archived
    check(observed, previous_rows)
    assert observed == archived
    check_controls(observed, previous_rows)
    print("Verified event registration and feeder pairing while HEALTH waits on timer 66.")
