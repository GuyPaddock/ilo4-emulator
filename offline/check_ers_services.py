"""Check ERS local transfers, scheduled peers and the next pending board input."""

import sys

from check_ers_readback import ERS, EXPECTED as PRIOR, STOP as PENDING
from check_peci_clients_trace import verify
from check_task_monitor import COPY, POST, PUBLISHER, EXPECTED as MONITOR
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PRIOR.with_name("ers-services.ndjson.gz")
PAGE = "native InetServer request page"
UNPAIRED = "native InetServer transfer unpaired"
BUFFER = "ERS buffer copied"
SLICE = "ERS parent continued slice"
CLOCK = "idle clock delivery"
SAMPLE = "modeled idle sample"
STORES = "OEM transfer stores"
PEER = "OEM worker selected with pending client"
NOTICE = "partition 27 startup notice delivered"
STOP = "partition 27 board byte pending"
CLIENT = 0x2426A000
OEM = 0x24074000


def local_calls(rows: Rows) -> None:
    pending = load_rows(PRIOR)[-1]
    assert pending["event"] == PENDING and pending["handle"] == 50
    pages = matching(rows, PAGE, task=ERS, server=0x27FFA000, request=0x24C13300, receive=0x2637A280)
    returns = matching(rows, UNPAIRED, task=ERS, handle=50, sender_r0=0, sender_selected=1)
    results = matching(rows, "initial task supervisor reply", partition=35, handle=50, operation=152, status=0)
    assert [r["r3"] for r in results] == [pending["descriptor"], 0x1FECE8, 0x1FECE8]
    assert pages[0] is rows[0]
    chain = []
    for page, done, result, advance in zip(pages, returns, results, (32, 48, 48), strict=True):
        assert page["address"] == 0xE000000 + result["r3"]
        assert done["cursor"] == result["r3"] + advance
        chain.extend((page, done, result))
    buf = single(rows, BUFFER, request=pages[1]["request"], receiver=pages[1]["receive"],
                 address=0xE2038B4, physical=0x24E188B4, destination=0x205243D0)
    assert buf["stores"] == [[0x200B301C, i, 4] for i in (0, 4, 8)] + [[0x200B3038, 12, 4]]
    ordered(rows, pages[1], buf, returns[1])
    child = single(rows, "cold startup peer scheduled", handle=85, task=0x24F54000, name="ers_timers_task")
    slices = matching(rows, SLICE, task=ERS)
    assert [r["pause"] for r in slices] == [0x17B7CB4, 0x1AD7F44, 0x19A7C48, 0x19A8800, 0x1ABB684]
    ordered(rows, *chain, child, *slices)


def exchanges(rows: Rows) -> None:
    post = matching(load_rows(MONITOR), POST, task=PUBLISHER, handle=122)[-1]
    copies = matching(rows, COPY)
    assert len(copies) == 10 and matching(rows, POST) == [post] * 5
    sequence = []
    for i, row in enumerate(copies):
        assert row["endpoint"] == post["endpoint"] and row["peer"] == post["retained"]
        assert row["reference"] == copies[0]["reference"]
        owners = (ERS, PUBLISHER, 0x24C13300, post["record"])
        if i % 2:
            owners = (owners[1], owners[0], owners[3], owners[2])
            assert row["split"] == [1040, 840]
        else:
            assert row["split"] == [328, 4096, 4096, 4096, 3840]
        assert tuple(row[k] for k in ("sender", "receiver", "tx", "rx")) == owners
        assert row["length"] == sum(row["split"]) == 4 * row["stores"]
        sequence.append(row)
        if i % 2:
            sequence.append(matching(rows, POST)[i // 2])
    ordered(rows, *sequence)
    files = matching(rows, "secmgr filesystem request", task=PUBLISHER)
    replies = matching(rows, "partition 19 filesystem reply prepared")
    done = matching(rows, "PJFS client reply completed", task=PUBLISHER, status=0)
    assert [r["command"] for r in files] == [8, 12, 9] * 3
    for request, reply, result in zip(files, replies, done, strict=True):
        assert request["command"] == reply["command"]
        assert request["reply_capacity"] == reply["fourth"] == result["second_bytes"]
        if request["command"] == 12:
            assert request["descriptor"] == 0xEAC0 and result["second_bytes"] == 22
        ordered(rows, request, reply, result)


def check(rows: Rows) -> None:
    assert all(k not in ("path", "digest", "sha256") for r in rows for k in r)
    local_calls(rows)
    exchanges(rows)
    deliveries = matching(rows, CLOCK, operation=153)
    assert [r["counter"] for r in deliveries] == list(range(69442575, 69450576, 1000))
    assert [r["handle"] for r in deliveries] == [47] + [55] * 8
    assert deliveries[0]["task"] == ERS and deliveries[-1]["now"] == 555871310446
    samples = matching(rows, SAMPLE, task=0x2264B000, delay=1000)
    for prev, delay, clock in zip(deliveries[:-1], samples, deliveries[1:], strict=True):
        assert prev["counter"] == delay["base"] and delay["counter"] == clock["counter"]
        assert prev["now"] < clock["deadline"] <= clock["now"]
        ordered(rows, prev, delay, clock)
    peers = matching(rows, PEER, task=OEM, client=CLIENT, selected=0x24070000)
    stores = matching(rows, STORES)
    assert len(peers) == 2 and [r["count"] for r in stores] == [144, 272] * 2
    for i, peer in enumerate(peers):
        send, reply = stores[2*i:2*i+2]
        for r, src, dst, tx, rx in ((send, CLIENT, OEM, peer["tx"], peer["rx"]),
                                    (reply, OEM, CLIENT, peer["rx"], peer["tx"])):
            assert (r["sender"], r["receiver"], r["tx"], r["rx"]) == (src, dst, tx, rx)
            assert r["words"] * 4 == r["count"]
        ordered(rows, deliveries[-1], send, peer, reply)
    notice = single(rows, NOTICE, task=CLIENT, handler=0x24264000, request=0x2412D300, receiver=0x2412DF00, words=24)
    stop = single(rows, STOP, task=CLIENT, pc=0x1222C, local=0x1F100AF, physical=0xC00000AF, size=1)
    ordered(rows, stores[-1], notice, stop)
    assert stop is rows[-1]


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(PAGE, "receive"), (BUFFER, "physical"), (UNPAIRED, "cursor"), (SLICE, "pause"),
                (COPY, "stores"), (POST, "endpoint"), (CLOCK, "counter"), (SAMPLE, "delay"),
                (STORES, "tx"), (PEER, "client"), (NOTICE, "handler"), (STOP, "physical")]
    verify(EXPECTED, "ERS_SERVICES", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
