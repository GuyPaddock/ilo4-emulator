"""Follow the populated SMIF caller while CHIF finishes its own SNTP calls.

The first SMIF result returns synchronously. The two CHIF runs differ only at
the synthetic board read and the resulting conditional call and page use.
"""

from pathlib import Path
import sys

from check_smif_trace import (
    SUPERVISOR, check_mapping, check_publication, check_retries, compare_inputs, read_log,
)
from check_sntp_trace import Position, check_transfers
from check_volume_naming import STACK
from check_volume_sntp import (
    EXPECTED as SNTP_TRACE, HEALTH, LOOKUP, RESUME, SAMPLE, SNTP, Rows,
    load_rows, matching, ordered, single,
)

EXPECTED = SNTP_TRACE.with_name("volume-smif.ndjson.gz")


def redact_xeplat(rows: Rows) -> None:
    """Keep lengths in place of xeplat bytes in a newly parsed schedule.

    Args:
        rows: Original cold observations to normalize in place.
    """
    for row in rows:
        for key, length in (("payload_hex", 12), ("reply_hex", 40)):
            if key in row:
                assert row["event"].startswith("xeplat ")
                field = key.removesuffix("_hex") + "_bytes"
                assert field not in row
                row[field] = len(bytes.fromhex(row.pop(key)))
                assert row[field] == length


def recording(path: Path) -> Rows:
    """Retain only lengths for xeplat transfers in each input branch.

    Args:
        path: Cold log with both CHIF input cases.

    Returns:
        The two schedules without local message bytes.
    """
    cases = read_log(path)
    for case in cases:
        redact_xeplat(case["events"])
    return cases


def check_caller(previous: Rows, rows: Rows, index: Position) -> None:
    """Distinguish successful transport from failed lookup and timer retries.

    Args:
        previous: Populated SNTP observations ending at SMIF.
        rows: Continuation during CHIF startup.
        index: Position of each event in the continuation.
    """
    first, reference = previous[-2:]
    assert (first["task"], first["name"], first["response_word"]) == (HEALTH, "smif_service", 138)
    assert reference["stage"] == "smif lookup"
    supervisor, caller, read = rows[:3]
    assert supervisor["event"] == SUPERVISOR and supervisor["partition"] == 8
    assert (supervisor["handle"], supervisor["operation"], supervisor["status"]) == (5, 152, 0)
    assert supervisor["r3"] == first["descriptor"] == read["local"] - 20
    assert caller["event"] == "HEALTH event client instruction" and caller["task"] == HEALTH
    assert caller["pc"] == supervisor["resume"] and caller["r0"] == 0
    assert read["event"] == "runtime lookup result read" and read["response_word"] == 138
    prior = matching(previous, "HEALTH SNTP timer elapsed", task=HEALTH)[-1]
    check_retries(rows, first, prior, index, waits=4)
    wakeups = matching(rows, "HEALTH SMIF timer elapsed", task=HEALTH)
    snapshots = matching(rows, SAMPLE, task=HEALTH)
    for sample, wake in zip(snapshots, wakeups, strict=True):
        assert sample["stage"] == "SMIF wake" and sample["counter"] == wake["counter"]
        assert index(sample) < index(wake)
        assert all(sample[key] == reference[key] for key in ("table", "first", "count", "offsets", "registers"))
    assert [x["counter"] for x in wakeups] == [reference["counter"] + n * 125000 for n in (1, 2, 3)]
    comparisons = matching(rows, "HEALTH SMIF retry instruction", task=HEALTH)
    assert all(x["name"] == 0x83CCC and x["result"] == 0 for x in comparisons[1::2])
    assert all(a["prefix"] == b["prefix"] for a, b in zip(comparisons[1::2], comparisons[2::2], strict=True))
    assert not matching(rows, "SMIF worker constructor") and not matching(rows, "SMIF service entry")


def check_chif(previous: Rows, rows: Rows, sample: int, index: Position) -> None:
    """Require CHIF's queued messages to finish before its native mappings.

    Args:
        previous: Populated SNTP schedule.
        rows: Events through the proposed device store.
        sample: Synthetic CHIF input.
        index: Position of each event.
    """
    failed = matching(previous, LOOKUP, partition=11, name=SNTP)
    link = single(rows, LOOKUP, partition=11, name=SNTP, response_word=0)
    task = link["task"]
    assert link["handle"] == 74 and [(x["task"], x["response_word"]) for x in failed] == [(task, 138)] * 2
    assert link["target"] == single(previous, LOOKUP, name=SNTP, task=HEALTH, response_word=0)["target"]
    worker = single(previous, "SNTPService registration reply")["task"]
    count, waiting, active, calls = check_transfers(rows, SNTP, worker, task, index)
    assert count == 18 and not waiting and active is None
    clients = {x["sender"] for x in matching(rows, "SNTPService request delivered")}
    assert len(clients) == 9
    for client in clients:
        requests = matching(rows, "SNTPService request delivered", sender=client)
        assert [x["length"] for x in requests] == [8, 148]
    assert [(a["length"], b["length"]) for a, b in calls] == [(8, 548), (148, 148)]
    first, second = matching(rows, "SNTPService request queued", task=task)
    (request, reply), (next_request, next_reply) = calls
    resumes = matching(rows, RESUME, task=task)
    initial = next(x for x in resumes if index(x) > index(reply))
    returned = next(x for x in resumes if index(x) > index(next_reply))
    pending = matching(rows, "HEALTH SMIF timer pending", task=HEALTH)
    first_wake = single(rows, "HEALTH SMIF timer elapsed", task=HEALTH, attempt=1)
    ordered(rows, pending[0], link, first, request, reply, initial, second, first_wake, pending[-1],
            next_request, next_reply, returned)
    assert initial["entry"] == returned["entry"] == 0x1780A28
    check_mapping(rows[index(returned):], task, sample, index)


def check_logs(stack: Rows, rows: Rows, index: Position) -> None:
    """Bind log transfers to the exact earlier receive, views and physical pages.

    Args:
        stack: Populated registration schedule.
        rows: SMIF continuation.
        index: Event positions in the continuation.
    """
    receive = single(stack, "log service endpoint receive")
    assert receive["handle"] == 69
    worker = receive["task"]
    count, waiting, active, _ = check_transfers(rows, "LogService", worker, HEALTH, index,
                                              log_handle=receive["handle"])
    assert count == 2 and not waiting and active is None
    assert all(x["rx"] == receive["record"] for x in matching(rows, "LogService request delivered"))
    mail, syslog = check_publication(rows, index)
    for send in matching(rows, "log queue publish"):
        mapping = single(stack, "private RAM region mapped", source=send["source"])
        assert mapping["destination"] == send["view"] and mapping["physical"] == send["physical"]
        assert mapping["page"] & 0x1FFFFFF == send["local"] and send["task"] == worker
    handoff = single(rows, "log client yielded", task=mail["task"], handle=91)
    assert handoff["selected"] == syslog["task"]
    files = matching(rows, "partition 37 filesystem request", task=syslog["task"])
    assert [x["command"] for x in files] == [8, 8, 13]
    first, second = matching(rows, "PJFS client reply completed", task=syslog["task"])
    assert first["status"] == second["status"] == 0 and first["worker"] == second["worker"]
    ordered(rows, mail, handoff, syslog, files[0], first, files[1], second, files[2])


def check_beacon(rows: Rows) -> None:
    """Verify native mapping, first store and queue registration in partition 33.

    Args:
        rows: One CHIF branch containing the earlier beacon setup.
    """
    submitted = single(rows, "service queue registration submitted", name="beaconService_queue")
    task = submitted["task"]
    assert (submitted["source"], submitted["mutex"], submitted["ready"]) == (99, 101, 102)
    read = single(rows, "partition 33 filesystem request", task=task, command=12, reply_capacity=12)
    remaining = rows[rows.index(read):]
    data, done = matching(remaining, "PJFS client reply completed", task=task)
    assert data["status"] == done["status"] == 0 and data["worker"] == done["worker"]
    assert (data["first_bytes"], data["second_bytes"]) == (16, read["reply_capacity"])
    close = single(remaining, "partition 33 filesystem request", task=task, command=9)
    binding = single(rows, SUPERVISOR, partition=33, handle=100, operation=21, r3=99, status=0)
    region = single(rows, "private RAM region mapped")
    assert region["page"] & 0x1FFFFFF == 0x9000
    assert region["source"] != region["destination"]
    store = single(rows, "first region store", address=region["page"] + 0x4C, value=0, size=4)
    verified = single(rows, "first region store completed", physical=region["physical"], pc=0x1782B9C)
    queue = single(rows, "service queue registration reply", task=task, name=submitted["name"])
    sent = single(rows, "beaconService registration submitted", task=task)
    bound = single(rows, "beaconService registration reply", task=task)
    assert queue["response_word"] == bound["response_word"] == 0 and bound["transferred"] == 1
    assert queue["cursor"] == submitted["descriptor"] + 64 and bound["cursor"] == sent["descriptor"] + 32
    ordered(rows, read, data, close, done, region, binding, store, verified, submitted, queue, sent, bound)


def check_peers(rows: Rows) -> None:
    """Tie the paired clock reads to the service client in partition 41.

    Args:
        rows: One continuation from the populated cold boot.
    """
    reads = matching(rows, "modeled peer board read")
    assert [(r["partition"], r["pc"]) for r in reads] == [(20, 0x226F0), (48, 0x10DCC)]
    assert all((r["physical"], r["size"], r["value"]) == (0xC00000A0, 4, 0) for r in reads)
    client = single(rows, LOOKUP, partition=41, name="BLACKBOX", handle=63, response_word=0)
    clock = matching(rows, "REST board clock read")
    assert [(r["pc"], r["offset"], r["value"]) for r in clock] == [
        (0xCFBE0, 152, 43024550), (0xCFBE4, 156, 0),
        (0xCFBF4, 152, 43024550), (0xCFBF8, 156, 0),
    ]
    assert all(r["task"] == client["task"] for r in clock)
    ordered(rows, client, *clock)


def check_notification_route(rows: Rows) -> dict:
    """Follow the partition 45 return endpoint from registration to its first wait.

    Args:
        rows: One populated schedule through the CHIF device store.

    Returns:
        The reference transferred to the event worker. Delivery is still pending.
    """
    lookup = single(rows, LOOKUP, partition=45, name="iLOEvents", handle=87, response_word=0)
    client = lookup["task"]
    created = single(rows, SUPERVISOR, partition=45, operation=58, handle=1, status=0, r3=85)
    bound = single(rows, "client bound to queued provider receive", task=client, name="iLOEvents",
                   handle=lookup["handle"], endpoint=lookup["target"])
    offer = single(rows, "provider client reference", task=client, kind=2, handle=160,
                   worker=bound["worker"], rx=bound["receive"], service=bound["server"])
    sent = single(rows, "provider client send", name="iLOEvents", task=client, request=offer["tx"],
                  handle=lookup["handle"], worker=offer["worker"], peer=offer["rx"], depth=0)
    reply = single(rows, "provider client reply", task=offer["worker"], client=client,
                   request=offer["tx"], receive=offer["rx"])
    assert (reply["value"], reply["second"]) == (22, 1)
    blocked = single(rows, "native task switch", task=client, partition=45, handle=created["r3"],
                     operation=153, state=21)
    queued = single(rows, "task queued on endpoint", task=client, handle=blocked["handle"],
                    request=offer["tx"], selected=blocked["next_task"])
    assert queued["slot"] == queued["endpoint"] == offer["object_link"]
    assert queued["peer"] == offer["record"]
    objects = (lookup["reference"], bound["endpoint"], bound["server"], offer["reference"],
               offer["object_link"], offer["record"], offer["tx"], offer["rx"])
    assert all(objects) and len(set(objects)) == len(objects)
    ordered(rows, created, lookup, bound, offer, sent, reply, blocked, queued)
    return offer


def check(stack: Rows, previous: Rows, cases: Rows) -> None:
    """Require native observations in both cases before comparing divergence.

    Args:
        stack: Original populated log bindings.
        previous: Preceding populated SNTP recording.
        cases: Both high and low CHIF cases.
    """
    assert [case["sample"] for case in cases] == [1, 0]
    for case in cases:
        rows = case["events"]
        positions = {id(row): i for i, row in enumerate(rows)}

        def index(row: dict) -> int:
            """Locate an event by identity.

            Args:
                row: Observation in this case.
            """
            return positions[id(row)]

        check_caller(previous, rows, index)
        check_chif(previous, rows, case["sample"], index)
        check_logs(stack, rows, index)
        check_beacon(rows)
        check_peers(rows)
        check_notification_route(rows)
    compare_inputs(cases)


def controls(stack: Rows, previous: Rows, cases: Rows) -> int:
    """Change both cases together so branch comparison cannot mask a weak check.

    Args:
        stack: Prior populated log bindings.
        previous: Preceding SNTP observations.
        cases: Original pair of schedules.

    Returns:
        Number of alterations independently detected.
    """
    chif = single(cases[0]["events"], LOOKUP, partition=11, name=SNTP)["task"]
    beacon = single(cases[0]["events"], "beaconService registration submitted")["task"]
    probes = (
        (SUPERVISOR, {}, "r3", 0),
        ("HEALTH SMIF retry instruction", {}, "returns", []),
        ("HEALTH SMIF timer pending", {}, "deadline", 0),
        ("HEALTH SMIF timer elapsed", {}, "counter", 0),
        (SAMPLE, {}, "table", "changed"),
        ("SNTPService reply delivered", {"receiver": chif}, "length", 148),
        ("SNTPService reply delivered", {"receiver": chif}, "rx", 0),
        ("log queue publish", {}, "source", 0),
        ("log queue consume", {}, "before", "changed"),
        ("log client yielded", {}, "selected", 0),
        ("PJFS client reply completed", {"task": beacon, "second_bytes": 12}, "second_bytes", 0),
        ("first region store", {}, "address", 0),
        ("service queue registration submitted", {}, "source", 100),
        ("beaconService registration reply", {}, "cursor", 0),
        ("REST board clock read", {}, "value", 0),
        ("provider client reference", {"handle": 160}, "worker", 0),
        ("provider client reference", {"handle": 160}, "handle", 236),
        ("provider client reference", {"handle": 160}, "reference", 0),
        ("task queued on endpoint", {"handle": 85}, "request", 0),
        ("task queued on endpoint", {"handle": 85}, "peer", 0),
        ("task queued on endpoint", {"handle": 85}, "endpoint", 0),
        ("modeled peer board read", {}, "value", 1),
        ("CHIF register read", {}, "physical", 0),
        ("CHIF shared buffer cleared", {}, "stores", 0),
        ("CHIF shared buffer cleared", {}, "device_pages", 4095),
        ("CHIF device store pending", {}, "value", 0x27FE0000),
    )
    for event, fields, key, value in probes:
        altered = []
        for case in cases:
            rows = case["events"]
            target = matching(rows, event, **fields)[0]
            assert target[key] != value
            copy = [{**row, key: value} if row is target else row for row in rows]
            altered.append(dict(case, events=copy))
        try:
            check(stack, previous, altered)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {event} {key}")
    return len(probes)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    stack, previous, expected = map(load_rows, (STACK, SNTP_TRACE, EXPECTED))
    actual = recording(Path(sys.argv[1])) if len(sys.argv) == 2 else expected
    check(stack, previous, actual)
    mutations = controls(stack, previous, actual)
    assert actual == expected
    print(f"Verified both CHIF inputs through {sum(len(c['events']) for c in actual)} events and {mutations} mutations.")
