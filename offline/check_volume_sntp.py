"""Link the populated fan table to HEALTH's two SNTP exchanges.

The network sender for partition 31 is still queued at the naming boundary.
Follow it from the original request through native publication, then check
each HEALTH return before accepting the synchronous SMIF directory result.
"""

from pathlib import Path
import sys

from check_sntp_trace import (
    SWITCH, check_retries, check_returns, check_startup, check_transfers, read_log,
)
from check_volume_naming import (
    EXPECTED as NAMING, HEALTH, LOOKUP, QUEUED, REPLY, REQUEST, RESUME, SAMPLE,
    Rows, load_rows, matching, ordered, single,
)

EXPECTED = NAMING.with_name("volume-sntp.ndjson.gz")
SNTP = "SNTPService"


def recording(path: Path) -> Rows:
    """Retain the length of the local xeplat request without archiving its bytes.

    Args:
        path: Cold execution log.

    Returns:
        Ordered observations suitable for the public fixture.
    """
    rows = read_log(path)
    message = single(rows, "xeplat received request")
    message["payload_bytes"] = len(bytes.fromhex(message.pop("payload_hex")))
    assert message["payload_bytes"] == 12 and all("payload_hex" not in row for row in rows)
    return rows


def check_network_pair(request: dict, reply: dict, worker: int) -> None:
    """Require the server to reply using both original request descriptors.

    Args:
        request: Delivered network message.
        reply: Corresponding return transfer.
        worker: Previously published network worker.
    """
    assert request["receiver"] == reply["sender"] == worker
    assert request["sender"] == reply["receiver"]
    assert request["first"] == 316 and request["length"] == reply["first"] == reply["length"] == 860
    assert (request["tx"], request["rx"]) == (reply["rx"], reply["tx"])
    assert request["source"] + 32 == reply["destination"] and request["destination"] == reply["source"] + 32


def check_parent(previous: Rows, rows: Rows) -> tuple[int, dict]:
    """Disambiguate the outstanding partition 3 call and the waiting SNTP client.

    Args:
        previous: Isolated naming schedule ending at HEALTH's first SNTP lookup.
        rows: New cold observations.

    Returns:
        SNTP parent identity and its first resumption after the queued send.
    """
    worker = single(previous, "cold startup peer scheduled", name="VascomMsgSvcNw")["task"]
    outstanding = matching(previous, REQUEST)[-1]
    assert single(previous, LOOKUP, partition=3, name="NetworkService")["task"] == outstanding["sender"]
    first = matching(rows, REPLY)[0]
    check_network_pair(outstanding, first, worker)
    client = single(previous, LOOKUP, partition=31, name="NetworkService")
    parent = client["task"]
    pending = single(previous, QUEUED, task=parent, handle=client["handle"])
    switch = single(previous, SWITCH, task=parent, handle=pending["handle"], operation=152)
    ordered(previous, client, switch, pending)
    assert pending["endpoint"] == client["target"] and pending["senders"] == [parent]
    request = matching(rows, REQUEST, sender=parent)[0]
    reply = matching(rows, REPLY, receiver=parent)[0]
    assert pending["request"] == request["tx"]
    check_network_pair(request, reply, worker)
    resumed = matching(rows, RESUME, task=parent)[0]
    ordered(rows, first, request, reply, resumed)
    assert switch["state"] == 21 and resumed["partition"] == 31 and resumed["entry"] == switch["resume"]
    return parent, resumed


def check_samples(previous: Rows, rows: Rows) -> None:
    """Compare all sampled physical table fields and bytes with the network wake.

    Args:
        previous: Naming schedule with the preexisting released table.
        rows: SNTP schedule ending at the SMIF lookup.
    """
    reference = single(previous, SAMPLE, task=HEALTH)
    samples = matching(rows, SAMPLE, task=HEALTH)
    assert [s["stage"] for s in samples] == ["SNTP wake", "SNTP wake", "smif lookup"]
    assert rows[-1] is samples[-1]
    for sample in samples:
        assert all(sample[k] == reference[k] for k in ("table", "registers", "count", "offsets", "first"))
    wakes = matching(rows, "HEALTH SNTP timer elapsed", task=HEALTH)
    for sample, wake in zip(samples[:-1], wakes, strict=True):
        assert sample["counter"] == wake["counter"]
        ordered(rows, sample, wake)
    assert samples[-1]["counter"] >= wakes[-1]["counter"]


def check_inline(previous: Rows, rows: Rows, worker: int) -> None:
    """Bind same-turn lookups to first use before the client can switch away.

    Args:
        previous: Network bindings before the SNTP exchange.
        rows: Events after the initial SNTP lookup.
        worker: SNTP receiver task.
    """
    network = single(previous, LOOKUP, name="NetworkService", task=HEALTH)
    service = single(rows, LOOKUP, name=SNTP, task=HEALTH, response_word=0)
    for partition, handle, target in ((23, 112, service), (31, 95, network)):
        link = single(rows, LOOKUP, partition=partition, handle=handle, inline=True)
        assert link["name"] == target["name"] and link["target"] == target["target"]
        assert link["response_word"] == 0 and link["reference"] != target["reference"]
        client = link["task"]
        if partition == 31:
            assert client == worker
        begin = rows.index(link) + 1
        switch = matching(rows[begin:], SWITCH, task=client)[0]
        assert (switch["operation"], switch["handle"]) == (152, handle)
        assert not matching(rows[begin:rows.index(switch)], RESUME, task=client)
        request = matching(rows[begin:], target["name"] + " request delivered", sender=client)[0]
        ordered(rows, link, request, switch)


def check(previous: Rows, rows: Rows) -> None:
    """Verify both replies, including caller resumption and the next lookup.

    Args:
        previous: Preceding populated naming checkpoint.
        rows: Populated SNTP continuation.
    """
    first = previous[-1]
    assert (first["task"], first["name"], first["response_word"]) == (HEALTH, SNTP, 138)
    assert rows[0]["event"] == RESUME and rows[0]["task"] == previous[-2]["next_task"]
    positions = {id(r): i for i, r in enumerate(rows)}

    def index(row: dict) -> int:
        """Return the position of this particular observation, including repeated values.

        Args:
            row: Event from the current schedule.
        """
        return positions[id(row)]

    parent, resumed = check_parent(previous, rows)
    registration = single(rows, "SNTPService registration reply")
    worker = registration["task"]
    check_startup(rows, parent, resumed, registration, index)
    check_retries(previous, rows, first, registration, index, waits=2)
    check_samples(previous, rows)
    check_inline(previous, rows, worker)
    count, waiting, active, completed = check_transfers(rows, SNTP, worker, HEALTH, index)
    assert count == 8 and not waiting and active is None
    clients = matching(rows, LOOKUP, name=SNTP, response_word=0)
    assert [client["partition"] for client in clients] == [23, 40, 44, 8]
    for client in clients:
        requests = matching(rows, "SNTPService request delivered", sender=client["task"])
        assert [x["length"] for x in requests] == [8, 148]
    assert [x["response_word"] for x in matching(rows, LOOKUP, name=SNTP, partition=11)] == [138, 138]
    assert [(x["partition"], x["physical"], x["size"], x["value"]) for x in
            matching(rows, "modeled peer board read")] == [(29, 0xC00000A0, 4, 0), (19, 0xD1000000, 1, 0)]
    check_returns(rows, HEALTH, completed, index)
    last = single(rows, LOOKUP, task=HEALTH, name="smif_service")
    assert rows[-2] is last and last["response_word"] == 138
    returned = matching(rows, "HEALTH event client instruction", task=HEALTH)[-1]
    ordered(rows, completed[-1][1], returned, last)
    assert not matching(rows[index(returned):], SWITCH, task=HEALTH)


def controls(previous: Rows, rows: Rows) -> int:
    """Reject corrupted links and samples without consulting the expected file.

    Args:
        previous: Verified predecessor.
        rows: Unaltered continuation from the cold run.

    Returns:
        Number of independent corruptions rejected.
    """
    probes = (
        ("modeled peer board read", {}, "value", 1),
        (REPLY, {}, "rx", 0),
        (REQUEST, {}, "tx", 0),
        ("SNTP worker constructor", {}, "entry", 0),
        ("SNTP service entry", {}, "handler", 0),
        ("SNTPService registration reply", {}, "transferred", 0),
        ("HEALTH SNTP timer elapsed", {}, "timer", 0),
        ("HEALTH SNTP timer pending", {}, "deadline", 0),
        ("HEALTH SNTP retry instruction", {}, "count", 20),
        ("runtime lookup result read", {"task": HEALTH}, "local", 0),
        (SAMPLE, {"stage": "SNTP wake"}, "registers", [0] * 7),
        (SAMPLE, {"stage": "smif lookup"}, "table", "different"),
        (LOOKUP, {"partition": 23, "inline": True}, "target", 0),
        (LOOKUP, {"partition": 31, "inline": True}, "reference", single(
            previous, LOOKUP, name="NetworkService", task=HEALTH)["reference"]),
        ("SNTPService request queued", {"task": HEALTH}, "request", 0),
        ("SNTPService request delivered", {"sender": HEALTH}, "length", 148),
        ("SNTPService reply delivered", {"receiver": HEALTH}, "rx", 0),
        ("SNTPService reply delivered", {"receiver": HEALTH}, "length", 148),
        (LOOKUP, {"task": HEALTH, "name": "smif_service"}, "response_word", 0),
    )
    for event, fields, key, value in probes:
        target = matching(rows, event, **fields)[0]
        assert target[key] != value
        altered = [{**row, key: value} if row is target else row for row in rows]
        try:
            check(previous, altered)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {event} {key}")
    return len(probes)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(NAMING)[0]["events"]
    expected = load_rows(EXPECTED)
    actual = recording(Path(sys.argv[1])) if len(sys.argv) == 2 else expected
    check(previous, actual)
    mutations = controls(previous, actual)
    assert actual == expected
    print(f"Verified {len(actual)} events, both SNTP replies, the table at the SMIF lookup and {mutations} mutations.")
