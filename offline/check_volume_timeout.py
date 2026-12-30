"""Link the populated HEALTH wait to the native event transfer and timer callback."""

from pathlib import Path
import json
import sys

import check_peci_timeout_trace as timeout
import check_volume_peci as peci
from check_volume_smif import EXPECTED as SMIF, check_notification_route
from check_volume_interface import HEALTH, SAMPLE, Rows, load_rows, matching, ordered, single

EXPECTED = peci.EXPECTED.with_name("volume-timeout.ndjson.gz")
PAIRED = "iLOEvents return paired"
DIRECT = "BLACKBOX GPIO direct request"


def check_clock(rows: Rows, wait: dict, counter: int, *, deliveries: int = 553,
                alias: int = 191, final_rounding: int = 2) -> None:
    """Join each modeled advance to an actual clock delivery.

    Args:
        rows: Scheduler trace through the cleanup event.
        wait: Original clock and device deadline.
        counter: Sample from the submitting parent.
        deliveries: Expected idle deliveries during this device wait.
        alias: Reference released on completion.
        final_rounding: Q32 ticks above integer truncation on the last step.
    """
    now = wait["now"]
    deadline = wait["deadline"]
    assert deadline - now == 1 << 31
    assert rows[0]["task"] == wait["selected"]
    ticks = matching(rows, timeout.TICK)
    assert len(ticks) == deliveries and len(matching(rows, timeout.SAMPLE)) == 500
    assert ticks[-1]["counter"] == counter + 500001 and ticks[-1]["now"] == deadline + 4295
    for i, row in enumerate(rows):
        if row["event"] == timeout.SAMPLE:
            delivery = rows[i + 1]
            assert delivery["event"] == timeout.TICK and delivery["task"] == row["task"] == ticks[-1]["task"]
            assert delivery["handle"] == 55 and delivery["operation"] == 153
            assert row["counter"] == delivery["counter"] and row["base"] == counter
            assert row["health_deadline"] == deadline
            assert row["delay"] == min(1000, ((deadline - now) * 1000000 + (1 << 32) - 1) >> 32)
        elif row["event"] == timeout.TICK:
            step = rows[i - 1]["delay"] if rows[i - 1]["event"] == timeout.SAMPLE else 1
            assert 0 < step <= 1000 and row["counter"] == counter + step
            assert now < deadline and now < row["now"] <= deadline + 4295
            difference = row["now"] - now - ((step << 32) // 1000000)
            assert difference in ((final_rounding,) if row is ticks[-1] else (0, 1))
            counter, now = row["counter"], row["now"]
    timeout.check_callback(rows, wait, ticks[-1], ticks[-1]["task"], alias=alias)


def check_notification(rows: Rows, offer: dict) -> None:
    """Distinguish dispatch on the original return route from a new registration.

    Args:
        rows: Traffic during the half-second wait.
        offer: Reference transferred to iLOEvents during SMIF startup.
    """
    pair = single(rows, PAIRED, sender=offer["worker"], receiver=offer["task"], rx=offer["tx"],
                  handle=offer["handle"], reference=offer["reference"], listener=85,
                  endpoint=offer["object_link"], peer=offer["record"])
    transfer = single(rows, timeout.JSON, sender=pair["sender"], receiver=pair["receiver"],
                      tx=pair["tx"], rx=pair["rx"], size=22)
    assert pair["source"] & 0x1FFFFFF == 0xED60 and pair["target"] & 0x1FFFFFF == 0x5E18
    assert pair["source"] >> 25 != pair["target"] >> 25
    assert len(bytes.fromhex(transfer["digest"])) == 32
    caller = matching(rows[:rows.index(pair)], timeout.RESUME)[-1]
    assert caller["partition"] == 25 and caller["task"] == pair["sender"]
    assert caller["prefix"] + 0xED60 == pair["source"]
    result = single(rows, timeout.SUPERVISOR, partition=25, operation=152, handle=pair["handle"], status=0)
    assert result["r3"] == 0xED60
    receiver = matching(rows, timeout.RESUME, task=pair["receiver"])[0]
    assert receiver["partition"] == 45
    ordered(rows, caller, pair, transfer, result, receiver)


def check_gpio(rows: Rows, pair: dict) -> None:
    """Correlate both direct BLACKBOX submissions with the reciprocal GPIO replies.

    Args:
        rows: Observations since device submission.
        pair: Original GPIO service receive and worker.
    """
    packets = matching(rows, DIRECT)
    transfers = matching(rows, peci.reply.COPY, rx=pair["rx"])
    replies = matching(rows, peci.reply.COPY, tx=pair["rx"])
    requests = ("e10e00000000000000000000", "e10a00000000000002000000")
    poll = single(rows, peci.scan.POLL, task=pair["worker"], pc=0x10A68, physical=0x800000B8)
    assert poll["tags"] and poll["reads"] == poll["requested"] == 2 and poll["writes"] == 1
    order = []
    child = single(rows, "cold BLACKBOX disable switch child activated", handle=166, entry=0x23AFC)
    assert packets[0]["request"] == packets[1]["request"]
    for packet, expected, send, reply in zip(packets, requests, transfers, replies, strict=True):
        assert packet["handle"] == 196 and packet["payload"] == expected
        assert packet["task"] == send["task"] == reply["worker"] == child["child"]
        assert send["worker"] == reply["task"] == pair["worker"]
        assert send["tx"] == packet["request"] == reply["rx"]
        assert (send["reply"], send["length"], send["declared"], send["advance"]) == (0, 12, 12, 32)
        assert (reply["reply"], reply["length"], reply["declared"], reply["advance"]) == (1, 515, 515, 16)
        order.extend((send, packet, reply))
    order.insert(-1, poll)
    ordered(rows, child, *order)


def check_dispatch(rows: Rows) -> None:
    """Link every explicit switch to its selected task and PC.

    Args:
        rows: Schedule from HEALTH blocking to its cleanup.
    """
    resume = [i for i, row in enumerate(rows) if row["event"] == timeout.RESUME]
    assert len(resume) == 1246 and len(matching(rows, timeout.SWITCH)) == 691
    continued = []
    for i, j in zip(resume, resume[1:]):
        caller, following = rows[i], rows[j]
        boundaries = [r for r in rows[i:j] if r["event"] in (timeout.SWITCH, timeout.TICK)]
        if not boundaries:
            reply = rows[j - 1]
            assert reply["event"] == "service queue registration reply" and reply["response_word"] == 0
            assert caller["task"] == reply["task"] == following["task"]
            continued.append(reply["name"])
            continue
        assert len(boundaries) == 1
        boundary = boundaries[0]
        assert boundary["task"] == caller["task"]
        if boundary["event"] == timeout.SWITCH:
            assert (boundary["next_task"], boundary["pc"]) == (following["task"], following["entry"])
    assert continued == ["CHIF_SVC_MSGQ_17", "CHIF_SVC_MSGQ_2"]


def check_rtc(rows: Rows) -> None:
    """Separate the completed clock-service call from the outstanding I2C send.

    Args:
        rows: Scheduler events during the first PECI transaction.
    """
    child = single(rows, "cold BLACKBOX core data child activated", handle=183, entry=0x23A20)
    task = child["child"]
    switch = single(rows, timeout.SWITCH, task=task, handle=200, operation=152)
    service = switch["next_task"]
    sent = single(rows, peci.reply.COPY, task=task, worker=service, length=4, declared=4, advance=32, reply=0)
    received = single(rows, timeout.RESUME, task=service, partition=4)
    answer = single(rows, peci.reply.COPY, task=service, worker=task, tx=sent["rx"], rx=sent["tx"],
                    length=60, declared=60, advance=16, reply=1)
    done = single(rows, timeout.SUPERVISOR, partition=4, handle=82, operation=66, status=0)
    stack = single(rows, "RTC worker stack mapped during dispatch")
    worker = stack["task"]
    selected = single(rows, timeout.SWITCH, task=service, next_task=worker, operation=56)
    back = single(rows, timeout.SWITCH, task=worker, next_task=task, operation=169)
    selector = single(rows, "RTC worker selector read", task=worker, physical=0x80200070, pc=0x101A0, value=0)
    pending = single(rows, "RTC worker queued before idle", task=worker, service="I2CService", handle=94, depth=1)
    idle = single(rows, timeout.TICK, task=worker, operation=152, handle=pending["handle"])
    ordered(rows, child, sent, switch, received, answer, done, stack, selected, back, selector, pending, idle)
    assert not matching(rows, timeout.RTC) and not matching(rows, "RTC GPIO request")
    assert not matching(rows[rows.index(idle):], timeout.RESUME, task=worker)


def check(previous: Rows, offer: dict, pair: dict, events: Rows) -> None:
    """Require the original wait, peer routes and final record sample to agree.

    Args:
        previous: Nine populated GPIO and PECI stages.
        offer: Earlier return reference from SMIF startup.
        pair: Waiting GPIO pair at submission.
        events: Continuation with the final table observation.
    """
    reads, clients, device = (previous[i]["events"] for i in (5, 7, 8))
    wait, sample = device[-2:]
    pmci = single(reads, "pending peer send", handle=168)
    feeder = single(clients, peci.clients.QUEUED)
    rows, final = events[:-1], events[-1]
    assert final["event"] == SAMPLE and final["task"] == wait["task"] == HEALTH
    check_dispatch(rows)
    check_clock(rows, wait, sample["counter"])
    check_notification(rows, offer)
    timeout.check_blackbox(rows, pmci, feeder, pmci_prefix=5, feeder_prefix=10)
    check_gpio(rows, pair)
    check_rtc(rows)
    frame = single(rows, timeout.FRAME, task=HEALTH, physical=0x22928000, address=0xA156BC8)
    assert frame["sp"] == frame["address"] & 0x1FFFFFF
    expiry = matching(rows, timeout.TICK)[-1]
    assert final == dict(sample, counter=expiry["counter"], stage="IODPECI timeout")


def controls(previous: Rows, offer: dict, pair: dict, events: Rows) -> int:
    """Require single observation errors to fail before archive comparison.

    Args:
        previous: Populated device wait stages.
        offer: SMIF return endpoint transfer.
        pair: Original GPIO pair.
        events: Complete continuation to mutate one field at a time.
    """
    changes = (
        (timeout.SWITCH, "next_task"), (timeout.TICK, "counter"), (timeout.SAMPLE, "health_deadline"),
        (timeout.SAMPLE, "delay"), (timeout.TICK, "now"), (timeout.FRAME, "address"),
        (timeout.FRAME, "physical"), (timeout.FRAME, "device_root"), (timeout.RESTORE, "sp"),
        (timeout.QUEUE, "device_root"), (timeout.RESULT, "status"), (timeout.FINAL, "now"),
        (timeout.COPY, "source"), (timeout.COPY, "length"), (timeout.REPLY, "capacity"),
        (PAIRED, "endpoint"), (PAIRED, "sender"), (PAIRED, "reference"), (PAIRED, "source"),
        (PAIRED, "rx"), (timeout.JSON, "size"), (timeout.JSON, "tx"), (DIRECT, "request"),
        (DIRECT, "handle"), (peci.scan.POLL, "reads"), ("RTC worker selector read", "value"),
        ("RTC worker queued before idle", "handle"), (SAMPLE, "counter"), (SAMPLE, "count"),
    )
    for event, field in changes:
        position = next(i for i, row in enumerate(events) if row["event"] == event)
        original = events[position]
        replacement = 0 if field in ("source", "now") else original[field] ^ 1
        assert replacement != original[field]
        changed = events.copy()
        changed[position] = dict(original, **{field: replacement})
        try:
            check(previous, offer, pair, changed)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted changed {event} {field}")
    return len(changes)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    stages = load_rows(peci.EXPECTED)
    binding = check_notification_route(load_rows(SMIF)[-1]["events"])
    waiting = load_rows(peci.INTERFACE)[-2]
    recorded = load_rows(EXPECTED)
    actual = recorded
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as stream:
            actual, = [json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("PECI_TIMEOUT ")]
    check(stages, binding, waiting, actual)
    count = controls(stages, binding, waiting, actual)
    assert actual == recorded
    print(f"Verified {len(actual)} populated timeout observations and rejected {count} mutations.")
