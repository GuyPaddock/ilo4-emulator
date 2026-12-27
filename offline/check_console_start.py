"""Verify scheduled console initialization up to the first shared-memory byte."""

import sys

from check_ers_services import CLIENT, EXPECTED as PRIOR, NOTICE, STOP as PENDING
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PRIOR.with_name("console-start.ndjson.gz")
SAMPLE = "modeled console byte"
STORE = "console byte store"
PEER = "cold startup peer scheduled"
LOOKUP = "runtime resource lookup reply"
QUEUE = "console queue references"
SEND = "provider client send"
REFERENCE = "provider client reference"
REQUEST = "partition 27 filesystem request"
COMPLETE = "PJFS client reply completed"
STOP = "text console shared read pending"
TEXT = 0x24250000
POWER = 0x2424E000


def check(rows: Rows) -> None:
    prior = load_rows(PRIOR)
    assert prior[-1]["event"] == PENDING and prior[-1]["physical"] == 0xC00000AF
    assert not matching(rows, "idle clock delivery")
    assert all(k not in ("path", "digest", "sha256") for r in rows for k in r)
    sample = single(rows, SAMPLE, task=CLIENT, value=0)
    store = single(rows, STORE, task=CLIENT, value=sample["value"] & 0xF7, pc=0x12234)
    assert rows[:2] == [sample, store]
    peers = matching(rows, PEER)
    assert [(p["handle"], p["task"]) for p in peers] == [
        (98, 0x2425A000), (138, 0x24252000), (155, TEXT), (175, POWER), (195, 0x2424B000)]
    assert matching(rows, NOTICE) == [single(prior, NOTICE)] * 4
    serial = single(rows, LOOKUP, name="SerialDev0", task=CLIENT, handle=111, target=0x221BF180, response_word=0)
    missing = single(rows, LOOKUP, task=peers[0]["task"], name="CLISSHListener", response_word=138)
    delay = single(rows, "native peer timer wait", task=missing["task"], handle=114, remaining_q32=1 << 32)
    ordered(rows, store, peers[0], serial, missing, delay)
    regions = matching(rows, LOOKUP, task=TEXT, response_word=0)
    assert [(r["name"], r["handle"]) for r in regions] == [
        ("MRVIDEORAM", 188), ("MRSHMW", 208), ("MR800EF", 214)]
    assert len({r["target"] for r in regions}) == 3
    requests = matching(rows, REQUEST, task=CLIENT)
    assert [r["command"] for r in requests] == [18, 8, 18, 8, 13, 9, 18, 8, 12, 9, 18]
    headers = matching(rows, "partition 27 filesystem header and path delivered", client=CLIENT)
    assert [r["descriptor"] for r in headers] == [r["descriptor"] for r in requests]
    completed = matching(rows, COMPLETE, task=CLIENT, status=0)
    assert [r["second_bytes"] for r in completed] == [28, 0, 28, 0, 0, 0, 28, 0, 6, 0]
    for req, header, reply in zip(requests[:-1], headers[:-1], completed, strict=True):
        assert req["reply_capacity"] == reply["second_bytes"]
        ordered(rows, req, header, reply)
    link = single(rows, LOOKUP, name="iLOEvents", task=POWER, handle=211, response_word=0)
    ref = single(rows, REFERENCE, task=POWER, kind=2, handle=409)
    send = single(rows, SEND, name=link["name"], task=POWER, handle=link["handle"], worker=ref["worker"],
                  request=ref["tx"], peer=ref["rx"], server=ref["service"])
    queue = single(rows, QUEUE, name="lcq_live_logs", task=peers[-1]["task"], region=215,
                   first=216, second=217, cursor=0x109860)
    stop = single(rows, STOP, task=TEXT, pc=0x17B2794, local=0x10C000, physical=0x67FE2000, size=1)
    ordered(rows, peers[2], regions[0], peers[3], regions[1], link, regions[2], ref, peers[-1], send,
            queue, requests[-1], headers[-1], stop)
    assert rows[-1] is stop


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(SAMPLE, "value"), (STORE, "value"), (PEER, "handle"), (LOOKUP, "target"),
                (NOTICE, "handler"), (REQUEST, "descriptor"), (COMPLETE, "second_bytes"),
                (REFERENCE, "tx"), (SEND, "peer"), (QUEUE, "second"), (STOP, "physical")]
    verify(EXPECTED, "CONSOLE_START", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
