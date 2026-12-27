"""Check the local ERS exchanges after discovery and stop before PJFS operation 10."""

import sys

from check_discovery import EXPECTED as PRIOR, SECOND as ERS
from check_peci_clients_trace import RESUME, verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PRIOR.with_name("ers-storage.ndjson.gz")
REFERENCE = "ERS SNTP reference observed"
SEND = "SNTPService request delivered"
RETURN = "SNTPService reply delivered"
LOG = "ERS BLACKBOX delivery"
REPLY = "resumed client BLACKBOX reply"
SPLIT = "PJFS split destination verified"
PENDING = "ERS filesystem operation pending"
SNTP = 0x24785000
PJFS = 0x22D3F000


def check(rows: Rows) -> None:
    previous = load_rows(PRIOR)[-1]
    assert rows[0]["task"] == previous["next_task"] == ERS and rows[0]["entry"] == previous["pc"]
    assert len(matching(rows, RESUME)) == 108 and not matching(rows, "idle clock delivery")
    assert all(isinstance(value, (int, bool)) or key == "event" for r in rows for key, value in r.items())
    ref = single(rows, REFERENCE, task=ERS, handle=67, slot=0x24F5A340, endpoint=0x2637E640, retained=0x2478C5C0)
    calls = matching(rows, SEND, sender=ERS, receiver=SNTP)
    replies = matching(rows, RETURN, sender=SNTP, receiver=ERS)
    assert [r["length"] for r in calls] == [8, 148] * 2
    assert [r["length"] for r in replies] == [548, 148] * 2
    for call, reply in zip(calls, replies, strict=True):
        assert (call["tx"], call["rx"]) == (reply["rx"], reply["tx"])
    assert [r["event"] for r in rows if r["event"] in (REFERENCE, SEND, RETURN)] == [REFERENCE] + [SEND, RETURN] * 4
    assert rows.index(ref) < rows.index(calls[0])
    logs = matching(rows, LOG, task=ERS, worker=0x24C05000, handle=69, length=4164)
    returns = matching(rows, REPLY, task=ERS, worker=0x24C05000)
    assert len(logs) == len(returns) == 19
    assert [r["event"] for r in rows if r["event"] in (LOG, REPLY)] == [LOG, REPLY] * 19
    for request, result in zip(logs, returns, strict=True):
        assert (request["request"], request["receive"]) == (result["request"], result["receive"])
        assert result["count"] in (4, 8)

    position = {id(row): i for i, row in enumerate(rows)}
    for task, partition, expected in ((SNTP, 31, [8, 12, 9] * 2), (ERS, 35, [8, 8, 13, 4, 9, 8, 8, 13, 13, 4, 9])):
        events = [f"partition {partition} filesystem {s}" for s in (
            "request", "header and path delivered", "reply prepared")]
        sends = matching(rows, events[0], task=task)
        headers = matching(rows, events[1], client=task, worker=PJFS, header_bytes=72)
        prepared = matching(rows, events[2], task=PJFS)
        results = matching(rows, "PJFS client reply completed", task=task, worker=PJFS, status=0)
        assert [r["command"] for r in sends] == expected
        for send, header, result, done in zip(sends, headers, prepared, results, strict=True):
            assert header["descriptor"] == send["descriptor"] and send["command"] == result["command"]
            assert position[id(send)] < position[id(header)] < position[id(result)] < position[id(done)]
    split = single(rows, SPLIT, task=ERS, worker=PJFS, first=1312, second=736,
                   page=0x16046000, physical=0x22D17000)
    chunks = matching(rows, "PJFS request payload captured", task=ERS)
    assert [r["size"] for r in chunks] == [1292, 2048, 72]
    assert split["first"] + split["second"] == chunks[1]["size"]
    stop = single(rows, PENDING, task=ERS, handle=48, command=10, descriptor=0x1FECFC,
                  path_length=20, capacity=0, data_length=0)
    ordered(rows, chunks[0], chunks[1], split, chunks[2], stop)
    assert stop is rows[-1]


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(REFERENCE, "endpoint"), (SEND, "length"), (RETURN, "rx"), (LOG, "receive"),
                (REPLY, "request"), (SPLIT, "physical"), (SPLIT, "second"), (PENDING, "command"),
                (PENDING, "path_length")]
    verify(EXPECTED, "ERS_STORAGE", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
