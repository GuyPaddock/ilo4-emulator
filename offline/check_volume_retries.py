"""Compare the populated network retry path with its own preceding checkpoints."""

from pathlib import Path
import sys

from check_eeprom_retry import ASYNC, SUPERVISOR, SWITCH, check_stackvas, check_transfer
from check_peer_queue import RETRY, check_queue
from check_volume_wake import (
    ELAPSED, EXPECTED as WAKE, HEALTH, LOOKUP, PENDING, PREVIOUS, RESUME, SAMPLE, Rows,
    after_submission, check as check_wake, load_rows, matching, ordered, single,
)

EXPECTED = WAKE.with_name("volume-retries.ndjson.gz")


def check_waits(prefix: Rows, rows: Rows) -> None:
    """Track raw timer deadlines and the actual lookup counter through wait 23."""
    wait = matching(prefix, PENDING)[-1]
    assert wait["attempt"] == 3
    reference = prefix[-1]
    assert reference["event"] == SAMPLE
    wakes = matching(rows, ELAPSED, task=HEALTH)
    waits = matching(rows, PENDING, task=HEALTH)
    samples = matching(rows, SAMPLE, task=HEALTH)
    assert len(wakes) == len(waits) == 20 and len(samples) == 21 and samples[-1] is rows[-1]
    for sample in samples:
        assert all(sample[k] == reference[k] for k in ("first", "count", "offsets", "registers", "table"))
    assert samples[-1]["stage"] == "network wait"
    position = {id(r): i for i, r in enumerate(rows)}
    start = 0
    for attempt, (wake, next_wait, sample) in enumerate(zip(wakes, waits, samples[:-1], strict=True), 3):
        assert wait["attempt"] == wake["attempt"] == attempt and next_wait["attempt"] == attempt + 1
        assert wake["timer"] == wait["timer"] == next_wait["timer"]
        assert wake["frame"] == wait["frame"] == next_wait["frame"]
        assert wake["deadline"] == wait["deadline"] and 0 <= wake["now"] - wait["deadline"] <= 4295
        assert next_wait["now"] == wake["now"] and next_wait["deadline"] - next_wait["now"] == 1 << 29
        assert sample["stage"] == "network wake" and sample["counter"] == wake["counter"]
        end = position[id(next_wait)]
        turn = rows[start:end]
        resume = single(turn, RESUME, task=HEALTH)
        assert resume["entry"] == wait["frame"][1] and not matching(turn, SWITCH, task=HEALTH)
        response = single(turn, SUPERVISOR, partition=8, operation=152, handle=5, status=0)
        assert response["r3"] == wait["descriptor"]
        arm = single(turn, SUPERVISOR, partition=8, operation=70, handle=66, status=0)
        before, after = matching(turn, RETRY, task=HEALTH)
        lookup = single(turn, LOOKUP, task=HEALTH, name="NetworkService", response_word=138)
        assert before["name"] == after["name"] == 0x1C2E8A8
        assert (before["pc"], before["count"], before["result"]) == (0x1881864, attempt - 1, 0)
        assert (after["pc"], after["count"], after["result"]) == (0x18818BC, attempt, lookup["response_word"])
        assert next_wait["descriptor"] == lookup["descriptor"] == wait["descriptor"]
        block, tick = turn[-2:]
        assert block["event"] == "timer blocked into idle" and block["record"] == next_wait["timer"]
        assert block["deadline"] == next_wait["deadline"] and block["remaining_q32"] == 1 << 29
        assert tick["event"] == "idle clock delivery" and tick["handle"] == block["handle"] == 66
        assert tick["task"] == block["task"] == HEALTH and tick["operation"] == 153
        ordered(turn, sample, wake, resume, before, lookup, response, after, arm, block, tick)
        start, wait = end + 1, next_wait
    assert tick["counter"] == samples[-1]["counter"]


def check_peers(previous: Rows, rows: Rows) -> None:
    """Check the scheduling of queue creation, cache traffic and STACKVAS callbacks."""
    waits = {w["attempt"]: w for w in matching(rows, PENDING, task=HEALTH)}
    wakes = {w["attempt"]: w for w in matching(rows, ELAPSED, task=HEALTH)}
    queue = single(rows, "service queue registration reply")
    ordered(rows, wakes[4], waits[5], queue, wakes[5])
    check_queue(rows[rows.index(waits[5])+1:])
    pair = single(previous, "I2C request at provider tick wait")
    check_transfer(pair, rows)
    started = single(rows, "EEPROM reply started")
    first, second, third = matching(rows, ASYNC)
    end = next(i for i in range(rows.index(second), len(rows)) if rows[i]["event"] == SWITCH)
    check_stackvas(rows[rows.index(waits[14]):end+1])
    assert [t["handle"] for t in (first, second, third)] == [75, 77, 79]
    assert third["task"] == first["task"] and third["server"] == first["server"]
    assert len({t["request"] for t in (first, second, third)}) == 3
    i = rows.index(third)
    sem, record, page, _, entry, release, returned, acquire = rows[i-3:i+5]
    assert sem["operation"] == 85 and record["operation"] == 63 and record["r3"] == third["handle"]
    assert sem["status"] == record["status"] == 0 and entry["operation"] == 60
    assert page["server"] == third["server"] and third["cursor"] == (page["address"] & 0x1FFFFFF) + 80
    assert page["event"] == "native InetServer request page" and page["request"] == third["request"]
    assert page["task"] == entry["task"] == third["task"] == returned["task"]
    assert entry["event"] == "provider callback entry" and entry["handle"] == third["handle"]
    assert returned["event"] == "provider callback return" and returned["operation"] == 168
    assert (returned["pc"], returned["sp"]) == (entry["resume"], entry["saved_sp"])
    assert (release["operation"], acquire["operation"]) == (88, 153)
    assert release["handle"] == acquire["handle"] == sem["r3"] and release["status"] == acquire["status"] == 0
    ordered(rows, waits[10], started, wakes[10], waits[14], first, second, wakes[14],
            waits[22], third, returned, wakes[22])


def check_reuse(rows: Rows) -> None:
    """Require the event response before the same request is reused for GPIO."""
    peer = single(rows, "pending peer send")
    task = peer["task"]
    binding = single(rows, "provider binding resolved by endpoint", task=task, name="iLOEvents")
    send = single(rows, "provider client send", task=task, name="iLOEvents")
    reply = single(rows, "provider client reply", client=task)
    gpio = single(rows, LOOKUP, partition=49, task=task, name="GpioService", response_word=0)
    assert binding["worker"] == send["worker"] == reply["task"]
    assert send["server"] == binding["server"] and send["peer"] == reply["receive"] == binding["receive"]
    assert send["request"] == reply["request"] == peer["request"]
    assert send["handle"] == binding["handle"] != gpio["handle"] == peer["handle"]
    ordered(rows, binding, send, reply, gpio, peer)


def check(previous: Rows, prefix: Rows, rows: Rows) -> None:
    """Validate later observations against both preceding schedules."""
    check_waits(prefix, rows)
    check_peers(previous, rows)
    check_reuse(rows)


def check_mutations(previous: Rows, prefix: Rows, rows: Rows) -> None:
    """Reject incorrect retry, mapping, transfer and callback evidence."""
    for name, key in ((SAMPLE, "table"), (RETRY, "count"), (PENDING, "descriptor"),
                      ("EEPROM reply started", "sender"), ("pending peer send", "request"),
                      ("provider callback return", "sp")):
        row = next(r for r in reversed(rows) if r["event"] == name)
        old, row[key] = row[key], None
        try:
            check(previous, prefix, rows)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"accepted altered {name} {key}")
        finally:
            row[key] = old


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous, prefix, rows = map(load_rows, (PREVIOUS, WAKE, EXPECTED))
    check_wake(previous, prefix)
    check(previous, prefix, rows)
    if len(sys.argv) == 2:
        assert after_submission(Path(sys.argv[1]), previous) == prefix + rows
    check_mutations(previous, prefix, rows)
    print(f"Checked {len(rows)} events, 20 retry intervals, queue registration, EEPROM and three callbacks.")
