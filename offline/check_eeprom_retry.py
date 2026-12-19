"""Reconcile the original I²C transaction, cache retry and two STACKVAS callbacks."""

from pathlib import Path
import sys

from check_event_delivery import EXPECTED as DELIVERY, load_rows
from check_health_network_wait import ELAPSED, LOOKUP, PENDING, RESUME, SUPERVISOR
from check_peer_queue import EXPECTED as QUEUE, NETWORK, RETRY, after_network
from check_provider_receive_trace import matching

EXPECTED = QUEUE.with_name("health-eeprom-retry.ndjson.gz")
TRANSFER = "native single-page service copy"
CLIENT = "EEPROM cache client instruction"
ASYNC = "STACKVAS asynchronous transfer"
SWITCH = "native task switch"


def after_queue(path, previous):
    observed = after_network(path, load_rows(NETWORK))
    assert observed[:len(previous)] == previous
    return observed[len(previous):]


def check_transfer(pair, rows):
    client, server = pair["task"], pair["worker"]
    sender, receiver = pair["tx"], pair["rx"]
    start, = matching(rows, "EEPROM reply started")
    assert (start["client"], start["task"], start["receiver"], start["sender"]) == (client, server, sender, receiver)
    reply, retry = matching(rows, TRANSFER)
    assert (reply["task"], reply["worker"], reply["tx"], reply["rx"]) == (server, client, receiver, sender)
    assert (retry["task"], retry["worker"], retry["tx"], retry["rx"]) == (client, server, sender, receiver)
    assert (reply["reply"], reply["length"], reply["declared"], reply["advance"]) == (1, 1032, 1032, 16)
    assert (retry["reply"], retry["length"], retry["declared"], retry["advance"]) == (0, 1116, 1116, 32)
    assert reply["request_offset"] == 0
    returned, consumed, resubmit = matching(rows, CLIENT, task=client)
    assert returned["pc"] == 0x24D1C and returned["r0"] == 0
    assert returned["status_word"] == reply["status_word"] == 29
    assert returned["reply"] == reply["reply_address"]
    assert (consumed["pc"], consumed["r0"], consumed["remaining"]) == (0x17530, 29, 3)
    assert (resubmit["pc"], resubmit["r0"], resubmit["remaining"]) == (0x1752C, 2, 2)
    timer, = matching(rows, "timer blocked into idle", task=client)
    assert timer["remaining_q32"] == (1 << 32) // 20
    index = {id(row): i for i, row in enumerate(rows)}
    allocated, arm = rows[index[id(timer)] - 2:index[id(timer)]]
    assert allocated["event"] == arm["event"] == SUPERVISOR
    assert allocated["operation"] == 67 and arm["operation"] == 70
    assert allocated["status"] == arm["status"] == 0
    assert allocated["r3"] == arm["handle"] == timer["handle"]
    next_client, = matching(rows[index[id(timer)] + 1:index[id(resubmit)]], RESUME, task=client)
    assert next_client["entry"] == timer["resume"]
    completed, repost = rows[index[id(reply)] + 1:index[id(reply)] + 3]
    assert completed["operation"] == 66 and repost["operation"] == 59
    assert completed["handle"] == repost["handle"] and completed["status"] == repost["status"] == 0
    blocked = rows[index[id(retry)] + 1]
    assert (blocked["event"], blocked["operation"], blocked["state"]) == (SWITCH, 152, 21)
    assert (blocked["task"], blocked["next_task"]) == (client, server)
    order = [start, reply, completed, repost, returned, consumed, timer, next_client, resubmit, retry, blocked]
    positions = [index[id(r)] for r in order]
    assert positions == sorted(set(positions))


def check_network(previous, rows):
    wait = previous[-1]
    task = wait["task"]
    assert wait["event"] == PENDING and wait["attempt"] == 8
    wakes = matching(rows, ELAPSED, task=task)
    pending = matching(rows, PENDING, task=task)
    assert len(wakes) == len(pending) == 3
    index = {id(r): i for i, r in enumerate(rows)}
    first = 0
    for attempt, (wake, next_wait) in enumerate(zip(wakes, pending, strict=True), 8):
        end = index[id(next_wait)]
        part = rows[first:end]
        frame, = matching(part, RESUME, task=task)
        before, after = matching(part, RETRY, task=task)
        lookup, = matching(part, LOOKUP, task=task, name="NetworkService")
        assert (wake["attempt"], next_wait["attempt"]) == (attempt, attempt + 1)
        assert wake["frame"] == wait["frame"] == next_wait["frame"]
        assert wake["timer"] == wait["timer"] == next_wait["timer"]
        assert wake["now"] == wake["deadline"] == wait["deadline"] == next_wait["now"]
        assert next_wait["deadline"] - next_wait["now"] == 1 << 29
        assert frame["entry"] == wait["frame"][1]
        assert (before["pc"], before["count"], before["result"]) == (0x1881864, attempt - 1, 0)
        assert (after["pc"], after["count"], after["result"]) == (0x18818BC, attempt, 138)
        assert lookup["response_word"] == 138 and lookup["descriptor"] == next_wait["descriptor"] == wait["descriptor"]
        assert first <= index[id(wake)] < index[id(frame)] < index[id(before)] < index[id(lookup)] < index[id(after)] < end
        first, wait = end + 1, next_wait
    assert not matching(rows[first:], RESUME, task=task)


def check_stackvas(rows):
    aliased, = matching(rows, "aliased semaphore wait")
    worker, = matching(rows, "STACKVAS self operation 98")
    parent = aliased["task"]
    assert parent != worker["task"] and worker["selected"] == parent and worker["state"] == 5
    index = {id(row): i for i, row in enumerate(rows)}
    for row, operation, state in ((aliased, 153, 21), (worker, 98, 5)):
        switch = rows[index[id(row)] - 1]
        assert (switch["event"], switch["partition"], switch["state"]) == (SWITCH, 2, state)
        assert switch["operation"] == operation
        assert all(row[k] == switch[v] for k, v in (("task", "task"), ("selected", "next_task"), ("handle", "handle")))
    activation, = matching(rows, SUPERVISOR, partition=2, handle=worker["handle"], operation=54)
    assert activation["status"] == 0 and index[id(activation)] < index[id(aliased)] < index[id(worker)]
    transfers = matching(rows, ASYNC, task=parent)
    assert len(transfers) == 2 and len({r["request"] for r in transfers}) == 2
    assert len({r["server"] for r in transfers}) == 1
    for transfer in transfers:
        i = index[id(transfer)]
        assert i > index[id(worker)]
        sem, record, source = rows[i-3:i]
        assert sem["operation"] == 85 and record["operation"] == 63
        assert sem["status"] == record["status"] == 0
        assert record["r3"] == transfer["handle"]
        assert source["event"] == "native InetServer request page" and source["task"] == parent
        assert source["request"] == transfer["request"] and source["server"] == transfer["server"]
        assert transfer["cursor"] == (source["address"] & 0x1FFFFFF) + 80
        entry, release, resumed, acquire = rows[i+1:i+5]
        assert entry["event"] == "provider callback entry" and entry["task"] == parent
        assert (entry["operation"], entry["handle"], entry["pc"]) == (60, record["r3"], 0x17A3F04)
        assert resumed["event"] == "provider callback return" and resumed["task"] == parent
        assert resumed["operation"] == 168 and resumed["sp"] == entry["saved_sp"] and resumed["pc"] == entry["resume"]
        assert (release["operation"], acquire["operation"]) == (88, 153)
        assert release["handle"] == acquire["handle"] == sem["r3"]
        assert release["status"] == acquire["status"] == 0
    assert rows[-1]["event"] == SWITCH and rows[-1]["task"] == parent


def check_controls(pair, previous, rows):
    for label, field in (("EEPROM reply started", "sender"), (TRANSFER, "status_word"),
                         (CLIENT, "r0"), (CLIENT, "reply"), (RETRY, "count"),
                         ("STACKVAS self operation 98", "state"), (ASYNC, "cursor"),
                         ("provider callback return", "sp")):
        i = next(i for i, r in enumerate(rows) if r["event"] == label)
        changed = rows.copy()
        changed[i] = dict(rows[i], **{field: rows[i][field] + 1})
        try:
            check_transfer(pair, changed)
            check_network(previous, changed)
            check_stackvas(changed)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {label} field {field}")


if __name__ == "__main__":
    pair, = matching(load_rows(DELIVERY), "I2C request at provider tick wait")
    previous = load_rows(QUEUE)
    expected = load_rows(EXPECTED)
    observed = after_queue(Path(sys.argv[1]), previous) if len(sys.argv) == 2 else expected
    check_transfer(pair, observed)
    check_network(previous, observed)
    check_stackvas(observed)
    assert observed == expected
    check_controls(pair, previous, observed)
    print("Verified the EEPROM reply and retry, three HEALTH wakes and both STACKVAS asynchronous callbacks.")
