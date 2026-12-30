"""Follow HEALTH across dispatches between service lookup, result consumption and sleep."""

from pathlib import Path
from typing import Literal
import sys

from check_eeprom_retry import EXPECTED as EEPROM, SWITCH, after_queue
from check_event_delivery import load_rows
from check_health_network_wait import ELAPSED, LOOKUP, PENDING, RESUME, SUPERVISOR, matching
from check_peer_queue import EXPECTED as QUEUE, RETRY

EXPECTED = EEPROM.with_name("health-split-retries.ndjson.gz")
READ = "runtime lookup result read"
ARM = "runtime lookup timer armed"
SEND = "pending peer send"
INTERVAL = 1 << 29  # 125 ms in Q32 seconds


def check_peer(rows):
    """The event send must finish before PMCI reuses the request for GpioService."""
    index = {id(row): i for i, row in enumerate(rows)}
    queued, = matching(rows, SEND)
    task = queued["task"]
    event, = matching(rows, LOOKUP, partition=49, task=task, name="iLOEvents")
    gpio, = matching(rows, LOOKUP, partition=49, task=task, name="GpioService")
    binding, = matching(rows, "client bound to queued provider receive", task=task, name=event["name"])
    ref, = matching(rows, "provider client reference", task=task)
    send, = matching(rows, "provider client send", task=task, name=event["name"])
    reply, = matching(rows, "provider client reply", client=task)
    assert event["response_word"] == gpio["response_word"] == 0
    assert event["target"] == binding["endpoint"] and ref["kind"] == 2
    assert event["handle"] == binding["handle"] == send["original"] == 100
    assert binding["worker"] == ref["worker"] == send["worker"] == reply["task"]
    assert binding["server"] == ref["service"] == send["server"]
    assert binding["receive"] == ref["rx"] == send["peer"] == reply["receive"]
    assert ref["tx"] == send["request"] == reply["request"] == queued["request"]
    assert reply["value"] == 22 and send["handle"] == 101
    assert gpio["reference"] == queued["slot"] and gpio["target"] == queued["endpoint"]
    assert queued["remote"] != queued["endpoint"] and gpio["handle"] == queued["handle"] == 102
    for row in (send, queued):
        switch = rows[index[id(row)] - 1]
        assert switch["event"] == SWITCH and switch["task"] == task
        assert (switch["operation"], switch["state"], switch["handle"]) == (152, 21, row["handle"])
    assert queued["selected"] == rows[index[id(queued)] - 1]["next_task"]
    order = [event, binding, ref, send, reply, gpio, queued, matching(rows, ELAPSED)[0]]
    positions = [index[id(row)] for row in order]
    assert positions == sorted(set(positions))


def check_dispatch(part: list[dict], task: int, attempt: int, timer: int, descriptor: int,
                   counter: int, resume: int, *, expected_prefixes: tuple[int, int] | None = None) -> None:
    """Apply the recorded empty-table schedule to one lookup and wait."""
    check_lookup_wait(part, task, attempt, timer, descriptor, counter, resume,
                      synchronous=attempt == 11,
                      handoff="idle" if attempt + 1 in (12, 13, 19, 31, 37, 50, 67, 69) else "checkpoint",
                      expected_prefixes=expected_prefixes)


def check_lookup_wait(part: list[dict], task: int, attempt: int, timer: int, descriptor: int,
                      counter: int, resume: int, *, synchronous: bool,
                      handoff: Literal["idle", "peer", "checkpoint"],
                      expected_prefixes: tuple[int, int] | None = None) -> None:
    """Follow the reply through timer setup on a specified scheduling path.

    Args:
        part: Events between the old wait and the next pending observation.
        task: HEALTH initial task.
        attempt: Number of the expired wait.
        timer: Kernel record backing handle 66.
        descriptor: Local address of the original directory request.
        counter: Simulated microsecond counter at wake.
        resume: Saved timer return PC.
        synchronous: Require the lookup to finish within one dispatch.
        handoff: Expected timer wait through Idle, a direct peer switch,
            or the earlier peer switch followed by a reload checkpoint.
        expected_prefixes: Required translation prefixes for a split lookup.
            If omitted the two prefixes must agree.
    """
    index = {id(row): i for i, row in enumerate(part)}
    frames = matching(part, RESUME, task=task)
    before, after = matching(part, RETRY, task=task)
    lookup, = matching(part, LOOKUP, task=task, name="NetworkService")
    assert lookup["descriptor"] == descriptor and lookup["response_word"] == 138
    assert before["name"] == after["name"] == 0x1c2e8a8
    assert (before["pc"], before["count"], before["result"]) == (0x1881864, attempt - 1, 0)
    assert (after["pc"], after["count"], after["result"]) == (0x18818bc, attempt, 138)
    assert frames[0]["entry"] == resume
    assert index[id(frames[0])] < index[id(before)] < index[id(lookup)] < index[id(after)]
    setup, = matching(part, SUPERVISOR, partition=8, operation=70, handle=66)
    assert setup["status"] == 0 and index[id(after)] < index[id(setup)]
    blocked = part[-1] if handoff == "peer" else part[-2]
    if synchronous:
        assert len(frames) == 1
        synchronous, = matching(part, SUPERVISOR, partition=8, operation=152, handle=5)
        assert synchronous["status"] == 0 and synchronous["r3"] == descriptor
        assert not matching(part, SWITCH, task=task)
        assert not matching(part, READ, task=task) and not matching(part, ARM, task=task)
    else:
        first, second = frames
        switched, = matching(part, SWITCH, task=task, handle=5, operation=152)
        read, = matching(part, READ, task=task)
        arm, = matching(part, ARM, task=task)
        assert switched["state"] == 0 and switched["resume"] == second["entry"]
        assert switched["next_task"] == part[index[id(lookup)] + 1]["task"] != task
        if expected_prefixes is None:
            assert first["prefix"] == second["prefix"]
        else:
            assert (first["prefix"], second["prefix"]) == expected_prefixes
        # These physical addresses describe the entry code page, not the reply buffer.
        assert first["physical"] == second["physical"] and first["sha256"] == second["sha256"]
        assert read["pc"] == 0x17a3544 and read["local"] == descriptor + 20
        assert read["response_word"] == lookup["response_word"]
        assert (arm["handle"], arm["record"], arm["remaining_q32"]) == (66, timer, INTERVAL)
        assert arm["board_counter"] == counter
        order = [before, switched, lookup, second, read, after, setup, arm, blocked]
        positions = [index[id(row)] for row in order]
        assert positions == sorted(set(positions))

    dispatch = part[-1]
    assert blocked["task"] == task and blocked["handle"] == 66 and blocked["resume"] == resume
    if handoff == "idle":
        assert blocked["event"] == "timer blocked into idle" and blocked["record"] == timer
        assert blocked["remaining_q32"] == INTERVAL and dispatch["event"] == "idle clock delivery"
        assert dispatch["task"] == task and dispatch["operation"] == 153
    else:
        assert blocked["event"] == SWITCH and (blocked["operation"], blocked["state"]) == (153, 21)
        if handoff == "checkpoint":
            assert dispatch["event"] == "exploratory reload checkpoint" and dispatch["released"]
            assert dispatch["task"] == task and dispatch["counter"] == counter
        else:
            assert handoff == "peer" and blocked["next_task"] not in (0, task)


def check_retries(previous, rows):
    wait = matching(previous, PENDING)[-1]
    task = wait["task"]
    counter = matching(previous, ELAPSED)[-1]["counter"]
    pending = matching(rows, PENDING, task=task)
    assert len(pending) == len(matching(rows, ELAPSED, task=task)) == 12 and pending[-1] is rows[-1]
    index = {id(row): i for i, row in enumerate(rows)}
    start = 0
    for attempt, following in enumerate(pending, 11):
        end = index[id(following)]
        part = rows[start:end]
        wake, = matching(part, ELAPSED, task=task)
        counter += 125000
        assert wait["attempt"] == wake["attempt"] == attempt and following["attempt"] == attempt + 1
        assert wait["timer"] == wake["timer"] == following["timer"]
        assert wait["frame"] == wake["frame"] == following["frame"]
        first_resume = matching(part, RESUME, task=task)[0]
        returned = rows[index[id(first_resume)] + 1]
        assert returned["event"] == "HEALTH event client instruction" and returned["task"] == task
        assert [returned["sp"], returned["pc"]] == wake["frame"] and returned["r0"] == 0
        assert wait["descriptor"] == following["descriptor"]
        assert wait["deadline"] == wake["deadline"] == wake["now"] == following["now"]
        assert wake["counter"] == counter and following["deadline"] - following["now"] == INTERVAL
        assert index[id(wake)] < index[id(first_resume)]
        check_dispatch(part, task, attempt, wait["timer"], wait["descriptor"], counter, wait["frame"][1])
        if part[-2]["event"] == "timer blocked into idle":
            assert part[-2]["deadline"] == following["deadline"]
        wait, start = following, end + 1


def check_controls(previous, rows):
    task = matching(previous, PENDING)[-1]["task"]
    for label, field, where in (
        (RESUME, "prefix", {"task": task, "prefix": 0x06000000}),
        ("HEALTH event client instruction", "sp", {"task": task}),
        (SEND, "slot", {}), ("provider client reference", "tx", {"kind": 2}),
        (SWITCH, "resume", {"task": task, "handle": 5}), (READ, "local", {"task": task}),
        (READ, "response_word", {"task": task}), (ARM, "remaining_q32", {"task": task}),
        (ARM, "board_counter", {"task": task}), (PENDING, "deadline", {"attempt": 23}),
        (SWITCH, "state", {"task": task, "handle": 66}), (ELAPSED, "counter", {"attempt": 19}),
    ):
        target = matching(rows, label, **where)[0]
        altered = rows.copy()
        altered[rows.index(target)] = dict(target, **{field: target[field] + 1})
        try:
            check_peer(altered)
            check_retries(previous, altered)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {label} field {field}")


if __name__ == "__main__":
    previous = load_rows(EEPROM)
    expected = load_rows(EXPECTED)
    observed = expected
    if len(sys.argv) == 2:
        combined = after_queue(Path(sys.argv[1]), load_rows(QUEUE))
        assert combined[:len(previous)] == previous
        observed = combined[len(previous):]
    check_peer(observed)
    check_retries(previous, observed)
    assert observed == expected
    check_controls(previous, observed)
    print("Verified PMCI request reuse, 12 HEALTH wakes and 11 lookups split across dispatches.")
