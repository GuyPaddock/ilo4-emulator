"""Check the optional CHIF logging continuation after the simulated zero register input."""

import json
from pathlib import Path
import sys

from check_event_delivery import load_rows
from check_health_network_wait import LOOKUP, RESUME, SUPERVISOR, matching
from check_smif_trace import EXPECTED as SMIF, SWITCH

EXPECTED = SMIF.with_name("chif-log.ndjson.gz")
LABEL = "CHIF_LOG "


def read_log(path):
    with path.open() as stream:
        result, = (json.loads(line[len(LABEL):]) for line in stream if line.startswith(LABEL))
    return result


def check(previous, rows):
    pending = previous[-1]
    parent = pending["task"]
    assert pending["event"] == "CHIF device store pending"
    sample, = matching(previous, "CHIF register read")
    assert sample["value"] == 0
    store, = matching(rows, "simulated CHIF register write")
    assert store is rows[0] and all(store[k] == pending[k] for k in ("task", "physical", "size", "value"))
    positions = {id(r): i for i, r in enumerate(rows)}

    def index(row):
        return positions[id(row)]

    handler, logging = matching(rows, "cold startup peer scheduled")
    assert (handler["name"], handler["handle"], handler["entry"]) == ("AspaceErrorHandler", 44, 0x1780A70)
    assert (logging["name"], logging["handle"], logging["entry"]) == ("chif_blackbox_logging", 95, 0x387E0)
    worker = logging["task"]
    assert len({parent, worker, handler["task"]}) == 3
    create, = matching(rows, SUPERVISOR, partition=11, operation=24)
    activate, = matching(rows, SUPERVISOR, partition=11, operation=54, handle=logging["handle"])
    assert create["status"] == activate["status"] == 0 and create["r3"] == activate["handle"]
    notice, = matching(rows, "native CHIF startup notice delivered")
    switch = rows[index(notice) - 1]
    assert (switch["event"], switch["handle"], switch["operation"], switch["state"]) == (SWITCH, 46, 152, 21)
    assert switch["next_task"] == notice["handler"] == handler["task"]
    assert switch["task"] == notice["task"] == parent and notice["words"] == 24
    resumed = matching(rows, RESUME, task=worker)[0]
    assert resumed["entry"] == logging["entry"] and resumed["partition"] == 11
    assert index(create) < index(handler) < index(notice) < index(activate) < index(logging) < index(resumed)

    links = matching(rows, LOOKUP, partition=11, name="BLACKBOX")
    assert [(r["task"], r["handle"], r["response_word"]) for r in links] == [(worker, 110, 0), (parent, 113, 0)]
    assert links[0]["target"] == links[1]["target"]
    waits = matching(rows, "CHIF semaphore wait")
    sends = matching(rows, "resumed client BLACKBOX delivery")
    replies = matching(rows, "resumed client BLACKBOX reply")
    releases = matching(rows, SUPERVISOR, partition=11, operation=88, handle=109)
    assert len(waits) == 6 and len({r["semaphore"] for r in waits}) == 1
    assert len({r["worker"] for r in sends}) == 1 and len({r["request"] for r in replies}) == 2
    requests = {}
    for i, (wait, send, reply, release) in enumerate(zip(waits, sends, replies, releases, strict=True)):
        expected_owner = worker if i % 2 == 0 else parent
        waiter = parent if i % 2 == 0 else worker
        switch = rows[index(wait) - 1]
        assert (switch["event"], switch["state"], switch["operation"]) == (SWITCH, 21, 153)
        assert switch["task"] == wait["task"] == waiter
        assert switch["handle"] == wait["handle"] == 109 and switch["priority"] == 127
        assert switch["next_task"] == wait["owner"] == send["task"] == reply["task"] == expected_owner
        assert requests.setdefault(waiter, wait["request"]) == wait["request"]
        assert requests.setdefault(expected_owner, reply["request"]) == reply["request"]
        assert send["handle"] == links[i % 2]["handle"] and send["length"] == 4164
        assert send["worker"] == reply["worker"] and reply["count"] == (8 if i < 2 else 4)
        assert release["status"] == 0 and index(links[i % 2]) < index(send)
        assert index(wait) < index(send) < index(reply) < index(release)
        if i + 1 < len(waits):
            assert index(release) < index(waits[i + 1])
    assert requests[parent] == notice["request"]
    assert releases[-1] is rows[-2]
    assert (rows[-1]["event"], rows[-1]["task"], rows[-1]["pc"]) == ("CHIF startup instruction", parent, 0x101EC)
    assert not matching(rows, "SMIF worker constructor") and not matching(rows, "SMIF service entry")


def controls(previous, rows):
    cases = (
        ("simulated CHIF register write", "physical", 0),
        ("cold startup peer scheduled", "entry", 0),
        ("native CHIF startup notice delivered", "words", 23),
        ("CHIF semaphore wait", "owner", 0),
        ("CHIF semaphore wait", "request", 0),
        ("resumed client BLACKBOX delivery", "handle", 113),
        ("resumed client BLACKBOX reply", "count", 4),
        ("CHIF startup instruction", "pc", 0x10224),
    )
    for label, key, value in cases:
        i = next(i for i, r in enumerate(rows) if r["event"] == label)
        assert rows[i][key] != value
        modified = rows.copy()
        modified[i] = dict(rows[i], **{key: value})
        try:
            check(previous, modified)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted changed {label} field {key}")
    return len(cases)


if __name__ == "__main__":
    assert len(sys.argv) in (1, 2)
    previous, = [r["events"] for r in load_rows(SMIF) if r["sample"] == 0]
    archive = load_rows(EXPECTED)
    actual = read_log(Path(sys.argv[1])) if len(sys.argv) == 2 else archive
    check(previous, actual)
    count = controls(previous, actual)
    assert actual == archive
    print(f"Verified {len(actual)} CHIF logging events, six semaphore waits and {count} negative controls.")
