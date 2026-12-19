"""Check native HEALTH retry intervals and peer scheduling after platform reload."""

import gzip
import json
from pathlib import Path
import sys
from typing import TypedDict

from check_provider_receive_trace import matching
from check_reload_trace import EXPECTED as RELOAD, read_log
from provider_progress import DIRECTORIES

EXPECTED = RELOAD.with_name("health-events.ndjson.gz")
RESUME = "partition resumed with verified initial mapping"
LOOKUP = "runtime resource lookup reply"


class Row(TypedDict, total=False):
    """Fields consumed from the heterogeneous kernel and task event stream."""

    event: str
    task: int
    deadline: int
    handle: int
    record: int
    remaining_q32: int
    duration: int
    timer: int
    attempt: int
    descriptor: int
    frame: list[int]
    resume: int
    counter: int
    now: int
    entry: int
    length: int
    response_word: int
    partition: int
    mapped: int
    operation: int
    pc: int
    prior_r3: int
    next_r3: int
    selected: int
    provider_remaining: int
    provider: int
    status: int
    lr: int
    pointer: int


def continuation(path: Path) -> list[Row]:
    """Require the exact cold prefix, both original controls and the entire empty-data branch."""
    with gzip.open(RELOAD, "rt") as stream:
        reference = [json.loads(line) for line in stream]
    observed = read_log(path)
    cut = len(reference[-1])
    assert observed[:-1] == reference[:-1] and observed[-1][:cut] == reference[-1]
    return observed[-1][cut:]


def check_split_timers(rows: list[Row]) -> None:
    """A switch between arming and blocking must preserve the same timer, including idle entry."""
    pending = {}
    idle = 0
    for row in rows:
        task = row.get("task")
        if row["event"] == "preempted timer arm":
            assert task not in pending
            pending[task] = row
        elif task in pending and row["event"] in ("native peer timer wait", "timer blocked into idle"):
            arm = pending.pop(task)
            assert arm["handle"] == row["handle"]
            assert 0 < row["remaining_q32"] <= arm["duration"]
            if row["event"] == "timer blocked into idle":
                assert row["record"] == arm["record"] and row["deadline"] == arm["deadline"]
                idle += 1
    assert idle == 7 and not pending and len(matching(rows, "preempted timer arm")) == 120


def check_retries(rows: list[Row], reload_rows: list[Row]) -> None:
    """Both deadlines must wake the original task before another lookup on its own stack."""
    first = reload_rows[-1]
    task = first["task"]
    reply, = matching(reload_rows, LOOKUP, task=task, name="iLOEvents")
    timer = reload_rows[-3]
    assert timer["event"] == "runtime lookup timer armed" and timer["handle"] == 66
    health = [r for r in rows if r.get("task") == task]
    pending = matching(health, "HEALTH event timer pending")
    elapsed = matching(health, "HEALTH event timer elapsed")
    retries = matching(health, LOOKUP)
    assert len(pending) == 3 and len(elapsed) == len(retries) == 2
    assert pending[0] == rows[0]
    for attempt, arm in enumerate(pending, 1):
        assert arm["timer"] == timer["record"] and arm["attempt"] == attempt
        assert arm["descriptor"] == reply["descriptor"]
        assert arm["frame"] == pending[0]["frame"] and arm["frame"][1] == reload_rows[-2]["resume"]
        assert arm["deadline"] - arm["now"] == 5 << 32
    for index, (wake, lookup) in enumerate(zip(elapsed, retries, strict=True)):
        arm = pending[index]
        assert all(arm[k] == wake[k] for k in ("attempt", "timer", "frame", "deadline"))
        assert wake["counter"] == first["counter"] + (index + 1) * 5_000_000
        assert arm["deadline"] == wake["now"] == pending[index + 1]["now"]
        start, stop = health.index(arm), health.index(wake)
        assert stop == start + 1
        resumed = health[stop + 1]
        assert resumed["event"] == RESUME and resumed["entry"] == arm["frame"][1]
        assert all(lookup[k] == reply[k] for k in ("descriptor", "name", "response_word", "partition"))
        assert any(r is lookup for r in health[stop + 2:health.index(pending[index + 1])])
    wait, = matching(health, "timer blocked into idle")
    assert wait["record"] == timer["record"] and wait["deadline"] == pending[-1]["deadline"]
    assert wait["remaining_q32"] == 5 << 32
    clock, = matching(health, "idle clock delivery")
    assert clock["counter"] == elapsed[-1]["counter"] + 1 and clock["now"] < wait["deadline"]
    assert rows[-1]["deadline"] == wait["deadline"] and rows[-1]["counter"] == clock["counter"]


def check_mapping(rows: list[Row]) -> None:
    """A restart can change the mapped extent while retaining every input register."""
    complete, = matching(rows, "json_dsp FYI mapping")
    task = complete["task"]
    progress = matching(rows, "FYI mapping progress", task=task)
    assert [r["mapped"] for r in progress] == [0, 1, 2, 3]
    assert complete["length"] == 4 * 4096
    binding, = matching(rows, LOOKUP, task=task, name="MRFYIRAM")
    assert binding["response_word"] == 0 and complete["handle"] == 74 and binding["partition"] == 45
    assert rows.index(binding) < rows.index(progress[0])
    for i, page in enumerate(progress):
        assert all(page[k] == complete[k] for k in ("handle", "local", "physical"))
        if i == 3:
            assert rows.index(page) < rows.index(complete)
            break
        window = rows[rows.index(page) + 1:rows.index(progress[i + 1])]
        restart, = matching(window, "supervisor restart", task=task)
        resume, = matching(window, RESUME, task=task)
        assert restart["operation"] == 21 and restart["pc"] == resume["entry"] == 0x1780a24
        assert restart["prior_r3"] == restart["next_r3"] == complete["handle"]


def check(rows: list[Row]) -> None:
    """Tie the retries to the previous reload and to the still-waiting provider."""
    with gzip.open(RELOAD, "rt") as stream:
        reload_rows = json.loads(list(stream)[-1])
    end = rows[-1]
    assert end["event"] == "HEALTH waiting through third directory"
    assert end["task"] == reload_rows[-1]["task"] and end["selected"] != end["task"]
    assert 0 < end["provider_remaining"] <= 1 << 29
    calls = matching(rows, "provider directory entry", task=end["provider"])
    returns = matching(rows, "svcsILO VFS helper return", task=end["provider"])
    assert len(calls) == len(returns) == 2
    assert [(r["lr"], r["pointer"]) for r in calls] == [(lr, ptr) for lr, ptr, _ in DIRECTORIES[1:3]]
    assert [r["status"] for r in returns] == [209, 209]
    history = [r for r in rows if r.get("task") == end["provider"]
               and r["event"] in ("provider directory entry", "svcsILO VFS helper return")]
    assert history == [returns[0], calls[0], returns[1], calls[1]]
    assert not matching(rows, "iLOEvents registration reply")
    check_retries(rows, reload_rows)
    check_split_timers(rows)
    check_mapping(rows)


def check_controls(rows: list[Row]) -> None:
    """Reject broken continuity even without comparing against a second copy of the trace."""
    idle = {(r["task"], r["deadline"]) for r in matching(rows, "timer blocked into idle")}
    idle_arm = next(r for r in matching(rows, "preempted timer arm") if (r["task"], r["deadline"]) in idle)
    wake = matching(rows, "HEALTH event timer elapsed")[0]
    task = wake["task"]
    retry = matching(rows, LOOKUP, task=task)[0]
    mapping = matching(rows, "FYI mapping progress")[2]
    changes = [
        (wake, dict(wake, counter=wake["counter"] - 1)),
        (wake, dict(wake, frame=[wake["frame"][0] + 4, wake["frame"][1]])),
        (retry, dict(retry, descriptor=retry["descriptor"] + 4)),
        (retry, dict(retry, response_word=0)),
        (idle_arm, dict(idle_arm, deadline=idle_arm["deadline"] + 1)),
        (mapping, dict(mapping, mapped=3)),
        (rows[-1], dict(rows[-1], provider_remaining=0)),
    ]
    for original, changed in changes:
        corrupted = rows.copy()
        corrupted[rows.index(original)] = changed
        try:
            check(corrupted)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered event {changed}")


if __name__ == "__main__":
    with gzip.open(EXPECTED, "rt") as stream:
        archived = [json.loads(line) for line in stream]
    observed = continuation(Path(sys.argv[1])) if len(sys.argv) == 2 else archived
    check(observed)
    assert observed == archived
    check_controls(observed)
    print("Verified two HEALTH event retries, peer timers, four FYI pages and the third wait into idle.")
