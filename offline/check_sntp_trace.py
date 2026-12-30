"""Check the two task continuations after the first HEALTH SNTPService lookup."""

from collections.abc import Callable
import json
from pathlib import Path
import sys

from check_event_delivery import load_rows
from check_health_network_wait import LOOKUP, RESUME, SUPERVISOR, matching
from check_stack_naming_trace import EXPECTED as NAMING

EXPECTED = NAMING.with_name("sntp-start.ndjson.gz")
LABEL = "SNTP_START "
SWITCH = "native task switch"
Rows = list[dict]
Position = Callable[[dict], int]


def read_log(path):
    with path.open() as stream:
        result, = (json.loads(line[len(LABEL):]) for line in stream if line.startswith(LABEL))
    return result


def check(previous, rows):
    lookup = previous[-1]
    assert (lookup["event"], lookup["name"], lookup["response_word"]) == (LOOKUP, "SNTPService", 138)
    health = lookup["task"]
    assert previous[-2]["task"] == health and previous[-2]["event"] == SWITCH
    assert rows[0]["event"] == RESUME and rows[0]["task"] == previous[-2]["next_task"]
    client, = matching(previous, LOOKUP, name="NetworkService", partition=31, response_word=0)
    sntp = client["task"]
    delivered, = matching(previous, "NetworkService reply delivered", receiver=sntp)
    assert delivered["length"] == 860
    assert not matching(previous[previous.index(delivered) + 1:], RESUME, task=sntp)
    first_sntp = matching(rows, RESUME, task=sntp)[0]
    handoff = matching(previous, SWITCH, task=sntp, handle=client["handle"])[-1]
    assert handoff["state"] == 21 and handoff["resume"] == first_sntp["entry"]
    positions = {id(r): i for i, r in enumerate(rows)}

    def index(row):
        return positions[id(row)]

    registered, = matching(rows, "SNTPService registration reply")
    check_startup(rows, sntp, first_sntp, registered, index)
    check_retries(previous, rows, lookup, registered, index)
    check_messages(rows, "SNTPService", registered["task"], health, index)
    check_chif(rows, index)
    log, = matching(rows, "LogService reply delivered")
    check_messages(rows, "LogService", log["sender"], health, index)
    check_peers(rows, index)


def check_chif(rows, index):
    """Locate the candidate provider at the boundary without assuming it publishes SMIF."""
    link, = matching(rows, LOOKUP, partition=11, name="SNTPService", response_word=0)
    task = link["task"]
    first, second = matching(rows, "SNTPService request queued", task=task)
    request, = matching(rows, "SNTPService request delivered", sender=task)
    reply, = matching(rows, "SNTPService reply delivered", receiver=task)
    assert first["handle"] == second["handle"] == link["handle"] == 74
    assert index(link) < index(first) < index(request) < index(reply) < index(second)
    assert (request["length"], reply["length"]) == (8, 548)
    assert not matching(rows[index(second) + 1:], RESUME, task=task)
    queries = matching(rows, LOOKUP, name="smif_service")
    assert sorted(r["partition"] for r in queries) == [7] * 3 + [8] + [22] * 3 + [34] * 3
    assert all(r["response_word"] == 138 for r in queries)


def check_startup(rows, parent, resumed, registered, index):
    calls = matching(rows, "partition 31 filesystem request", task=parent)
    assert len(calls) == 15 and index(resumed) < index(calls[0])
    for i, file in enumerate(("sntpsdn0.bin", "sntpsdn1.bin", "tz.bin")):
        group = calls[5 * i:5 * i + 5]
        assert [r["command"] for r in group] == [8, 8, 13, 4, 9]
        assert [r["path"] for r in group] == ["i:/vol0/cfg/" + file] * 2 + [""] * 3
    sizes = matching(rows, "PJFS request payload captured", task=parent)
    assert [r["size"] for r in sizes] == [272, 272, 144]
    build, = matching(rows, "SNTP worker constructor")
    assert build["task"] == parent and build["pc"] == 0x11724
    assert (build["priority"], build["stack_bytes"], build["entry"], build["output"]) == (127, 8192, 0x115C0, 0x42BD8)
    child, = matching(rows, "cold startup peer scheduled", name="VascomSNTP")
    worker = child["task"]
    assert worker != parent and child["handle"] == 68 and child["entry"] == build["entry"]
    activation, = matching(rows, SUPERVISOR, partition=31, operation=54, handle=child["handle"])
    assert activation["status"] == 0
    start = matching(rows, RESUME, task=worker)[0]
    assert start["entry"] == child["entry"] and start["partition"] == 31
    entry, = matching(rows, "SNTP service entry", task=worker)
    assert (entry["pc"], entry["handler"], entry["request"], entry["reply"]) == (0x1881164, 0x11288, 280, 548)
    assert index(calls[-1]) < index(build) < index(activation) < index(child) < index(start) < index(entry)
    trace = matching(rows, "SNTP startup instruction")
    assert [(r["task"], r["pc"], r["r0"]) for r in trace] == [
        (parent, 0x116F0, 0), (parent, 0x11728, 0), (parent, 0x11740, 0), (worker, 0x115C0, 0)]
    queue, = matching(rows, "service queue registration submitted", name="SNTPService_queue", task=worker)
    bound, = matching(rows, "service queue registration reply", name=queue["name"], task=worker)
    removed, = matching(rows, "service name removal reply", name="SNTPService", task=worker)
    sent, = matching(rows, "SNTPService registration submitted", task=worker)
    assert index(entry) < index(queue) < index(bound) < index(removed) < index(sent) < index(registered)
    assert (queue["source"], queue["mutex"], queue["ready"]) == (72, 74, 75)
    assert bound["cursor"] == queue["descriptor"] + 64 and removed["response_word"] == 138
    assert registered["task"] == worker and registered["transferred"] == 1
    assert registered["cursor"] == sent["descriptor"] + 32
    assert bound["response_word"] == registered["response_word"] == 0
    thread, = matching(rows, "cold startup peer scheduled", name="sntp")
    assert thread["task"] not in (parent, worker) and thread["entry"] == 0x109F8


def check_retries(previous: Rows, rows: Rows, first: dict, registration: dict,
                  index: Position, *, waits: int = 3) -> None:
    """Follow each failed lookup through its descriptor read, timer and retry.

    Args:
        previous: Preceding NetworkService schedule.
        rows: Events following the first SNTP lookup.
        first: First directory result from the preceding schedule.
        registration: Native publication of the service.
        index: Event positions by identity.
        waits: Number of failed lookups expected for this platform schedule.
    """
    health = first["task"]
    prior, = matching(previous, "HEALTH network timer elapsed", task=health)
    lookups = [first] + matching(rows, LOOKUP, task=health, name="SNTPService")
    assert [r["response_word"] for r in lookups] == [138] * waits + [0]
    assert lookups[-1]["handle"] == 98 and len({r["descriptor"] for r in lookups}) == 1
    reads = matching(rows, "runtime lookup result read", task=health)
    pending = matching(rows, "HEALTH SNTP timer pending", task=health)
    elapsed = matching(rows, "HEALTH SNTP timer elapsed", task=health)
    armed = matching(rows, "runtime lookup timer armed", task=health)
    code = matching(rows, "HEALTH SNTP retry instruction", task=health)
    assert len(pending) == waits and len(code) == 2 * waits + 1
    for i, (read, arm, wait, wake) in enumerate(zip(reads, armed, pending, elapsed, strict=True)):
        compare, after_wait = code[2 * i:2 * i + 2]
        assert (compare["pc"], compare["result"], compare["count"]) == (0x18818BC, 138, i)
        assert (after_wait["pc"], after_wait["result"], after_wait["count"]) == (0x1881864, 0, i)
        assert read["pc"] == 0x17A3544 and read["response_word"] == 138
        assert read["local"] == wait["descriptor"] + 20 == first["descriptor"] + 20
        assert index(read) < index(compare) < index(arm) < index(wait) < index(wake)
        assert index(wake) < index(after_wait) < index(lookups[i + 1]) < index(code[2 * i + 2])
        assert arm["handle"] == 66 and arm["record"] == wait["timer"] == wake["timer"] == prior["timer"]
        assert wait["frame"] == wake["frame"] and wait["attempt"] == wake["attempt"] == i + 1
        assert wait["deadline"] == wake["deadline"] == wake["now"]
        assert wait["deadline"] - wait["now"] == arm["remaining_q32"] == 1 << 29
        assert wake["counter"] - arm["board_counter"] == 125000
    assert index(pending[-1]) < index(registration) < index(elapsed[-1])
    assert all(r["name"] == 0x8A58C for r in code)
    assert (code[-1]["pc"], code[-1]["result"], code[-1]["count"]) == (0x18818BC, 0, waits)
    assert index(code[-1]) < index(matching(rows, "SNTPService request queued", task=health)[0])


def check_messages(rows: Rows, name: str, worker: int, health: int, index: Position) -> None:
    """Check the empty-table queue depths and switch at the SMIF boundary.

    Args:
        rows: Continuation ending at the SMIF lookup.
        name: Published directory name.
        worker: Receiving worker task.
        health: Initial HEALTH task.
        index: Event positions by identity.
    """
    network_time = name == "SNTPService"
    linked = matching(rows, LOOKUP, name=name, response_word=0)
    assert len(linked) == (11 if network_time else 1)
    count, waiting, active, completed = check_transfers(rows, name, worker, health, index)
    assert active is not None and active["sender"] != health
    if not network_time:
        assert count == 2 and not completed and not waiting
        return
    assert count == 17 and len(waiting) == 5 and health not in waiting
    check_returns(rows, health, completed, index)
    switch, last = rows[-2:]
    assert switch["event"] == SWITCH and (switch["operation"], switch["handle"]) == (152, 5)
    assert switch["task"] == last["task"] == health and switch["next_task"] != health
    assert (last["event"], last["name"], last["response_word"]) == (LOOKUP, "smif_service", 138)


def check_transfers(
    rows: Rows, name: str, worker: int, health: int, index: Position, *, log_handle: int = 283,
) -> tuple[int, dict[int, int], dict | None, list[tuple[dict, dict]]]:
    """Pair queued and direct calls without assuming every delivered call completed.

    Args:
        rows: Ordered events including service bindings.
        name: SNTPService or LogService.
        worker: Receiver of client requests.
        health: Task whose completed calls should be returned.
        index: Event positions by identity.
        log_handle: LogService receive handle on the chosen schedule.

    Returns:
        Delivery count, waiting senders, current request and completed HEALTH pairs.
    """
    network_time = name == "SNTPService"
    linked = matching(rows, LOOKUP, name=name, response_word=0)
    clients = {r["task"]: r for r in linked}
    assert len(clients) == len(linked) and len({r["target"] for r in linked}) == 1
    waiting, hashes = {}, {}
    active = None
    completed = []
    count = 0
    for pos, r in enumerate(rows):
        if r["event"] == name + " request queued":
            task = r["task"]
            assert task in clients and task not in waiting and index(clients[task]) < pos
            assert r["endpoint"] == clients[task]["target"] and r["handle"] == clients[task]["handle"]
            switch = rows[pos - 1]
            assert (switch["event"], switch["task"], switch["handle"]) == (SWITCH, task, r["handle"])
            assert (switch["operation"], switch["state"]) == (152, 21)
            waiting[task] = r["request"]
            assert r["senders"] == sorted(waiting)
        if r["event"] == name + " request delivered":
            assert active is None and r["receiver"] == worker
            client = r["sender"]
            assert client in clients and index(clients[client]) < pos
            queued = waiting.pop(client, None)
            if queued is not None:
                assert queued == r["tx"]
            assert rows[pos + 1]["operation"] == (59 if queued else 152)
            assert r["pages"] == 2 and r["length"] in ((8, 148) if network_time else (280,))
            if network_time:
                assert r["sha256"] == hashes.setdefault(("send", r["length"]), r["sha256"])
            active = r
            count += 1
        if r["event"] == name + " reply delivered":
            assert active and active["sender"] == r["receiver"] and r["sender"] == worker
            assert (r["rx"], r["tx"]) == (active["tx"], active["rx"])
            assert r["destination"] == active["source"] + 32 and active["destination"] == r["source"] + 32
            assert r["length"] == {8: 548, 148: 148, 280: 280}[active["length"]] and r["pages"] == 2
            select, sent = rows[pos - 1], rows[pos + 1]
            assert (select["operation"], sent["operation"]) == (106, 66)
            assert select["handle"] == sent["handle"] == (71 if network_time else log_handle)
            assert select["status"] == sent["status"] == 0 and select["r3"] == r["source"] == sent["r3"]
            if network_time:
                assert r["sha256"] == hashes.setdefault(("reply", r["length"]), r["sha256"])
            if r["receiver"] == health:
                completed.append((active, r))
            active = None
    return count, waiting, active, completed


def check_returns(rows: Rows, health: int, completed: list[tuple[dict, dict]], index: Position) -> None:
    """Require HEALTH to resume successfully for each reply.

    Args:
        rows: Service schedule including caller returns.
        health: Initial HEALTH task.
        completed: Its two paired SNTP exchanges.
        index: Event positions by identity.
    """
    assert [(a["length"], b["length"]) for a, b in completed] == [(8, 548), (148, 148)]
    queues = matching(rows, "SNTPService request queued", task=health)
    for n, (queue, (request, reply)) in enumerate(zip(queues, completed, strict=True)):
        assert index(queue) < index(request) < index(reply)
        stop = index(queues[n + 1]) if n == 0 else len(rows)
        resumed, = matching(rows[index(reply) + 1:stop], RESUME, task=health)
        returned = rows[index(resumed) + 1]
        assert returned["task"] == health and returned["pc"] == resumed["entry"] and returned["r0"] == 0


def check_peers(rows, index):
    board = matching(rows, "modeled peer board read")
    assert [(r["partition"], r["pc"], r["physical"], r["size"], r["value"]) for r in board] == [
        (29, 0x1FCC8, 0xC00000A0, 4, 0), (19, 0x15E68, 0xD1000000, 1, 0), (20, 0x226F0, 0xC00000A0, 4, 0)]
    invalid = matching(rows, SUPERVISOR, partition=29, handle=0)
    assert [(r["operation"], r["status"]) for r in invalid] == [(153, 16), (88, 16)]
    posted, = matching(rows, "xeplat receive posted before switch")
    drained, = matching(rows, "xeplat listener waiting after draining requests")
    assert index(posted) < index(drained) and posted["receiver"] == drained["receiver"]
    assert posted["task"] == drained["task"]
    child, = matching(rows, "cold startup peer scheduled", name="brownout")
    start, = matching(rows, "brownout worker activated")
    queue, = matching(rows, "brownout request queued")
    assert index(child) < index(start) < index(queue)
    assert start["entry"] == child["entry"] == 0x3E270 and child["handle"] == 86
    assert start["priority"] == queue["priority"] == 190 and queue["priorities"] == [1, 127, 190]
    assert queue["task"] == start["worker"] == child["task"] and queue["service"] == "GpioService"
    assert queue["task"] in queue["senders"] and len(queue["senders"]) == 3
    reads = matching(rows, "STACKVAS service clock sample")
    assert len(reads) == 56
    for i in range(0, len(reads), 4):
        group = reads[i:i + 4]
        assert [r["pc"] for r in group] == [0x2177C, 0x21780, 0x21790, 0x21794]
        assert [(r["physical"], r["size"]) for r in group] == [(0xC0000098, 4), (0xC000009C, 4)] * 2
        assert group[0]["value"] == group[2]["value"] and group[1]["value"] == group[3]["value"] == 0
    calls = matching(rows, "STACKVAS asynchronous buffer")
    transfers = matching(rows, "STACKVAS asynchronous transfer")
    callbacks = matching(rows, "provider callback entry", task=calls[0]["task"])
    returns = matching(rows, "provider callback return", task=calls[0]["task"])
    assert len(calls) == 26
    for call, sent, callback, returned in zip(calls, transfers, callbacks, returns, strict=True):
        assert index(call) < index(sent) < index(callback) < index(returned)
        assert call["request"] == sent["request"] and call["handle"] == sent["handle"] == callback["handle"]
        assert (call["local"], call["length"], sent["cursor"]) == (0x40AD8, 20, 0x417C0)
        assert callback["resume"] == returned["pc"] and callback["saved_sp"] == returned["sp"]


def controls(previous, rows):
    # Mutate a copy of one event at a time without using fixture equality.
    changes = (
        ("HEALTH SNTP retry instruction", "count", -1),
        ("runtime lookup result read", "local", 0),
        ("HEALTH SNTP timer pending", "deadline", 0),
        ("HEALTH SNTP timer elapsed", "timer", 0),
        ("partition 31 filesystem request", "path", "different"),
        ("SNTP worker constructor", "stack_bytes", 4096),
        ("SNTP service entry", "handler", 0),
        ("SNTPService registration reply", "transferred", 0),
        ("SNTPService request queued", "senders", []),
        ("SNTPService request delivered", "tx", 0),
        ("SNTPService reply delivered", "sha256", "changed"),
        ("LogService reply delivered", "length", 279),
        ("modeled peer board read", "physical", 0),
        ("brownout request queued", "priorities", [127, 127, 127]),
        ("STACKVAS asynchronous transfer", "cursor", 0),
        ("STACKVAS service clock sample", "value", -1),
        ("xeplat listener waiting after draining requests", "receiver", 0),
        (LOOKUP, "response_word", 0),
    )
    for name, key, value in changes:
        at = next(i for i, r in enumerate(rows) if r["event"] == name) if name != LOOKUP else len(rows) - 1
        mutated = rows.copy()
        mutated[at] = {**mutated[at], key: value}
        try:
            check(previous, mutated)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted a changed {name} field {key}")
    return len(changes)


if __name__ == "__main__":
    assert len(sys.argv) in (1, 2)
    previous = load_rows(NAMING)[0]["events"]
    archive = load_rows(EXPECTED)
    actual = read_log(Path(sys.argv[1])) if len(sys.argv) == 2 else archive
    check(previous, actual)
    count = controls(previous, actual)
    assert actual == archive
    print(f"Verified {len(actual)} events through two HEALTH SNTP replies, "
          f"the smif_service lookup and {count} negative controls.")
