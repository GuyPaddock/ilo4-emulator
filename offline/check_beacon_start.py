"""Follow ERS timer 47 through the first beacon notifier selection."""

import sys

from check_busy_worker import CALL, CLOCK, POLL, WAIT
from check_dvc_buffer import EXPECTED as PRIOR
from check_engine_service import LOOKUP, RESUME, SWITCH
from check_fan_deadline import beacon_time
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, single

EXPECTED = PRIOR.with_name("beacon-start.ndjson.gz")
ERS, BEACON, WEB = 0x24F5B000, 0x249F6000, 0x25759000
COPY = "local webconfig copy"
HOST = "hostService payload copied"
CHILD = "ERS worker activated"
READ = "ERS readback matched"
TRANSFER = "provider event with endpoint transferred"
PAGE = "private RAM region mapped"
ACCESS = "partition 33 mapped access"
PAIR = "beacon service paired"


def handoff(rows: Rows) -> None:
    before = load_rows(PRIOR)
    switch = before[-2]
    assert switch["task"] == POLL and rows[0]["event"] == RESUME
    assert rows[0]["entry"] == switch["pc"] and rows[0]["task"] == switch["next_task"] == ERS
    start = matching(before, CLOCK)[-1]
    earlier = load_rows(PRIOR.with_name("ers-services.ndjson.gz"))
    wait = single(earlier, "timer blocked into idle", task=ERS, handle=47)
    assert wait["remaining_q32"] == 1 << 29 and start["before"] < wait["deadline"] <= start["now"]
    later = single(rows, WAIT, task=ERS, handle=47)
    assert later["remaining_q32"] == 2 << 32 and rows.index(later) < rows.index(matching(rows, CLOCK)[0])
    timer = load_rows(PRIOR.with_name("busy-grid.ndjson.gz"))[-1]
    assert beacon_time(rows, timer, start["now"]) == 556433895327


def local_services(rows: Rows) -> None:
    calls = matching(rows, COPY)
    assert len(calls) == 5
    for send, reply, client, split in ((calls[0], calls[1], ERS, [3220, 120]),
                                       (calls[2], calls[3], BEACON, [3008, 332])):
        assert send["sender"] == reply["receiver"] == client and send["receiver"] == reply["sender"] == WEB
        assert send["tx"] == reply["rx"] and send["rx"] == reply["tx"]
        assert send["endpoint"] == reply["endpoint"] == 0x2637FE00
        assert send["reference"] == reply["reference"] and send["peer"] == reply["peer"]
        assert (send["length"], send["stores"], send["split"]) == (3080, 770, [3080])
        assert (reply["length"], reply["stores"], reply["split"]) == (3340, 835, split)
    assert calls[0]["reference"] != calls[2]["reference"] and calls[-1] == calls[2]
    host = single(rows, LOOKUP, task=ERS, name="hostService", handle=202)
    request, reply = matching(rows, HOST)
    assert request["reference"] == reply["reference"] == host["reference"]
    assert request["endpoint"] == reply["endpoint"] == host["target"] and host["response_word"] == 0
    assert (request["length"], reply["length"], request["stores"], reply["stores"]) == (4360, 4364, 1090, 1091)
    assert all("status_words" not in r and "digest" not in r for r in rows)


def workers(rows: Rows) -> None:
    for handle, task, entry in ((169, 0x24F32000, 0x1D208), (184, 0x24F2D000, 0x1D230)):
        child = single(rows, CHILD, handle=handle)
        assert (child["task"], child["entry"], child["priority"]) == (task, entry, 128)
        switch, resume = rows[rows.index(child)+1:rows.index(child)+3]
        assert switch["event"] == SWITCH and switch["operation"] == 54 and switch["task"] == ERS
        assert switch["next_task"] == resume["task"] == task and switch["pc"] == resume["entry"] == entry
    transfer = single(rows, TRANSFER, task=0x24F29000, worker=0x240B1000)
    assert transfer["previous_total"] == 412 and transfer["acquired"] == transfer["new_total"] == 413
    assert (transfer["offered"], transfer["length"]) == (207, 40)
    earlier = load_rows(PRIOR.with_name("ers-storage.ndjson.gz"))
    single(earlier, "PJFS request payload captured", task=ERS, size=1292)
    reads = matching(rows, READ, task=ERS)
    assert [r["destination"] for r in reads] == [0x1FE92C, 0x1FE92C, 0x1FE930]
    assert all(r["length"] == 1292 and r["source_pages"] == 1 for r in reads)
    for partition, client, commands, size, repeats in (
            (35, ERS, [8, 12, 9], 1292, 3), (33, 0x249E9000, [8, 14, 12, 9], 100, 10)):
        requests = matching(rows, f"partition {partition} filesystem request", task=client)
        assert [r["command"] for r in requests] == commands * repeats
        results = matching(rows, "PJFS client reply completed", task=client)
        assert len(results) == len(requests)
        for request, result in zip(requests, results, strict=True):
            assert result["status"] == 0
            assert result["second_bytes"] == request["reply_capacity"] == (size if request["command"] == 12 else 0)
    assert len(matching(rows, PAIR, task=BEACON)) == 10


def mappings(rows: Rows) -> None:
    pages = matching(rows, PAGE)
    accesses = matching(rows, ACCESS)
    assert len(pages) == len(accesses) == 49
    assert len({r["physical"] for r in pages}) == len({r["page"] for r in pages}) == 49
    assert len({r[k] for r in pages for k in ("source", "destination")}) == 98
    allocated = set()
    for i, event in enumerate(rows):
        if event["event"] == "initial task supervisor reply" and event["partition"] == 33:
            if event["operation"] == 19 and event["status"] == 0:
                allocated.add(event["r3"])
        if event["event"] == PAGE:
            view, result = rows[i-1], rows[i+1]
            assert (view["operation"], view["status"], view["r3"]) == (5, 0, result["handle"])
            assert (result["partition"], result["operation"], result["status"]) == (33, 21, 0)
            assert result["r3"] in allocated
            allocated.remove(result["r3"])
    assert not allocated
    for page, access in zip(pages, accesses, strict=True):
        assert not (page["page"] | page["physical"]) & 4095
        assert not (page["source"] | page["destination"]) & 63
        assert page["owner"] == 0x247DC000 and page["page"] & ~0x1FFFFFF == 0x1A000000
        assert page["physical"] == access["physical"] and page["page"] == access["page"]
        assert rows.index(page) < rows.index(access) and access["task"] == BEACON
        assert (access["pc"], access["offset"], access["size"], access["write"]) == (0x17A54C8, 0, 4, 1)
    send, child, switch = rows[-3:]
    assert send["event"] == COPY and send["sender"] == switch["task"] == BEACON
    assert child["event"] == "cold startup peer scheduled" and child["name"] == "beacon_notifier"
    assert (switch["handle"], switch["operation"], switch["state"]) == (108, 152, 21)
    assert child["task"] == switch["next_task"] == 0x249E3000 and child["entry"] == switch["pc"]


def check(rows: Rows) -> None:
    assert len(rows) == 2448
    handoff(rows)
    local_services(rows)
    workers(rows)
    mappings(rows)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(RESUME, "entry"), (CLOCK, "counter"), (CLOCK, "target"), (CALL, "operation"),
                (COPY, "reference"), (COPY, "stores"), (HOST, "endpoint"), (CHILD, "priority"),
                (TRANSFER, "acquired"), (READ, "length"), (PAIR, "task"), (PAGE, "physical"), (PAGE, "source"), (ACCESS, "pc")]
    verify(EXPECTED, "BEACON_START", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
