"""Check the occupied event-service wake independently of the empty reload schedule."""

from pathlib import Path
import sys

from check_health_network_wait import ELAPSED, PENDING, check_mapping
from check_thermal_workers_trace import load_rows, matching, ordered, single
from check_volume_events import (
    EXPECTED as PREVIOUS, HEALTH, INSTRUCTION, LOOKUP, REBUILD, RESUME, TRANSFER, VOLUME,
    check as check_volume_events, continuation,
)

EXPECTED = PREVIOUS.with_name("volume-wake.ndjson.gz")
ARMED = "iLOEvents timer at HEALTH submission"
RESUMED = "iLOEvents provider resumed"
SAMPLE = "HEALTH released index sample"
Rows = list[dict]


def after_submission(path: Path, previous: Rows) -> Rows:
    """Extract only new observations after matching the cold and occupied histories.

    Args:
        path: Complete log from the cold application replay.
        previous: Archived event schedule through the queued send.

    Returns:
        Subsequent observations in original dispatch order.
    """
    observed = continuation(path, load_rows(VOLUME))
    assert observed[:len(previous)] == previous
    return observed[len(previous):]


def check_timer(previous: Rows, rows: Rows) -> None:
    """Bind the timer to the actual service worker and outstanding HEALTH request.

    Args:
        previous: History ending at the queued operation 152.
        rows: All events after the send, beginning before Idle exception return.
    """
    submission, pending = previous[-2:]
    worker = submission["worker"]
    sleep = matching(previous, "native peer timer wait", task=worker)[-1]
    timer = single(rows, ARMED, task=worker, handle=sleep["handle"])
    assert timer is rows[0] and timer["deadline"] - timer["now"] == sleep["remaining_q32"]
    assert timer["request"] != pending["request"] and timer["timer"] != timer["request"]
    assert timer["now"] == matching(previous, "HEALTH event timer elapsed", task=HEALTH)[-1]["now"]
    resumed = single(rows, RESUMED, task=worker, timer=timer["timer"], status=0)
    assert resumed["frame"] == timer["frame"] and resumed["now"] >= timer["deadline"]
    transfer = single(rows, TRANSFER, client=HEALTH)
    assert transfer["task"] == worker and transfer["request"] == pending["request"]
    assert transfer["receive"] == single(previous, "provider binding resolved by endpoint", task=HEALTH)["receive"]
    assert transfer["count"] == 40 and transfer["operation"] == 59
    selected = single(rows, "kernel selection after HEALTH send")
    assert selected["task"] != worker and selected["counter"] == timer["counter"] + 1
    assert resumed["counter"] == timer["counter"] + 100
    assert resumed["now"] == timer["deadline"] + 1
    assert transfer["saved_r0"] == 58
    assert transfer["message"] == pending["message"]
    returned = single(rows, INSTRUCTION, task=HEALTH, pc=0x7E470, r0=0)
    assert returned["sp"] == matching(previous, INSTRUCTION, task=HEALTH, pc=0x7E46C)[-1]["sp"]
    ordered(rows, timer, selected, resumed, transfer, returned)


def check_table(previous: Rows, rows: Rows) -> None:
    """Compare post-release observations with all four pages at unlock.

    Args:
        previous: Earlier trace containing both rebuild and unlock checks.
        rows: Continuation with scheduler-boundary snapshots.
    """
    release = single(previous, REBUILD, pc=0x699C8)
    samples = matching(rows, SAMPLE, task=HEALTH)
    assert [s["stage"] for s in samples] == ["queued", "network wake", "network wake", "network wait"]
    assert samples[-1] is rows[-1]
    assert [s["counter"] for s in samples[1:-1]] == [w["counter"] for w in matching(rows, ELAPSED)]
    for sample in samples:
        assert sample["first"] == 1 and sample["count"] == release["count"]
        assert sample["offsets"] == release["offsets"][1:8]
        assert sample["registers"] == release["registers"] and sample["table"] == release["table"]


def check_network(previous: Rows, rows: Rows) -> None:
    """Follow the timer through reuse after the registration and region binding.

    Args:
        previous: Occupied schedule with the original HEALTH timer.
        rows: Later observations from the same kernel instance.
    """
    registration = single(rows, "SAWBASE registration reply", task=HEALTH, transferred=1)
    waits = matching(rows, PENDING, task=HEALTH)
    wakes = matching(rows, ELAPSED, task=HEALTH)
    assert len(waits) == 3 and len(wakes) == 2
    check_mapping(registration, rows[rows.index(registration)+1:rows.index(waits[0])])
    timer = matching(previous, "HEALTH event timer elapsed", task=HEALTH)[-1]["timer"]
    lookups = matching(rows, LOOKUP, task=HEALTH, name="NetworkService")
    blocked = matching(rows, "timer blocked into idle", task=HEALTH, handle=66)
    series = [registration]
    for i, (wait, lookup, block) in enumerate(zip(waits, lookups, blocked, strict=True)):
        assert wait["attempt"] == i + 1 and wait["timer"] == block["record"] == timer
        assert wait["frame"] == waits[0]["frame"] and wait["frame"][1] == block["resume"]
        assert lookup["descriptor"] == wait["descriptor"] == waits[0]["descriptor"]
        assert lookup["response_word"] == 138 and block["deadline"] == wait["deadline"]
        assert wait["deadline"] - wait["now"] == block["remaining_q32"] == 1 << 29
        series.extend((lookup, block, wait))
        if i < len(wakes):
            wake = wakes[i]
            assert all(wake[k] == wait[k] for k in ("frame", "timer", "attempt", "deadline"))
            assert 0 <= wake["now"] - wait["deadline"] <= 4295
            assert wake["now"] == waits[i+1]["now"]
            start = rows.index(wake)
            end = rows.index(waits[i+1])
            resume = single(rows[start:end], RESUME, task=HEALTH, entry=wait["frame"][1])
            instruction = rows[rows.index(resume, start, end)+1]
            assert instruction["event"] == INSTRUCTION and instruction["task"] == HEALTH
            assert (instruction["sp"], instruction["pc"], instruction["r0"]) == (*wait["frame"], 0)
            series.extend((wake, resume, instruction))
    ordered(rows, *series)


def check_records(previous: Rows, rows: Rows) -> None:
    """Link each native log exchange to its released offset and nested event."""
    table = single(previous, REBUILD, pc=0x699C8)
    sent = matching(rows, "HEALTH platform log submitted", task=HEALTH, handle=79)
    assert len(sent) == 30 and [s["offset"] for s in sent] == table["offsets"]
    assert [s["kind"] for s in sent] == table["types"]
    logger = sent[0]["worker"]
    service = previous[-2]["worker"]
    receive = single(rows, TRANSFER, client=HEALTH)["receive"]
    sends = matching(rows, "provider client send", name="iLOEvents", task=logger, handle=131)
    replies = matching(rows, "provider client reply", client=logger, task=service)
    mappings = matching(rows, "HEALTH log reply mapping", task=logger, client=HEALTH)
    results = matching(rows, "HEALTH platform log reply", task=logger, client=HEALTH)
    assert all(len(group) == len(sent) for group in (sends, replies, mappings, results))
    sequence = [single(rows, INSTRUCTION, task=HEALTH, pc=0x7E470)]
    for i, (send, nested, reply, mapping, result) in enumerate(zip(sent, sends, replies, mappings, results, strict=True)):
        assert send["worker"] == logger and send["length"] == 4164
        assert send["size"] == {1: 96, 3: 128, 10: 208}[send["kind"]]
        assert send["index"] == table["types"][:i].count(send["kind"])
        assert nested["worker"] == service and nested["request"] == reply["request"]
        assert nested["server"] == previous[-2]["server"] and reply["receive"] == receive
        assert (nested["depth"], nested["peer"]) == ((1, 127) if i == 0 else (0, receive))
        assert all(mapping[k] == send[k] for k in ("prefix", "reply", "physical", "request", "peer"))
        assert mapping["address"] == send["prefix"] + send["reply"]
        assert result["selected"] == HEALTH and result["length"] == 4
        assert result["request"] == send["request"] and result["peer"] == send["peer"]
        sequence.extend((send, nested, reply, mapping, result))
    ordered(rows, *sequence, single(rows, "SAWBASE registration reply", task=HEALTH))


def check(previous: Rows, rows: Rows) -> None:
    """Validate replay semantics across the occupied checkpoint."""
    check_timer(previous, rows)
    check_records(previous, rows)
    check_table(previous, rows)
    check_network(previous, rows)


def check_mutations(previous: Rows, rows: Rows) -> None:
    """Reject altered evidence even without the exact cold recording comparison."""
    for label, key in ((ARMED, "frame"), (RESUMED, "counter"), (TRANSFER, "message"),
                       ("HEALTH platform log submitted", "offset"), ("HEALTH log reply mapping", "physical"),
                       ("HEALTH platform log reply", "request"), ("provider client send", "peer"),
                       (SAMPLE, "registers"), ("SAWBASE directory link", "semaphore"), (ELAPSED, "deadline")):
        row = next(r for r in rows if r["event"] == label)
        original, row[key] = row[key], None
        try:
            check(previous, rows)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"accepted altered {label} {key}")
        finally:
            row[key] = original


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(PREVIOUS)
    check_volume_events(previous, load_rows(VOLUME))
    rows = load_rows(EXPECTED)
    check(previous, rows)
    if len(sys.argv) == 2:
        assert after_submission(Path(sys.argv[1]), previous) == rows
    check_mutations(previous, rows)
    print(f"Checked {len(rows)} events, transfer 128, 30 platform log replies and three NetworkService waits.")
