"""Follow the first peer queue registration after HEALTH's second GPIO send."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_gpio_reply_trace import EXPECTED as REPLIES, RESUME, SWITCH, load_rows, matching, single
from check_log_queue import REPLY, SUBMIT, SUPERVISOR

EXPECTED = REPLIES.with_name("gpio-peer.ndjson.gz")
REGION = "private RAM region mapped"
STORE = "first region store"
COMPLETE = "first region store completed"
VERIFY = "mapped page verified at next request"
Rows = list[dict]


def check_registration(rows: Rows) -> None:
    """Connect the native mapping and first store to the outbound queue descriptor."""
    frame = rows[0]
    assert frame["event"] == RESUME and frame["partition"] == 49
    task = frame["task"]
    assert not matching(rows[1:], RESUME)
    region = single(rows, REGION)
    assert region["source"] != region["destination"] and region["physical"] % 4096 == 0
    request = single(rows, "peer queue region requested", task=task)
    assert request["slot"] != request["view"] == region["destination"]
    assert request["owner"] == region["owner"] and request["reference"] == 258
    assert request["local"] == 0x6B000
    submitted = single(rows, SUBMIT, task=task)
    reply = single(rows, REPLY, task=task)

    def result(operation: int, **fields: int) -> int:
        row = single(rows, SUPERVISOR, partition=49, operation=operation, **fields)
        assert row["status"] == 0
        return row["r3"]

    assert request["source"] == result(19) == result(21, handle=258) == submitted["source"]
    bases = matching(rows, SUPERVISOR, operation=7, handle=request["source"])
    assert len(bases) == 2 and all(b["status"] == 0 and b["r3"] == region["physical"] for b in bases)
    assert result(7, handle=258) == 0x6B000
    assert region["page"] == frame["prefix"] + 0x6B000
    assert submitted["mutex"] == result(93) and submitted["ready"] == result(85)
    assert len({submitted[k] for k in ("source", "mutex", "ready")}) == 3
    first, completed, verified = (single(rows, label) for label in (STORE, COMPLETE, VERIFY))
    assert first["address"] == region["page"] + 16 and first["size"] == 4 and first["value"] == 0
    assert completed["physical"] == region["physical"] and completed["pc"] == 0x1782B9C
    assert (verified["partition"], verified["handle"], verified["operation"]) == (49, 5, 152)
    assert submitted["name"] == reply["name"] and reply["response_word"] == 0
    assert reply["cursor"] == submitted["descriptor"] + 64
    assert submitted["name"] == "pmci_service_queue"
    assert single(rows, "manager received sender payload")["size"] == len(submitted["name"]) + 34
    device = single(rows, "cold startup peer scheduled", name="pmci_device_task")
    switch = single(rows, SWITCH, task=task)
    assert (switch["handle"], switch["operation"], switch["state"]) == (5, 152, 0)
    assert device["task"] == switch["next_task"] == reply["selected"] != task
    assert rows[-2] is switch and rows[-1] is reply
    positions = [rows.index(row) for row in (request, region, first, completed, verified, submitted, reply)]
    assert positions == sorted(positions)


def check(rows: Rows, previous: dict) -> None:
    """Require the scheduler to select each observed peer in sequence."""
    frames = matching(rows, RESUME)
    assert [r["partition"] for r in frames] == [34, 34, 49]
    assert previous["event"] == SWITCH and previous["partition"] == 8 and previous["state"] == 21
    assert frames[0]["task"] == previous["next_task"]
    for current, following in zip(frames, frames[1:]):
        block = rows[rows.index(current):rows.index(following)]
        switch = single(block, SWITCH, task=current["task"])
        assert switch["next_task"] == following["task"]
    service = single(rows, "cold startup peer scheduled", name="pmci_service_task")
    assert (service["task"], service["entry"]) == (frames[-1]["task"], frames[-1]["entry"])
    queued = single(rows, "BLACKBOX GPIO request queued")
    assert queued["task"] == frames[0]["task"] and queued["handle"] == 196
    check_registration(rows[rows.index(frames[-1]):])


def controls(rows: Rows, previous: dict) -> int:
    """Ensure cross-task and mapping mismatches fail before snapshot comparison."""
    mutations = (
        ("peer queue region requested", "view"), ("peer queue region requested", "reference"),
        ("cold startup peer scheduled", "entry"), (REPLY, "selected"),
        (SWITCH, "next_task"), (REGION, "owner"), (REGION, "page"), (REGION, "destination"),
        (STORE, "address"), (STORE, "size"), (COMPLETE, "pc"), (COMPLETE, "physical"),
        (VERIFY, "partition"), (SUBMIT, "source"), (SUBMIT, "mutex"), (SUBMIT, "ready"),
        (REPLY, "cursor"), (REPLY, "response_word"),
    )
    for event, key in mutations:
        changed = deepcopy(rows)
        matching(changed, event)[0][key] ^= 1
        try:
            check(changed, previous)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    return len(mutations)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(REPLIES)[-1]
    assert previous["sample"] == 0
    expected = load_rows(EXPECTED)
    rows = expected
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as stream:
            rows, = [json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("GPIO_PEER ")]
    last = previous["events"][-1]
    check(rows, last)
    count = controls(rows, last)
    assert rows == expected
    print(f"Matched {len(rows)} events through peer queue registration and {count} negative controls.")
