"""Check both GPIO snapshots, crossed RTC request records and the intervening scheduler events."""

import json
from pathlib import Path
import sys

from check_health_interface_trace import EXPECTED as INTERFACE, LOOKUP, RESUME, SWITCH, load_rows, matching, single

EXPECTED = INTERFACE.with_name("gpio-queue.ndjson.gz")
WAIT = "GPIO waiting with paired VRD request"
COPY = "native single-page service copy"
PENDING = "RTC worker queued before idle"
SELECTOR = "RTC worker selector read"
STACK = "RTC worker stack mapped during dispatch"
BLACKBOX = "BLACKBOX GPIO request queued"
Rows = list[dict]


def check(rows: Rows, previous: Rows) -> None:
    health = previous[-1]
    before, after = matching(rows, WAIT)
    assert rows[0] is before and rows[-1] is after
    assert before["members"] == health["members"]
    assert all(after[k] == before[k] for k in ("worker", "client", "tx", "rx", "src", "dst", "timer", "head", "server"))
    assert (before["src"], before["dst"]) == (0x48B94, 0x1C6A0)
    assert after["head"] == health["head"] and after["server"] == health["server"]
    assert 0 < after["remaining_q32"] < before["remaining_q32"] <= 214748364
    assert len({before[k] for k in ("client", "worker", "tx", "rx", "timer", "server")}) == 6
    assert not any(r["task"] in (before["worker"], before["client"], health["task"]) for r in matching(rows, RESUME))

    disable = single(rows, "cold BLACKBOX disable switch child activated")
    core = single(rows, "cold BLACKBOX core data child activated")
    assert disable["parent"] == core["parent"]
    for child, handle, entry in ((disable, 166, 0x23AFC), (core, 183, 0x23A20)):
        assert (child["handle"], child["entry"], child["priority"]) == (handle, entry, 127)
        assert matching(rows, RESUME, task=child["child"])[0]["entry"] == entry
    binding = single(rows, LOOKUP, name="GpioService")
    added = single(rows, BLACKBOX)
    assert binding["target"] == single(previous, LOOKUP, name="GpioService")["target"]
    assert binding["task"] == added["task"] == disable["child"]
    assert binding["handle"] == added["handle"] == 196 and added["server"] == health["server"]
    extra = dict(task=added["task"], request=added["request"], partition=34, priority=127)
    assert len(after["members"]) == 5
    assert sorted(after["members"], key=lambda r: r["request"]) == sorted(before["members"] + [extra], key=lambda r: r["request"])
    assert before["tx"] not in {r["request"] for r in after["members"]}
    read = single(rows, "partition 33 filesystem request", reply_capacity=12)
    assert read["command"] == 12
    reply = single(rows, "PJFS client reply completed", second_bytes=12)
    assert (reply["task"], reply["status"]) == (read["task"], 0)

    send, answer = matching(rows, COPY)
    assert send["task"] == answer["worker"] == core["child"]
    assert send["worker"] == answer["task"] != send["task"]
    assert (send["tx"], send["rx"]) == (answer["rx"], answer["tx"])
    for record, length, advance, returning in ((send, 4, 32, 0), (answer, 60, 16, 1)):
        assert record["length"] == record["declared"] == length
        assert (record["advance"], record["reply"]) == (advance, returning)
    stack = single(rows, STACK)
    sample = single(rows, SELECTOR)
    pending = single(rows, PENDING)
    assert stack["task"] == sample["task"] == pending["task"] != send["worker"]
    assert (stack["local"], stack["source"], stack["pc"]) == (0x5CF8, 0x203B5ABC, 0x200B2FEC)
    assert (sample["physical"], sample["value"], sample["pc"]) == (0x80200070, 0, 0x101A0)
    assert (pending["handle"], pending["service"], pending["depth"]) == (94, "I2CService", 1)
    assert pending["server"] != added["server"]
    first = single(rows, SWITCH, task=send["task"], handle=199, operation=152)
    second = single(rows, SWITCH, task=send["worker"], handle=1, operation=56)
    third = single(rows, SWITCH, task=sample["task"], handle=1, operation=169)
    assert [r["next_task"] for r in (first, second, third)] == [send["worker"], sample["task"], send["task"]]
    assert [r["state"] for r in (first, second, third)] == [21, 21, 0]
    positions = {id(row): i for i, row in enumerate(rows)}
    for chain in ((disable, binding, added), (read, reply),
                  (core, send, first, answer, stack, second, third, sample, pending, after)):
        indexes = [positions[id(row)] for row in chain]
        assert indexes == sorted(set(indexes))


def controls(rows: Rows, previous: Rows) -> int:
    cases = (
        (WAIT, "rx", 0), (WAIT, "src", 0), (WAIT, "timer", 0),
        (WAIT, "members", rows[0]["members"]), (WAIT, "remaining_q32", rows[0]["remaining_q32"]),
        (BLACKBOX, "task", 0), (BLACKBOX, "request", 0), (BLACKBOX, "server", 0),
        (COPY, "tx", 0), (COPY, "worker", 0), (COPY, "advance", 32), (COPY, "length", 4),
        (STACK, "source", 0), (STACK, "task", 0), (SELECTOR, "pc", 0), (SELECTOR, "value", 1),
        (PENDING, "service", "GpioService"), (PENDING, "depth", 0),
    )
    for label, key, value in cases:
        index = max(i for i, r in enumerate(rows) if r["event"] == label)
        assert rows[index][key] != value
        altered = rows.copy()
        altered[index] = dict(rows[index], **{key: value})
        try:
            check(altered, previous)
        except AssertionError:
            continue
        raise AssertionError((label, key))
    return len(cases)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    archive = load_rows(EXPECTED)
    previous = load_rows(INTERFACE)
    actual = archive
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as stream:
            actual, = (json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("GPIO_QUEUE "))
    check(actual, previous)
    count = controls(actual, previous)
    assert actual == archive
    print(f"Verified {len(actual)} GPIO queue events and {count} negative controls.")
