"""Compare scheduled command 10 and ERS readback with the preceding storage transfers."""

import sys

from check_ers_storage import EXPECTED as PRIOR, ERS, PJFS, PENDING
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PRIOR.with_name("ers-readback.ndjson.gz")
SEND = "partition 35 filesystem request"
HEADER = "partition 35 filesystem header and path delivered"
ENTRY = "PJFS command 10 entry"
RETURN = "PJFS command 10 helper return"
STORED = "PJFS command 10 result stored"
REPLY = "partition 35 filesystem reply prepared"
DONE = "PJFS client reply completed"
MATCH = "ERS readback matched"
STOP = "ERS next service pending"


def check(rows: Rows) -> None:
    previous = load_rows(PRIOR)
    pending = single(previous, PENDING, task=ERS, command=10)
    assert pending is previous[-1] and rows[0]["descriptor"] == pending["descriptor"]
    assert all(isinstance(v, int) or k == "event" for r in rows for k, v in r.items())
    assert not matching(rows, "idle clock delivery")
    sends = matching(rows, SEND, task=ERS)
    headers = matching(rows, HEADER, client=ERS, worker=PJFS, selected=PJFS, receive_request=0x22D488C0, header_bytes=72)
    replies = matching(rows, REPLY, task=PJFS)
    completed = matching(rows, DONE, task=ERS, worker=PJFS, status=0, first_bytes=16)
    assert [s["command"] for s in sends] == [10, 8, 12, 12, 9]
    assert [h["path_bytes"] for h in headers] == [pending["path_length"], 30, 0, 0, 0]
    assert [r["first"] for r in replies] == [0xFFFFFFFF, 2, 2048, 72, 0]
    assert [r["second"] for r in replies] == [0xFFFFFFFF, 0, 0, 0, 0]
    entry = single(rows, ENTRY, task=PJFS, worker_record=0x45604, context=0x45580,
                   gate=0x466E0, field=0, bound=2048)
    result = single(rows, RETURN, task=PJFS, pc=0x1DB88, result=0, error=2)
    stored = single(rows, STORED, task=PJFS, pc=0x13FC4, output=entry["worker_record"] + 204)
    assert [r["third"] for r in replies] == [result["error"], 0, 0, 0, 0]
    ordered(rows, headers[0], entry, result, stored, replies[0])
    chain = []
    for send, header, reply, done in zip(sends, headers, replies, completed, strict=True):
        assert send["descriptor"] == header["descriptor"] and send["command"] == reply["command"]
        assert send["reply_capacity"] == reply["fourth"] == done["second_bytes"]
        chain.extend((send, header, reply, done))
    writes = matching(previous, "PJFS request payload captured", task=ERS)
    assert [w["size"] for w in writes] == [1292, 2048, 72]
    for i, (dest, pages) in enumerate(((0x1FE5E4, 2), (0x1FEDE4, 1)), 2):
        length = writes[i - 1]["size"]
        assert completed[i]["second_bytes"] == length
        match = single(rows, MATCH, task=ERS, worker=PJFS, length=length, destination=dest, source_pages=pages)
        ordered(rows, completed[i], match, sends[i + 1])
    stop = single(rows, STOP, task=ERS, handle=50, operation=152, descriptor=0x1FECE4,
                  resume=0x1780A28, slot=0x24C13F00)
    ordered(rows, *chain, stop)
    assert rows[-1] is stop


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(SEND, "descriptor"), (HEADER, "receive_request"), (ENTRY, "gate"), (ENTRY, "bound"),
                (RETURN, "error"), (STORED, "output"), (REPLY, "third"), (DONE, "status"),
                (MATCH, "length"), (MATCH, "source_pages"), (STOP, "slot")]
    verify(EXPECTED, "ERS_READBACK", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
