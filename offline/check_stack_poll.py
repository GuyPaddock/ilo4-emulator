"""Verify log startup, the dlbuf exchange and the longer STACKVAS sleep."""

from pathlib import Path
import sys

from check_eeprom_retry import EXPECTED as EEPROM, SWITCH, after_queue
from check_event_delivery import load_rows
from check_health_network_wait import ELAPSED, LOOKUP, PENDING, RESUME, SUPERVISOR, matching
from check_peer_queue import EXPECTED as QUEUE
from check_split_retries import EXPECTED as SPLIT, INTERVAL, check_dispatch

POLL = SPLIT.with_name("health-stack-poll.ndjson.gz")
LOG = SPLIT.with_name("health-log-open.ndjson.gz")
CALL = "svcsILO filesystem request"
PREPARED = "partition 25 filesystem reply prepared"
COMPLETED = "PJFS client reply completed"
BRANCH = "STACKVAS poll instruction"
TRANSFER = "dlbuf transfer"
CLEAR = "native volatile buffer clear"
CHANGED_PREFIXES = {
    27: (0x0C000000, 0x06000000),
    28: (0x10000000, 0x0C000000),
    29: (0x1A000000, 0x08000000),
}


def after_split(path):
    rows = after_queue(path, load_rows(QUEUE))
    for earlier in (EEPROM, SPLIT):
        prior = load_rows(earlier)
        assert rows[:len(prior)] == prior
        rows = rows[len(prior):]
    return rows


def check_health(previous, rows, last, *, first=23, prefixes=CHANGED_PREFIXES):
    wait = previous[-1]
    assert wait["event"] == PENDING and wait["attempt"] == first
    task = wait["task"]
    counter = matching(previous, ELAPSED)[-1]["counter"]
    start = 0
    ends = [i for i, row in enumerate(rows) if row["event"] == PENDING]
    assert len(ends) == len(matching(rows, ELAPSED)) == last - first
    for attempt, end in enumerate(ends, first):
        part = rows[start:end]
        following = rows[end]
        wake, = matching(part, ELAPSED, task=task)
        counter += 125000
        assert wake["counter"] == counter and wake["attempt"] == attempt
        assert wait["deadline"] == wake["now"] == wake["deadline"] == following["now"]
        assert wait["frame"] == wake["frame"] == following["frame"]
        assert wait["timer"] == wake["timer"] == following["timer"]
        assert wait["descriptor"] == following["descriptor"]
        assert following["attempt"] == attempt + 1 and following["task"] == task
        assert following["deadline"] - following["now"] == INTERVAL
        assert part.index(wake) < part.index(matching(part, RESUME, task=task)[0])
        check_dispatch(part, task, attempt, wait["timer"], wait["descriptor"], counter, wait["frame"][1],
                       expected_prefixes=prefixes.get(attempt))
        wait, start = following, end + 1


def check_logs(rows: list[dict], count: int, *, complete: bool = False) -> None:
    """Verify the requests from each initializer in observed call order.

    Args:
        rows: Schedule containing requests, delivery and completion.
        count: Number of log initializers reached.
        complete: Require the final reply instead of an outstanding command.
    """
    pos = {id(r): i for i, r in enumerate(rows)}
    opens = matching(rows, "log open arguments")
    assert len(opens) == count
    task = opens[0]["task"]
    requests = matching(rows, CALL, task=task)
    replies = matching(rows, PREPARED)
    completions = matching(rows, COMPLETED, task=task)
    if complete:
        assert count == 3 and len(requests) == len(replies) == len(completions) == 115
        assert [r["command"] for r in requests[109:]] == [13, 13, 14, 13, 14, 14]
    else:
        assert len(requests) == len(replies) + 1 == len(completions) + 1
        assert len(requests) == (76 if count == 2 else 110)
    starts = [i for i, row in enumerate(requests) if row["command"] == 8]
    assert starts == [0, 41, 98][:count]
    for index, start in enumerate(starts):
        opened = opens[index]
        returned, = matching(rows, "log open result", task=task, index=index)
        branch, = matching(rows, "log open branch", task=task, index=index)
        name = ("iml", "gel", "ers")[index]
        assert opened["index"] == index and opened["task"] == task
        assert opened["path"] == requests[start]["path"] == f"i:/vol0/logs/{name}.log"
        assert (opened["flags"], opened["mode"]) == (514, 511)
        assert opened["sp"] == returned["sp"] == branch["sp"] and returned["pc"] == opened["pc"] + 4
        assert branch["saved"] == returned["result"] == 5 + index and branch["branch"] == "seek"
        assert branch["extent"] == (16384, 16384, 4096)[index]
        assert branch["record"] == 0x5E578 + 28 * index
        assert pos[id(opened)] < pos[id(requests[start])] < pos[id(completions[start])]
        assert pos[id(completions[start])] < pos[id(returned)] < pos[id(branch)] < pos[id(requests[start + 1])]
        assert [r["command"] for r in requests[start:start + 5]] == [8, 14, 14, 12, 14]
        assert requests[start + 3]["reply_capacity"] == 18
        failed = replies[start + 1]
        assert (failed["first"], failed["second"], failed["third"]) == (0xffffffff, 0xffffffff, 22)
        assert replies[start + 2]["first"] == completions[start + 3]["second_bytes"] == 0

    for i, (prep, done) in enumerate(zip(replies, completions, strict=True)):
        request = requests[i]
        command = request["command"]
        segment = rows[pos[id(request)] + 1:pos[id(prep)]]
        delivery, = [r for r in segment if r.get("client") == task and r["event"] in (
            "svcsILO filesystem header and path delivered", f"PJFS repost delivered queued svcsILO command {command}")]
        assert delivery["descriptor"] == request["descriptor"] and delivery["header_bytes"] == 72
        assert delivery["path_bytes"] == (21 if command == 8 else 0)
        assert delivery["worker"] == prep["task"] == done["worker"]
        assert command == prep["command"] and done["status"] == 0 and done["first_bytes"] == 16
        next_call = pos[id(requests[i + 1])] if i + 1 < len(requests) else len(rows)
        assert pos[id(prep)] < pos[id(done)] < next_call
        if command == 13:
            data = rows[pos[id(request)] - 1]
            assert data["event"] == "PJFS request payload captured" and data["task"] == task
            assert data["descriptor"] == request["descriptor"]
            assert data["size"] == prep["first"] and data["size"] in (18, 512)
        if command == 12:
            assert done["second_bytes"] == prep["first"] == prep["fourth"]
            assert done["second_bytes"] == (2048 if request["reply_capacity"] == 2048 else 0)
        else:
            assert done["second_bytes"] == request["reply_capacity"] == 0
    assert len(matching(completions, COMPLETED, second_bytes=2048)) == (16 if count == 3 else 0)


def check_buffer(rows):
    region, = matching(rows, LOOKUP, name="MRDVCBUF")
    endpoint, = matching(rows, LOOKUP, name="dlbuf")
    sent, returned = matching(rows, TRANSFER)
    fill, = matching(rows, CLEAR)
    assert region["response_word"] == endpoint["response_word"] == 0
    assert region["handle"] == 62 and endpoint["handle"] == 63
    assert region["task"] == endpoint["task"] == sent["sender"] == returned["receiver"]
    assert sent["receiver"] == returned["sender"] == fill["task"]
    assert not sent["reply"] and returned["reply"]
    assert sent["tx"] == returned["rx"] and sent["rx"] == returned["tx"]
    assert sent["source"] + 32 == returned["destination"]
    assert sent["destination"] == returned["source"] + 32
    assert sent["length"] == returned["length"] == 2112
    assert sent["pages"] == returned["pages"] == 4 and (sent["first"], returned["first"]) == (1164, 320)
    assert (fill["base"], fill["length"], fill["operation"], fill["status"]) == (0x609bc000, 0x600000, 12, 0)
    positions = [rows.index(row) for row in (region, endpoint, sent, fill, returned)]
    assert positions == sorted(set(positions))
    blocked = rows[positions[2] + 1]
    assert blocked["event"] == SWITCH and blocked["task"] == sent["sender"] and blocked["state"] == 21
    assert (blocked["handle"], blocked["operation"]) == (endpoint["handle"], 152)
    for i, handle, operation in ((positions[3], 88, 12), (positions[4], 108, 66)):
        result = rows[i + 1]
        assert result["event"] == SUPERVISOR and result["partition"] == 23
        assert (result["handle"], result["operation"], result["status"]) == (handle, operation, 0)


def check_poll(previous, rows):
    result, call, armed, switch, sleep = rows[-5:]
    earlier, = matching(previous, "timer blocked into idle", partition=2, handle=45)
    task = earlier["task"]
    assert earlier["remaining_q32"] == 1 << 32
    assert result["event"] == call["event"] == BRANCH and result["sp"] == call["sp"]
    assert result["pc"] == 0x13cc0 and result["result"] == call["saved"] == 1
    assert (call["pc"], call["result"]) == (0x13cf0, 5)
    assert result["task"] == call["task"] == switch["task"] == sleep["task"] == task
    assert armed["event"] == SUPERVISOR and armed["partition"] == switch["partition"] == 2
    assert armed["operation"] == 70 and armed["status"] == 0
    assert switch["event"] == SWITCH and (switch["operation"], switch["state"]) == (153, 21)
    assert sleep["event"] == "native peer timer wait" and sleep["remaining_q32"] == 5 << 32
    assert sleep["handle"] == armed["handle"] == switch["handle"] == earlier["handle"]


def check_peer_service(rows):
    lookup, = matching(rows, LOOKUP, partition=24, name="romchf_service")
    assert lookup["response_word"] == 0 and lookup["handle"] == 200
    send, reply = matching(rows, "native single-page service copy")
    assert send["task"] == reply["worker"] == lookup["task"]
    assert send["worker"] == reply["task"] and (send["tx"], send["rx"]) == (reply["rx"], reply["tx"])
    assert (send["reply"], send["advance"], send["length"], send["declared"]) == (0, 32, 20, 20)
    assert (reply["reply"], reply["advance"], reply["length"], reply["declared"]) == (1, 16, 280, 280)
    assert rows.index(lookup) < rows.index(send) < rows.index(reply)
    for handle, count in ((131, 64), (197, 512), (199, 32)):
        calls = matching(rows, SUPERVISOR, partition=24, handle=handle, operation=88)
        assert len(calls) == count and all(r["status"] == 0 for r in calls)


def check(previous, rows, extended):
    end = next(i + 1 for i, row in enumerate(rows)
               if row["event"] == "native peer timer wait" and row["handle"] == 45
               and row["remaining_q32"] == 5 << 32)
    check_poll(previous, rows[:end])
    if extended:
        check_peer_service(rows[end:])
    else:
        assert end == len(rows)
    check_buffer(rows)
    check_logs(rows, 3 if extended else 2)
    check_health(previous, rows, 30 if extended else 27)


def controls(previous, rows, extended):
    probes = [(event, field, {}) for event, field in (
        (TRANSFER, "first"), (TRANSFER, "rx"), (CLEAR, "length"),
        ("log open result", "result"), ("log open branch", "extent"),
        (PREPARED, "command"), (BRANCH, "result"), (PENDING, "timer"),
        ("PJFS request payload captured", "size"))]
    if extended:
        probes.extend([(COMPLETED, "second_bytes", {"second_bytes": 2048}),
                       ("native single-page service copy", "rx", {"reply": 1, "length": 280}),
                       ("log open result", "result", {"index": 2})])
        for before, after in CHANGED_PREFIXES.values():
            frames = matching(rows, RESUME, task=previous[-1]["task"])
            pair, = [(a, b) for a, b in zip(frames, frames[1:])
                     if (a["prefix"], b["prefix"]) == (before, after)]
            for frame in pair:
                altered = rows.copy()
                i = next(j for j, r in enumerate(rows) if r is frame)
                altered[i] = dict(frame, prefix=frame["prefix"] ^ 0x02000000)
                try:
                    check_health(previous, altered, 30)
                except AssertionError:
                    continue
                raise AssertionError("Accepted an altered HEALTH dispatch prefix")
    for event, field, where in probes:
        altered = rows.copy()
        record = matching(rows, event, **where)[0]
        i = next(j for j, row in enumerate(rows) if row is record)
        altered[i] = dict(rows[i], **{field: rows[i][field] + 1})
        try:
            check(previous, altered, extended)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {event} field {field}")


if __name__ == "__main__":
    extended = "--through-log-open" in sys.argv
    paths = [Path(s) for s in sys.argv[1:] if s != "--through-log-open"]
    assert len(paths) <= 1
    previous = load_rows(SPLIT)
    expected = load_rows(POLL) + (load_rows(LOG) if extended else [])
    observed = after_split(paths[0]) if paths else expected
    check(previous, observed, extended)
    assert observed == expected
    controls(previous, observed, extended)
    print(f"Verified {len(observed)} events through HEALTH wait {30 if extended else 27} and the STACKVAS five-second sleep.")
