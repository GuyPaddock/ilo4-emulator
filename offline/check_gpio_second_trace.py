"""Check the PMCI handoff and GPIO's second native reply while HEALTH waits."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_gpio_peer_trace import EXPECTED as PEER, REPLIES, Rows, SUPERVISOR
from check_gpio_reply_trace import BYTE, COPY, REPLY, RESUME, SWITCH, load_rows, matching, single

EXPECTED = PEER.with_name("gpio-second.ndjson.gz")
ROUTE = "client shares provider reference"
TRANSFER = "single descriptor event transfer"
SEND = "pending peer send"
WAIT = "task queued on endpoint"
AVAILABLE = "HEALTH second GPIO response available"


def check_pmci(rows: Rows, peer: Rows, *, binding: dict | None = None) -> None:
    """Require two distinct clients on opposite endpoints before the PMCI parent suspends."""
    device, poll, parent, gpio = matching(rows, RESUME)
    assert [device["partition"], poll["partition"], parent["partition"], gpio["partition"]] == [49, 49, 49, 14]
    assert peer[-1]["selected"] == device["task"]
    for frame, following, call in (
        (device, poll, (151, 152, 21)), (poll, parent, (155, 153, 21)), (parent, gpio, (4, 98, 5)),
    ):
        turn = rows[rows.index(frame):rows.index(following)]
        switch = single(turn, SWITCH, task=frame["task"])
        assert (switch["handle"], switch["operation"], switch["state"]) == call
        assert (switch["next_task"], switch["pc"]) == (following["task"], following["entry"])

    if binding is None:
        route = single(rows, ROUTE, task=device["task"], name="iLOEvents")
        assert route["original_task"] == parent["task"]
        assert route["namespace"] == single(peer, "private RAM region mapped")["owner"]
    else:
        route = single(rows, "provider binding resolved by endpoint", task=device["task"], name="iLOEvents")
        assert route["reference"] != binding["reference"] and route["task"] != binding["task"]
        for key in ("endpoint", "server", "worker", "receive"):
            assert route[key] == binding[key]
    transfer = single(rows, TRANSFER, client=device["task"])
    assert route["handle"] == 100 and transfer["count"] == 40
    assert (transfer["task"], transfer["receive"]) == (route["worker"], route["receive"])
    sent = single(rows, SEND, task=device["task"], handle=151)
    waiting = single(rows, WAIT, task=poll["task"], handle=155)
    assert sent["request"] == transfer["request"] != waiting["request"]
    assert (sent["endpoint"], sent["remote"]) == (waiting["peer"], waiting["endpoint"])
    assert sent["selected"] == poll["task"] and waiting["selected"] == parent["task"]
    assert single(rows, "native peer suspended itself", task=parent["task"])["selected"] == gpio["task"]
    for frame, handle, operation, status in ((device, 100, 152, 0), (device, 151, 152, 202), (poll, 155, 153, 225)):
        turn = rows[rows.index(frame):rows.index(single(rows, SWITCH, task=frame["task"]))]
        assert single(turn, SUPERVISOR, handle=handle, operation=operation)["status"] == status


def check_reply(rows: Rows, prior: Rows) -> None:
    """Correlate the completed copy with the direct send, independently of task resumption."""
    send = matching(prior, COPY)[-1]
    previous = single(prior, REPLY)
    worker = single(rows, RESUME, partition=14)
    read, copy, checked, available = (single(rows, name) for name in (BYTE, COPY, REPLY, AVAILABLE))
    assert (read["pc"], read["width"], read["physical"]) == (0x100F4, 1, 0x80000041)
    assert read["value"] == checked["sample"] == 0x5A
    assert worker["task"] == read["task"] == send["worker"] == copy["task"] == available["running"]
    assert send["task"] == copy["worker"] == checked["task"] == available["task"]
    assert (copy["tx"], copy["rx"]) == (send["rx"], send["tx"])
    assert copy["length"] == copy["declared"] == checked["length"] == 515
    assert copy["advance"] == 16 and copy["reply"] == 1
    assert all(previous[k] == checked[k] for k in ("descriptor", "output", "pages"))
    assert available["request"] == copy["rx"] and available["state"] == 0
    done = single(rows, SUPERVISOR, partition=14, operation=66, handle=53)
    assert done["status"] == 0 and rows[-1] is available
    assert rows.index(worker) < rows.index(read) < rows.index(copy) < rows.index(checked) < rows.index(done)


def check(rows: Rows, peer: Rows, prior: Rows) -> None:
    check_pmci(rows, peer)
    check_reply(rows, prior)


def controls(rows: Rows, peer: Rows, prior: Rows) -> int:
    """Alter individual links before comparing the entire recording."""
    changes = (
        (SWITCH, "next_task"), (ROUTE, "original_task"), (TRANSFER, "count"), (TRANSFER, "receive"),
        (SEND, "endpoint"), (WAIT, "peer"), (WAIT, "selected"), (BYTE, "physical"), (BYTE, "value"),
        (BYTE, "width"), (COPY, "length"), (COPY, "tx"), (REPLY, "output"), (REPLY, "sample"),
        (AVAILABLE, "running"), (AVAILABLE, "request"), (AVAILABLE, "state"),
    )
    for event, key in changes:
        altered = deepcopy(rows)
        matching(altered, event)[0][key] ^= 1
        try:
            check(altered, peer, prior)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    return len(changes)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    peer = load_rows(PEER)
    branch = load_rows(REPLIES)[-1]
    assert branch["sample"] == 0
    prior = branch["events"]
    actual = expected = load_rows(EXPECTED)
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as stream:
            actual, = [json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("GPIO_SECOND ")]
    check(actual, peer, prior)
    count = controls(actual, peer, prior)
    assert actual == expected
    print(f"Matched {len(actual)} events through the second HEALTH GPIO reply and {count} negative controls.")
