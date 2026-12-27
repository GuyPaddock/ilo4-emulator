"""Link actual copies to the DVI directory and the later partition 19 publication."""

import sys

from check_dvi_services import CLOCK, DIRECTORY, EXPECTED as PRIOR
from check_fan_deadline import pending_wait, rearmed_wait
from check_fan_rearm import DVI, EXPECTED as REARM
from check_peci_clients_trace import RESUME, verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PRIOR.with_name("service-post.ndjson.gz")
CLIENT = 0x24118000
PUBLISHER = 0x23844000
WORKER = 0x2384A000
BINDING = "DVI service binding"
DVI_STORES = "DVI transfer stores"
HOST_STORES = "host transfer stores"
COPY = "native single-page service copy"
LOCAL = "partition 19 local transfer"
PAGE = "partition 19 nested reply page"
LOOKUP = "runtime resource lookup reply"
POST = "service receive linked to directory"
FILES = "secmgr filesystem request"
DONE = "PJFS client reply completed"
COUNTER = "partition 19 modeled counter word"


def exchange(rows: Rows, label: str, client: int, server: int, sizes: tuple[int, int]):
    sent = single(rows, label, sender=client, receiver=server, count=sizes[0])
    returned = single(rows, label, sender=server, receiver=client, tx=sent["rx"], rx=sent["tx"], count=sizes[1])
    for i, stores in enumerate((sent, returned)):
        copy = single(rows, COPY, task=stores["sender"], worker=stores["receiver"],
                      tx=stores["tx"], rx=stores["rx"], length=sizes[i], reply=i, advance=32 >> i)
        assert stores["words"] * 4 == copy["declared"] == sizes[i]
        assert rows[rows.index(copy) + 1] is stores
    ordered(rows, sent, returned)
    return sent, returned


def transfers(rows: Rows, prior: Rows) -> None:
    entry = single(prior, DIRECTORY, name="vcom_dvi_svc", task=DVI, tag=131)
    assert rows[0]["task"] == prior[-2]["next_task"] == CLIENT and rows[0]["entry"] == prior[-2]["pc"]
    sent, returned = exchange(rows, DVI_STORES, CLIENT, DVI, (36, 64))
    binding = single(rows, BINDING, index=entry["index"], endpoint=entry["endpoint"], retained=entry["server"],
                     receive=sent["rx"], client=CLIENT, server=DVI, reply=False)
    reverse = single(rows, BINDING, reply=True)
    assert reverse == dict(binding, reply=True)
    client, response = exchange(rows, HOST_STORES, PUBLISHER, 0x240A6000, (268, 268))
    wait = single(rows, "iLOService paired and queued receives", client=client["tx"], paired=client["rx"])
    assert wait["queued"] != wait["paired"]
    low, high = matching(rows, COUNTER, task=PUBLISHER, size=4)
    assert low["value"] == high["value"] == 0
    assert (low["physical"], high["physical"]) == (0xC0000088, 0xC000008C)
    ordered(rows, binding, sent, reverse, returned, client, wait, response, low, high)


def filesystem(rows: Rows) -> None:
    calls = matching(rows, FILES)
    results = matching(rows, DONE)
    small = [(8, 0), (12, 22), (9, 0)]
    split = [(8, 0), (12, 2048), (12, 24), (9, 0)]
    expected = small * 2 + split * 2 + small
    assert len(calls) == len(results) == len(expected)
    sequence = []
    for i, (call, result, (command, capacity)) in enumerate(zip(calls, results, expected, strict=True)):
        assert call["task"] == result["task"] == (WORKER if 6 <= i < 14 else PUBLISHER)
        assert (call["command"], call["reply_capacity"]) == (command, capacity)
        assert (result["status"], result["first_bytes"], result["second_bytes"]) == (0, 16, capacity)
        sequence.extend((call, result))
    ordered(rows, *sequence)


def publication(rows: Rows) -> None:
    page = single(rows, PAGE, task=PUBLISHER, local=0xC04C)
    lookup = single(rows, LOOKUP, task=PUBLISHER, name="secmgr_config", descriptor=0xBF54,
                    handle=120, second_page=page["physical"], cursor=page["local"] + 16, response_word=0)
    assert lookup["first_page"] != lookup["second_page"]
    a, b, c, d = matching(rows, LOCAL, endpoint=lookup["target"])
    for send, reply in ((a, b), (c, d)):
        assert (send["reply"], send["length"], send["pages"]) == (False, 4620, 5)
        assert (reply["reply"], reply["length"], reply["pages"]) == (True, 4616, 6)
        assert send["source"] + 32 == reply["destination"]
        assert (send["request"], send["receive"]) == (reply["request"], reply["receive"])
    removed = single(rows, "partition 19 name removal reply", name="secmgr_service", response_word=138)
    sent = single(rows, "secmgr_service registration submitted", task=PUBLISHER, handle=5, operation=152)
    reply = single(rows, "secmgr_service registration reply", task=PUBLISHER, response_word=0)
    post = single(rows, POST, task=PUBLISHER, handle=122, retained=reply["server"], endpoint=reply["target"], index=224)
    assert rows[-1]["event"] == CLOCK and rows[-1]["task"] == PUBLISHER
    ordered(rows, page, lookup, a, b, c, d, removed, sent, reply, post, rows[-1])


def check(rows: Rows, prior: Rows, arm: dict, earlier: Rows, rearm: Rows) -> None:
    assert len(matching(rows, RESUME)) == 70 and len(matching(rows, CLOCK)) == 7
    assert all("path" not in row for row in rows)
    transfers(rows, prior)
    filesystem(rows)
    publication(rows)
    _, gap = rearmed_wait(arm, earlier, rearm + prior + rows)
    assert gap == 339272351


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prior, rearm = load_rows(PRIOR), load_rows(REARM)
    arm, earlier = pending_wait()
    controls = [(BINDING, "endpoint"), (DVI_STORES, "words"), (COPY, "advance"), (HOST_STORES, "rx"),
                (COUNTER, "value"), (FILES, "command"), (DONE, "first_bytes"), (PAGE, "physical"),
                (LOOKUP, "cursor"), (LOCAL, "receive"), (LOCAL, "length"), (POST, "endpoint")]
    verify(EXPECTED, "SERVICE_POST", lambda rows: check(rows, prior, arm, earlier, rearm), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
