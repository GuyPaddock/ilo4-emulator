"""Verify publication, two client replies and receive reuse during populated startup."""

from functools import lru_cache
import json
from pathlib import Path
import sys

import check_eeprom_sync as sync
import check_ilo_call as calls
import check_ilo_endpoint as publication
import check_volume_return as prior
from check_service_chain import recovered_client
from check_thermal_workers_trace import COPY, LOOKUP, SUPERVISOR, SWITCH, Rows, load_rows, matching, ordered, single

EXPECTED = prior.EXPECTED.with_name("volume-service.ndjson.gz")
STAGES = ("EEPROM_SYNC", "ILO_CALL", "ILO_ENDPOINT", "VOLUME_RECEIVES")
PROVIDER = 0x240A6000
USB = 0x234B9000
SECOND_CLIENT = 0x2384A000
WAIT = "populated iLOService receive wait"
STORES = "host transfer stores"
RECEIVE = "iLOService semaphore receive"
CONSUMED = "iLOService consumed semaphore count"


@lru_cache(maxsize=1)
def preceding() -> dict:
    """Use the original populated caller and service clients throughout."""
    return load_rows(prior.EXPECTED)[-1]


def recording(path: Path) -> Rows:
    """Require all preceding poll reports and capture only the service continuation."""
    assert prior.recording(path) == load_rows(prior.EXPECTED)
    reports = []
    with path.open() as stream:
        for line in stream:
            name, _, payload = line.partition(" ")
            if name in STAGES:
                data = json.loads(payload)
                reports.append(dict(stage=name, **data) if name == STAGES[-1] else dict(stage=name, events=data))
    assert tuple(report["stage"] for report in reports) == STAGES
    return reports


def check_publication(reports: Rows) -> dict:
    """Verify the caller, task and queue handoffs under populated object allocations."""
    opening, service, endpoint = (report["events"] for report in reports[:3])
    boundary = preceding()["events"][-1]
    sync.check(opening, boundary, sync.POPULATED)
    calls.check(service, opening)
    publication.check(endpoint, service, single(opening, sync.REGISTER), publication.POPULATED)
    return single(endpoint, publication.ENDPOINT, task=PROVIDER)


def check_clients(rows: Rows, registered: Rows) -> None:
    """Match each successful lookup to its earlier miss and exact published endpoint."""
    previous = preceding()["events"]
    clients = []
    for task, handle in ((USB, 143), (SECOND_CLIENT, 115)):
        misses = matching(previous, LOOKUP, task=task, name="iLOService", response_word=138)
        assert len(misses) == 24 and all(row == misses[-1] for row in misses)
        client = recovered_client("iLOService", misses[-1], registered, rows, PROVIDER)
        assert client["handle"] == handle
        clients.append(client)
    assert clients[0]["reference"] != clients[1]["reference"]
    power = matching(previous, LOOKUP, task=0x23990000, name="hostService")[-1]
    repeated = single(rows, LOOKUP, task=power["task"], name=power["name"], response_word=138)
    assert power == repeated
    ordered(rows, clients[0], repeated, clients[1])
    assert not matching(rows, LOOKUP, task=0x2361E000, name="iLOService")
    assert not matching(rows, "HEALTH fan output or release site")


def check_transfers(rows: Rows) -> Rows:
    """Verify each 268-byte transfer against its destination writes and the sender's request."""
    copies = matching(rows, COPY, length=268)
    stores = matching(rows, STORES)
    assert len(copies) == len(stores) == 5
    sequence = []
    for copy, transfer in zip(copies, stores, strict=True):
        assert copy["declared"] == transfer["count"] == 268 == 4 * transfer["words"]
        assert (copy["task"], copy["worker"]) == (transfer["sender"], transfer["receiver"])
        assert (copy["tx"], copy["rx"]) == (transfer["tx"], transfer["rx"])
        assert copy["reply"] == int(copy["task"] == PROVIDER)
        assert copy["advance"] == (16 if copy["reply"] else 32)
        sequence.extend((copy, transfer))
    first, second, left, right, again = copies
    for client, send, reply in ((USB, first, left), (SECOND_CLIENT, second, right)):
        assert (send["task"], send["worker"]) == (client, PROVIDER)
        assert (reply["task"], reply["worker"]) == (PROVIDER, client)
        assert (reply["rx"], reply["tx"]) == (send["tx"], send["rx"])
    assert first["tx"] != second["tx"] and first["rx"] != second["rx"]
    assert (again["task"], again["worker"], again["tx"]) == (SECOND_CLIENT, PROVIDER, second["tx"])
    assert again["rx"] == first["rx"]
    assert stores[0]["output"] == stores[4]["output"] != stores[1]["output"]
    assert stores[1]["digest"] != stores[4]["digest"]
    ordered(rows, *sequence)
    return copies


def check_waits(rows: Rows, endpoint: dict, copies: Rows, companion: int) -> None:
    """Track the same two receive records through both replies and a later client send."""
    first, second, left, right, again = copies
    waits = matching(rows, WAIT)
    assert len(waits) == 4
    ready, both, posted, mixed = waits
    receives = [first["rx"], second["rx"]]
    vacant = [[184, receives[0], None, None], [185, receives[1], None, None]]
    assert ready["records"] == posted["records"] == vacant
    assert ready["queue"] == posted["queue"] == receives
    assert not both["queue"]
    assert both["records"] == [[184, first["rx"], first["tx"], USB],
                               [185, second["rx"], second["tx"], SECOND_CLIENT]]
    assert mixed["queue"] == [second["rx"]]
    assert mixed["records"] == [[184, first["rx"], again["tx"], SECOND_CLIENT], vacant[1]]
    assert ready["companion"] == companion and companion not in receives
    switches = matching(rows, SWITCH, task=PROVIDER, handle=1, operation=56)
    boundaries = matching(rows, sync.BOUNDARY)
    assert len(switches) == len(boundaries) == len(waits)
    for wait, switch, boundary in zip(waits, switches, boundaries, strict=True):
        assert wait["task"] == switch["task"] == boundary["task"] == PROVIDER
        assert wait["selected"] == switch["next_task"] and switch["state"] == 21
        assert wait["companion"] == ready["companion"]
        assert (wait["endpoint"], wait["peer"]) == (endpoint["peer"], endpoint["endpoint"])
        assert boundary == dict(preceding()["events"][-1], state=21, now=boundary["now"])
        ordered(rows, switch, wait, boundary)
    assert rows[-1] is boundaries[-1]
    a, b, repost_a, repost_b = matching(rows, SUPERVISOR, partition=25, operation=59, status=0, r3=295)
    assert [x["handle"] for x in (a, b, repost_a, repost_b)] == [184, 185, 184, 185]
    start, repeated = matching(rows, RECEIVE, task=PROVIDER, handle=181, ready=170)
    assert start == repeated
    consumed = single(rows, CONSUMED, task=PROVIDER, ready=start["ready"],
                      record=start["record"], before=1, after=0)
    ordered(rows, start, a, b, ready, first, second, both, left, repost_a, consumed, right, repost_b,
            repeated, posted, again, mixed)


def check_usb(rows: Rows, copies: Rows) -> None:
    """Keep the modeled hardware accesses separate from the two native startup notices."""
    sample = single(rows, "modeled USB byte", task=USB, physical=0x800000DE, value=0)
    stores = matching(rows, "discarded USB register store", task=USB)
    assert [(x["physical"], x["width"], x["value"]) for x in stores] == [
        (0x800000DE, 1, 64), (0x80400010, 2, 138), (0x80400012, 2, 138)]
    first, second = matching(rows, "native USB startup notice delivered", task=USB)
    assert first == second and first["words"] == 24 and first["request"] == copies[0]["tx"]
    child = single(rows, "USB child selected", task=USB, child=0x234A1000, handle=155, priority=190)
    switch = single(rows, SWITCH, task=USB, handle=child["handle"], operation=54,
                    next_task=child["child"], pc=child["entry"])
    accesses = [row for row in rows if row["event"] in ("discarded UHCI store", "modeled UHCI read")]
    assert all(row["task"] == child["child"] and row["width"] == 2 for row in accesses)
    assert [(x["event"], x["physical"], x["value"]) for x in accesses] == [
        ("discarded UHCI store", 0x80400022, 24769), ("modeled UHCI read", 0x80400020, 0),
        ("discarded UHCI store", 0x80400028, 0), ("modeled UHCI read", 0x80400000, 0)]
    ordered(rows, copies[3], sample, *stores, first, copies[4], switch, *accesses, second)


def check(reports: Rows) -> None:
    """Bind the publication and the new wait to the same fan and service directory."""
    assert tuple(report["stage"] for report in reports) == STAGES
    endpoint = check_publication(reports)
    final = reports[-1]
    rows = final["events"]
    check_clients(rows, reports[2]["events"])
    copies = check_transfers(rows)
    check_usb(rows, copies)
    registration = single(reports[0]["events"], sync.REGISTER)
    check_waits(rows, endpoint, copies, registration["request"])
    previous = preceding()["snapshot"]
    snapshot = final["snapshot"]
    service = snapshot[0]["services"]["iLOService"]
    assert service["slot"] == endpoint["slot"] and service["kind"] & 63 == 3
    assert (service["endpoint"], service["peer"]) == (endpoint["endpoint"], endpoint["peer"])
    directory = dict(previous[0]["services"], iLOService=service)
    last = matching(rows, "idle clock delivery")[-1]
    assert last["now"] == rows[-1]["now"] > previous[0]["now"]
    assert snapshot == [dict(previous[0], services=directory, stage="mixed", now=last["now"]),
                        *previous[1:-1], dict(previous[-1], counter=last["counter"])]


def controls(reports: Rows) -> int:
    """Reject inconsistent task, transfer, directory, semaphore and queue observations."""
    changes = [
        (0, sync.CONSTRUCTOR, "entry", {}), (0, sync.REGISTER, "record", {}),
        (0, sync.ACTIVATE, "handle", {}), (1, calls.CALL, "lr", {}),
        (1, calls.TRANSFER, "pages", {}), (2, publication.POST, "child", {}),
        (2, publication.MAP, "destination", {}), (2, publication.SUBMIT, "mutex", {}),
        (2, publication.SECOND, "head", {}), (2, publication.ENDPOINT, "endpoint", {}),
        (3, LOOKUP, "descriptor", {"task": USB, "name": "iLOService"}),
        (3, LOOKUP, "target", {"task": SECOND_CLIENT, "name": "iLOService"}),
        (3, STORES, "words", {}), (3, COPY, "rx", {"task": USB, "length": 268}),
        (3, WAIT, "selected", {}), (3, WAIT, "endpoint", {}), (3, WAIT, "companion", {}),
        (3, CONSUMED, "before", {}), (3, "modeled USB byte", "value", {}),
        (3, "USB child selected", "handle", {}), (3, "modeled UHCI read", "physical", {}),
        (3, "native USB startup notice delivered", "request", {}),
        (3, sync.BOUNDARY, "owner", {}), (3, "HEALTH fan wait lock", "owner", {"handle": 87}),
    ]
    mutations = []
    for index, name, key, filters in changes:
        report = reports[index]
        row = matching(report["events"] + report.get("snapshot", []), name, **filters)[0]
        mutations.append((row, key))
    last = reports[-1]
    mixed = matching(last["events"], WAIT)[-1]
    mutations.extend([(mixed["queue"], 0), (mixed["records"][0], 2),
                      (last["snapshot"][0]["services"]["iLOService"], "peer")])
    for target, key in mutations:
        target[key] ^= 1
        try:
            check(reports)
        except AssertionError:
            continue
        finally:
            target[key] ^= 1
        raise AssertionError((target, key))
    return len(mutations)


def main(paths: list[str]) -> None:
    """Validate the archive or compare a fresh cold log to it."""
    assert __debug__ and len(paths) in (0, 1)
    expected = load_rows(EXPECTED)
    reports = recording(Path(paths[0])) if paths else expected
    check(reports)
    rejected = controls(reports)
    assert reports == expected
    print("Matched service reports", [len(x["events"]) for x in reports], "and rejected", rejected, "mutations.")


if __name__ == "__main__":
    main(sys.argv[1:])
