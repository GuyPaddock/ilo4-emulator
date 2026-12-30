"""Compare the populated NetworkService path with its unresolved naming control."""

from pathlib import Path
import sys

from check_stack_naming_trace import (
    LOOKUP, check_queue, check_registration, controls, read_log, verify_start,
)
from check_volume_stack import (
    AWAKE, ELAPSED, EXPECTED as STACK, HEALTH, INTERVAL, PENDING, PREVIOUS, RESUME,
    RETRIES, SAMPLE, WAKE, Rows, after_submission, check as check_stack,
    check_lookup_wait, load_rows, matching, ordered, single,
)

EXPECTED = STACK.with_name("volume-naming.ndjson.gz")
REQUEST = "NetworkService request delivered"
REPLY = "NetworkService reply delivered"
QUEUED = "network request queued"


def check_wake(reference: dict, wait: dict, rows: Rows) -> dict:
    """Link the sleeping HEALTH task to its retained index and wake.

    Args:
        reference: Table at STACKVAS selection.
        wait: Earlier pending timer.
        rows: Events in this interval.
    """
    sample = single(rows, SAMPLE, task=HEALTH, stage="network wake")
    wake = single(rows, ELAPSED, task=HEALTH)
    ordered(rows, sample, wake)
    assert sample["counter"] == wake["counter"]
    assert all(sample[k] == reference[k] for k in ("table", "registers", "first", "count", "offsets"))
    assert all(wake[k] == wait[k] for k in ("timer", "deadline", "attempt", "frame"))
    assert 0 <= wake["now"] - wait["deadline"] <= 4295
    return wake


def check_control(reference: dict, wait: dict, rows: Rows) -> None:
    """Verify that missing naming replies leave HEALTH retrying.

    Args:
        reference: Released table before the fork.
        wait: Outstanding HEALTH timer at the fork.
        rows: Unassisted schedule from the parent resume.
    """
    pending = matching(rows, PENDING, task=HEALTH)
    assert [x["attempt"] for x in pending] == [71, 72] and pending[-1] is rows[-1]
    start = 0
    for following in pending:
        end = rows.index(following)
        turn = rows[start:end]
        wake = check_wake(reference, wait, turn)
        assert following["timer"] == wait["timer"] and following["descriptor"] == wait["descriptor"]
        assert following["now"] == wake["now"] and following["deadline"] - wake["now"] == INTERVAL
        check_lookup_wait(turn, HEALTH, wait["attempt"], wait["timer"], wait["descriptor"],
                          wake["counter"], wait["frame"][1], synchronous=False, handoff="peer")
        start, wait = end + 1, following


def check_worker(rows: Rows, child: dict) -> None:
    """Account for the restarted worker and both kinds of unfinished exchange.

    Args:
        rows: Isolated naming continuation.
        child: Scheduled service worker.
    """
    worker = child["task"]
    registration = check_registration(rows, child)
    linked = matching(rows, LOOKUP, name="NetworkService")
    clients = {x["task"]: x for x in linked}
    queued = matching(rows, QUEUED)
    assert len(queued) == 19 and len(clients) == len(linked) == 22
    assert len({x["reference"] for x in linked}) == len(linked)
    for link in linked:
        ordered(rows, registration, link)
        assert link["response_word"] == 0 and link["target"] == queued[0]["endpoint"]
    waiting = check_queue(rows, clients, queued[0])
    sntp = single(linked, LOOKUP, partition=31)
    assert waiting == {sntp["task"]: queued[-1]["request"]}
    requests, replies = matching(rows, REQUEST), matching(rows, REPLY)
    assert len(requests) == 27 and len(replies) == 26
    assert set(clients) == {x["sender"] for x in requests} | set(waiting)
    for i, request in enumerate(requests):
        client = clients[request["sender"]]
        ordered(rows, client, request)
        assert request["first"] == 316 and request["length"] == 860
        assert request["receiver"] == worker and request["destination"] == requests[0]["destination"]
        if i:
            ordered(rows, replies[i - 1], request)
        if i == len(replies):
            assert client["partition"] == 3
            break
        reply = replies[i]
        ordered(rows, request, reply)
        assert (reply["sender"], reply["receiver"]) == (worker, client["task"])
        assert (reply["tx"], reply["rx"]) == (request["rx"], request["tx"])
        assert reply["destination"] == request["source"] + 32 and request["destination"] == reply["source"] + 32
        assert reply["length"] == reply["first"] == 860
        assert request["pages"] == (4 if i in (10, 22) else 3)
        assert reply["pages"] == (4 if i == 10 else 3)
        pos = rows.index(reply)
        for op, action in ((106, rows[pos - 1]), (66, rows[pos + 1])):
            assert (action["operation"], action["handle"], action["status"], action["r3"]) == (op, 107, 0, reply["source"])
    buffers = matching(rows, "network worker separate buffer", task=worker)
    assert [(r["length"], r["output"]) for r in buffers] == [
        (24, False), (8192, True), (32, False), (8192, True), (24, False), (8192, True),
    ]
    assert all(r["handle"] == 116 for r in buffers)
    first, second = matching(rows, "supervisor restart", task=worker, operation=185)
    assert first["next_r3"] == second["prior_r3"]
    assert (first["prior_r3"], first["next_r3"], second["next_r3"]) == (0xA5D4, 0xA600, 0xA623)
    same = single(rows, "native same-task restart", task=worker, operation=185)
    switched = single(rows, "native task switch", task=worker, operation=185)
    ordered(rows, buffers[3], first, same, second, switched, buffers[4])
    assert same["next_task"] == worker != switched["next_task"]


def verify_pair(cases: Rows, previous: Rows) -> None:
    """Require the queued HEALTH send, reply and return before the SNTP lookup.

    Args:
        cases: Two naming reports and the control schedule.
        previous: Populated schedule ending at STACKVAS selection.
    """
    branch, control, schedule = cases
    assert [x["case"] for x in cases] == ["isolated", "control", "schedule"]
    assert branch["start"] == control["start"] == 274745 and "events" not in control
    parent = single(previous, AWAKE, attempt=70)["task"]
    wait = single(previous, PENDING, task=HEALTH, attempt=70)
    original, rows = schedule["events"], branch["events"]
    check_control(previous[-1], wait, original)
    child = verify_start(branch, control, original, parent)
    check_worker(rows, child)
    wake = check_wake(previous[-1], wait, rows)
    network, queue, sntp = matching(rows, LOOKUP, task=HEALTH)
    assert [(x["name"], x["response_word"]) for x in (network, queue, sntp)] == [
        ("NetworkService", 0), ("BB_VCOM_MSG_Q", 138), ("SNTPService", 138),
    ]
    assert network["descriptor"] == wait["descriptor"] and network["handle"] == 97
    read = single(rows, "HEALTH network retry instruction", task=HEALTH, pc=0x18818BC)
    assert read["count"] == 70 and read["result"] == 0
    queued = single(rows, QUEUED, task=HEALTH, handle=network["handle"])
    request = single(rows, REQUEST, sender=HEALTH)
    reply = single(rows, REPLY, receiver=HEALTH)
    assert queued["request"] == request["tx"] == reply["rx"]
    assert request["sha256"] == matching(rows, REQUEST)[0]["sha256"]
    assert reply["sha256"] == matching(rows, REPLY)[0]["sha256"]
    resume, returned, switch, last = rows[-4:]
    ordered(rows, wake, network, read, queue, queued, request, reply, resume, returned, switch, sntp)
    assert resume["event"] == RESUME and resume["entry"] == returned["pc"]
    assert returned["event"] == "HEALTH event client instruction" and returned["r0"] == 0
    assert resume["task"] == returned["task"] == switch["task"] == HEALTH
    assert (switch["event"], switch["operation"], switch["handle"]) == ("native task switch", 152, 5)
    assert last is sntp and not matching(rows, PENDING)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(STACK)
    check_stack(load_rows(RETRIES), previous)
    cases = load_rows(EXPECTED)
    if len(sys.argv) == 2:
        path = Path(sys.argv[1])
        actual = read_log(path)
        assert actual == cases[:2]
        assert after_submission(path, load_rows(PREVIOUS)) == (
            load_rows(WAKE) + load_rows(RETRIES) + previous + cases[2]["events"]
        )
    verify_pair(cases, previous)
    count = controls(cases, previous, verify_pair)
    print(f"Verified control wait 72, 26 replies, HEALTH's return through SNTP lookup and {count} mutations.")
