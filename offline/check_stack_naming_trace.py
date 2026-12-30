"""Compare paired STACKVAS observations at the HEALTH wait-67 checkpoint."""

from pathlib import Path
import hashlib
import json
import sys

from check_event_delivery import load_rows
from check_health_network_wait import LOOKUP, RESUME, SUPERVISOR, matching
from check_rom_trace import EXPECTED as ROM

EXPECTED = ROM.with_name("stack-naming.ndjson.gz")
LABEL = "STACK_NAMING "


def read_log(path):
    with path.open() as stream:
        return [json.loads(line[len(LABEL):]) for line in stream if line.startswith(LABEL)]


def verify_pair(cases, previous):
    branch, control = cases
    assert (branch["case"], control["case"]) == ("isolated", "control")
    assert branch["start"] == control["start"] == 255762 and "events" not in control
    woke, = matching(previous, "STACKVAS startup sleep resumed")
    assert woke["attempt"] == 67
    parent = woke["task"]
    original = previous[previous.index(woke) + 1:]
    child = verify_start(branch, control, original, parent)
    check_service(branch["events"], child, previous)


def verify_start(branch: dict, control: dict, original: list[dict], parent: int) -> dict:
    """Compare the two naming paths through activation of the native worker.

    Args:
        branch: Isolated naming case.
        control: Unmodified naming observations.
        original: Control schedule beginning at the parent resume.
        parent: Task selected at the end of the startup sleep.
    """
    rows = branch["events"]
    active = original[0]
    assert active["event"] == RESUME and active["task"] == parent and active["partition"] == 2
    assert rows[0] == active
    before, after = control["observations"], branch["observations"]
    first, = matching(before, "iLOService request")
    through = before.index(first) + 1
    assert before[:through] == after[:through]
    assert first["command"] == 29 and first["lr"] == 0x1EEFC
    assert first["prefix"] == active["prefix"]
    assert all(row["task"] == parent for row in before[:through])
    read, = matching(before, "configuration read request")
    result, = matching(before, "configuration read return")
    assert before.index(read) < before.index(result) < before.index(first)
    assert (read["length"], read["handle"], read["driver"]) == (608, 53, 0x200F20A4)
    read_op, = matching(original, SUPERVISOR, partition=2, operation=178, handle=read["handle"])
    assert read_op["status"] == result["status"] == 0
    assert result["flags"] == [0x4F83, 0x4FA2]
    calls = matching(original, LOOKUP, task=parent, name="iLOService")
    assert [r["response_word"] for r in calls] == [138, 138]
    assert not matching(before, "isolated iLOService reply")
    assert not matching(before, "network worker constructor")
    assert not matching(rows, LOOKUP, task=parent, name="iLOService")
    requests = matching(after, "iLOService request")
    replies = matching(after, "isolated iLOService reply")
    assert [(r["command"], r["lr"]) for r in requests] == [(29, 0x1EEFC), (1, 0x1ED48)]
    assert [(r["command"], r["first_word"], r["transport"]) for r in replies] == [(29, 0, 0), (1, 3, 0)]
    assert replies[0]["reply"] == hashlib.sha256(bytes(268)).hexdigest()
    for request, reply in zip(requests, replies, strict=True):
        assert after[after.index(request) + 1] == reply
    prepared, = matching(after, "network name record prepared")
    assert after.index(replies[-1]) < after.index(prepared)
    assert read["pc"] == 0x101A8 and result["pc"] == 0x108EC
    assert result["raw_sha256"] == result["default_sha256"] != result["sha256"]
    frames = matching(before, "directory call frames")
    assert len(frames) == 2
    for frame in frames:
        assert frame["returns"][-5:] == [0x1EEFC, 0x10928, 0x125FC, 0x126A8, 0x17A3EE4]
    assert not matching(after, "directory call frames")
    assert prepared["name"] == "ILO"
    assert prepared["changed"] == [19, *range(124, 139), 315, 420, 421, 422]
    store, = matching(after, "simulated network storage return")
    assert store["status"] == 0 and store["before"] != store["after"]
    assert len(store["copies"]) == 2 and store["copies"][0] == store["copies"][1]
    constructor, = matching(after, "network worker constructor")
    assert after.index(prepared) < after.index(store) < after.index(constructor)
    assert (constructor["entry"], constructor["priority"], constructor["stack_bytes"]) == (0x12570, 127, 16384)
    child, = matching(rows, "cold startup peer scheduled", name="VascomMsgSvcNw")
    assert child["entry"] == constructor["entry"]
    activation, = matching(rows, SUPERVISOR, partition=2, operation=54, handle=child["handle"])
    assert activation["status"] == 0 and rows.index(activation) < rows.index(child)
    assert not matching(original, "cold startup peer scheduled", name=child["name"])
    assert not matching(original, "NetworkService registration reply")
    return child


def check_registration(rows: list[dict], child: dict) -> dict:
    """Verify native queue publication and the following endpoint transfer.

    Args:
        rows: Events since the parent resumed.
        child: Worker activation record.
    """
    worker = child["task"]
    positions = {id(row): i for i, row in enumerate(rows)}

    def index(row):
        return positions[id(row)]

    start = matching(rows, RESUME, task=worker)[0]
    assert start["entry"] == child["entry"] and start["partition"] == 2
    offered, = matching(rows, "service queue registration submitted", name="NetworkService_queue")
    queue, = matching(rows, "service queue registration reply", name=offered["name"])
    submitted, = matching(rows, "NetworkService registration submitted")
    registration, = matching(rows, "NetworkService registration reply")
    assert offered["task"] == queue["task"] == submitted["task"] == registration["task"] == worker
    assert index(child) < index(start) < index(offered) < index(queue) < index(submitted) < index(registration)
    assert registration["transferred"] == 1 and queue["response_word"] == registration["response_word"] == 0
    assert submitted["name"] == registration["name"] == "NetworkService"
    assert registration["cursor"] == submitted["descriptor"] + 32
    return registration


def check_service(rows, child, previous):
    worker = child["task"]
    positions = {id(row): i for i, row in enumerate(rows)}

    def index(row):
        return positions[id(row)]

    registration = check_registration(rows, child)
    lookups = matching(rows, LOOKUP, name="NetworkService")
    failed = [r for r in lookups if index(r) < index(registration)]
    linked = [r for r in lookups if index(r) > index(registration)]
    assert len(failed) == 4 and all(r["response_word"] == 138 for r in failed)
    assert len(linked) == 17 and all(r["response_word"] == 0 for r in linked)
    pending, *later = matching(rows, "network request queued")
    assert all(r["target"] == pending["endpoint"] and r["handle"] > 0 for r in linked)
    assert len({r["reference"] for r in linked}) == len(linked)
    assert linked[1]["task"] == pending["task"] and linked[1]["handle"] == pending["handle"]
    assert pending["senders"] == [pending["task"]]
    assert rows[index(pending)-1]["next_task"] == worker
    requests = matching(rows, "NetworkService request delivered")
    replies = matching(rows, "NetworkService reply delivered")
    assert len(requests) == len(replies) == 18 and len(later) == 14
    assert index(requests[0]) < index(pending) < index(replies[0]) < index(requests[1])
    assert requests[1]["tx"] == pending["request"] and requests[1]["sender"] == pending["task"]
    assert requests[0]["sha256"] == requests[1]["sha256"] != requests[2]["sha256"]
    assert replies[0]["sha256"] == replies[1]["sha256"] != replies[2]["sha256"]
    clients = {r["task"]: r for r in linked}
    assert set(clients) == {r["sender"] for r in requests} and len(clients) == len(linked)
    for n, (request, reply) in enumerate(zip(requests, replies, strict=True)):
        client = clients[request["sender"]]
        if n:
            assert index(replies[n - 1]) < index(request)
        assert index(client) < index(request) < index(reply)
        assert request["sender"] == reply["receiver"] == client["task"]
        assert request["receiver"] == reply["sender"] == worker
        assert request["tx"] == reply["rx"] and request["rx"] == reply["tx"]
        assert request["source"] + 32 == reply["destination"]
        assert request["length"] == reply["length"] == reply["first"] == 860
        assert request["destination"] == reply["source"] + 32 == requests[0]["destination"]
        assert request["first"] == 316 and request["pages"] == reply["pages"] == (4 if n == 4 else 3)
        select, completed = rows[index(reply) - 1], rows[index(reply) + 1]
        assert (select["operation"], completed["operation"]) == (106, 66)
        assert select["r3"] == completed["r3"] == reply["source"]
        assert select["handle"] == completed["handle"] == 107
        assert select["status"] == completed["status"] == 0
    wait, = matching(previous, "HEALTH network timer pending", attempt=67)
    wake, = matching(rows, "HEALTH network timer elapsed", attempt=67)
    assert wake["timer"] == wait["timer"] and wake["deadline"] == wait["deadline"] == wake["now"]
    result, = [r for r in linked if r["task"] == wait["task"]]
    assert index(replies[2]) < index(wake) < index(result)
    assert linked[14] is result and result["task"] == wait["task"] == wake["task"]
    assert result["partition"] == 8 and result["descriptor"] == wait["descriptor"]
    switch = rows[index(result) - 1]
    assert switch["event"] == "native task switch" and switch["task"] == result["task"]
    assert switch["operation"] == 152 and switch["next_task"] != result["task"]
    resumed = matching(rows[index(result) + 1:], RESUME, task=result["task"])
    assert len(resumed) == 3
    read, = matching(rows[index(result) + 1:], "HEALTH network retry instruction", task=result["task"])
    assert index(resumed[0]) < index(read) < index(resumed[1])
    assert (read["pc"], read["count"], read["result"]) == (0x18818BC, 67, 0)
    assert requests[3]["sender"] == linked[2]["task"]
    assert index(read) < index(requests[3]) < index(later[0])
    waiting = check_queue(rows, clients, pending)
    assert not waiting
    health = result["task"]
    assert later[7]["task"] == requests[11]["sender"] == health
    assert index(resumed[1]) < index(later[7]) < index(requests[11])
    assert requests[11]["sha256"] == requests[0]["sha256"]
    assert replies[11]["sha256"] == replies[0]["sha256"]
    assert index(replies[11]) < index(resumed[2])
    # The SNTP partition has a reply, but has not yet run to consume it.
    sntp, = [client for client in linked if client["partition"] == 31]
    assert sntp["handle"] == 59 and replies[14]["receiver"] == sntp["task"]
    assert index(replies[11]) < index(replies[14]) < index(resumed[2])
    assert not matching(rows[index(replies[14]) + 1:], RESUME, task=sntp["task"])
    buffers = matching(rows, "network worker separate buffer", task=worker)
    assert [(r["length"], r["output"]) for r in buffers] == [(24, False), (8192, True), (32, False), (8192, True)]
    assert all(r["handle"] == 116 and r["local"] == 0x34744 for r in buffers)
    assert len({(r["request"], r["physical"]) for r in buffers}) == 1
    mac, = matching(rows, LOOKUP, name="IODMAC0", task=worker)
    assert (mac["response_word"], mac["handle"]) == (0, 118)
    assert index(requests[5]) < index(buffers[0]) < index(buffers[-1]) < index(mac) < index(replies[5])
    resume, returned, switch, lookup = rows[-4:]
    assert resume is resumed[2] and resume["entry"] == returned["pc"]
    assert returned["task"] == switch["task"] == lookup["task"] == health and returned["r0"] == 0
    assert switch["event"] == "native task switch" and (switch["operation"], switch["handle"]) == (152, 5)
    assert (lookup["event"], lookup["name"], lookup["response_word"]) == (LOOKUP, "SNTPService", 138)
    assert not matching(rows, "HEALTH network timer pending")


def check_queue(rows: list[dict], clients: dict, pending: dict) -> dict:
    """Return senders still waiting after accounting for native deliveries.

    Args:
        rows: Ordered worker and client events.
        clients: Successful NetworkService lookups by task.
        pending: First queue record identifying the server.
    """
    positions = {id(row): i for i, row in enumerate(rows)}
    waiting = {}
    for pos, event in enumerate(rows):
        if event["event"] == "network request queued":
            task = event["task"]
            client = clients[task]
            assert positions[id(client)] < pos and task not in waiting
            waiting[task] = event["request"]
            assert event["senders"] == sorted(waiting)
            assert event["handle"] == client["handle"] and event["server"] == pending["server"]
            assert event["endpoint"] == client["target"]
            switch = rows[pos - 1]
            assert switch["event"] == "native task switch" and switch["task"] == task
            assert (switch["state"], switch["operation"], switch["handle"]) == (21, 152, client["handle"])
        elif event["event"] == "NetworkService request delivered":
            queued = waiting.pop(event["sender"], None)
            assert rows[pos + 1]["operation"] == (59 if queued is not None else 152)
            if queued is not None:
                assert event["tx"] == queued
    return waiting


def controls(cases, previous, verify=verify_pair):
    # Corrupt an observation without changing the source firmware, then rerun
    # the semantic checks without relying on a byte-for-byte archive comparison.
    probes = (
        (1, "directory call frames", "returns", []),
        (0, "configuration read return", "flags", [0x80000000] * 2),
        (0, "isolated iLOService reply", "transport", 12),
        (0, "network name record prepared", "changed", [0]),
        (0, "simulated network storage return", "copies", ["a", "b"]),
        (0, "network worker constructor", "entry", 0),
        (0, "NetworkService registration reply", "transferred", 0),
        (0, "NetworkService request delivered", "first", 312),
        (0, "NetworkService reply delivered", "rx", 0),
        (0, "network request queued", "senders", []),
        (0, "HEALTH network timer elapsed", "deadline", 1),
        (0, LOOKUP, "target", 0),
        (0, "network worker separate buffer", "length", 0),
        (0, "NetworkService reply delivered", "sha256", "changed"),
        (0, "HEALTH event client instruction", "r0", 1),
        (0, LOOKUP, "response_word", 0),
    )
    for which, event, key, value in probes:
        case = cases[which]
        group = "observations" if matching(case["observations"], event) else "events"
        altered = case[group].copy()
        service = "NetworkService" if key == "target" else "SNTPService"
        pos = max(i for i, row in enumerate(altered) if row["event"] == event
                  and (event != LOOKUP or (row["partition"] == 8 and row["name"] == service))
                  and (key != "sha256" or row["receiver"] == altered[-1]["task"]))
        altered[pos] = {**altered[pos], key: value}
        trial = cases.copy()
        trial[which] = {**case, group: altered}
        try:
            verify(trial, previous)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted a changed {event} field {key}")
    return len(probes)


if __name__ == "__main__":
    assert len(sys.argv) in (1, 2)
    archive = load_rows(EXPECTED)
    actual = read_log(Path(sys.argv[1])) if len(sys.argv) == 2 else archive
    previous = load_rows(ROM)
    verify_pair(actual, previous)
    count = controls(actual, previous)
    assert actual == archive
    print(f"Verified the STACKVAS control, {len(actual[0]['events'])} exploratory events, "
          f"18 NetworkService exchanges, HEALTH's SNTPService lookup and {count} negative controls.")
