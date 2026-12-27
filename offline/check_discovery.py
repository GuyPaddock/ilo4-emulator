"""Verify paired and queued OEM transfers, discovery initialization and local IPC."""

import sys

from check_dvi_services import EXPECTED as DVI
from check_fan_deadline import pending_wait, rearmed_wait
from check_fan_rearm import EXPECTED as REARM
from check_media_poll import WAITING
from check_media_resume import BASE, CLOCK, POST, PRIOR, SUPERVISOR
from check_peci_clients_trace import RESUME, SWITCH, verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = BASE.with_name("discovery.ndjson.gz")
FIRST, SECOND, SERVER, CHILD = 0x2509D000, 0x24F5B000, 0x24074000, 0x25093000
STORES = "OEM transfer stores"
LOOKUP = "runtime resource lookup reply"
MAPPED = "private RAM region mapped"
CLEAR = "discovery queue cleared"
SUBMIT = "service queue registration submitted"
REGISTRATION = "discovery_svcs registration reply"
NETWORK = "NetworkService reply delivered"


def oem(rows: Rows) -> None:
    a = single(rows, LOOKUP, task=FIRST, name="OEM_service", response_word=0, handle=70)
    b = single(rows, LOOKUP, task=SECOND, name="OEM_service", response_word=0, handle=63)
    assert a["target"] == b["target"] and a["reference"] != b["reference"]
    first, reply, second, last = matching(rows, STORES)
    assert first["rx"] == second["rx"] and first["tx"] != second["tx"]
    for call, result, client in ((first, reply, FIRST), (second, last, SECOND)):
        assert (call["sender"], call["receiver"]) == (client, SERVER)
        assert (result["sender"], result["receiver"]) == (SERVER, client)
        assert (call["tx"], call["rx"]) == (result["rx"], result["tx"])
        for direction, stores, length in ((0, call, 144), (1, result, 272)):
            assert stores["words"] * 4 == stores["count"] == length
            copied = single(rows, "native single-page service copy", task=stores["sender"], worker=stores["receiver"],
                            tx=stores["tx"], rx=stores["rx"], reply=direction, length=length, declared=length)
            assert rows[rows.index(copied) + 1] is stores
    paired = single(rows, "OEM worker selected with pending client", task=SERVER, client=FIRST,
                    tx=first["tx"], rx=first["rx"], selected=SECOND)
    queued = single(rows, "second OEM client waiting", task=SECOND, tx=second["tx"], handle=63)
    ordered(rows, a, b, first, paired, queued, reply, second, last)


def discovery(rows: Rows) -> None:
    child = single(rows, "cold startup peer scheduled", task=CHILD, name="discovery_svcs_VCom", entry=0x12138)
    start = single(rows, RESUME, task=CHILD, partition=38, entry=child["entry"])
    constructor = single(rows, "discovery service constructor", task=CHILD, pc=0x1216C, args=[0x2F850, 0x120D8, 4, 196])
    alloc = single(rows, SUPERVISOR, partition=38, handle=1, operation=19, status=0, r3=82)
    mapped = single(rows, MAPPED, owner=0x25048000, page=start["prefix"] + 0x6000, physical=0x25092000,
                    source=0x2509C700, destination=0x2509C740)
    view = single(rows, SUPERVISOR, partition=38, handle=83, operation=21, status=0, r3=82)
    bounds = single(rows, "discovery queue bounds", task=CHILD, args=[0x6000, 4096, 256, 4])
    first = single(rows, "first region store", address=mapped["page"] + 1036, value=0, size=4)
    complete = single(rows, "first region store completed", physical=mapped["physical"], pc=0x1782B9C)
    clear = single(rows, CLEAR, task=CHILD, start=0x640C, end=0x6C28, stores=519,
                   owner=mapped["owner"], physical=mapped["physical"])
    assert clear["end"] - clear["start"] == clear["stores"] * 4
    submit = single(rows, SUBMIT, task=CHILD, name="discovery_svcs_queue", source=alloc["r3"], mutex=84, ready=85)
    queue = single(rows, "service queue registration reply", task=CHILD, name=submit["name"],
                   cursor=submit["descriptor"] + 64, response_word=0)
    removal = single(rows, "service name removal reply", task=CHILD, name="discovery_svcs", response_word=138)
    service = single(rows, "discovery_svcs registration submitted", task=CHILD, name=removal["name"])
    reply = single(rows, REGISTRATION, task=CHILD, transferred=1, cursor=service["descriptor"] + 32, response_word=0)
    ordered(rows, child, start, constructor, alloc, mapped, bounds, first, complete, clear, submit, queue, removal, service, reply)
    ordered(rows, alloc, view, bounds)
    send = single(rows, "NetworkService request delivered", sender=SECOND, receiver=0x2250F000, length=860)
    back = single(rows, NETWORK, sender=send["receiver"], receiver=SECOND, tx=send["rx"], rx=send["tx"], length=860)
    assert rows[-1]["event"] == SWITCH and rows[-1]["next_task"] == SECOND
    ordered(rows, reply, send, back, rows[-1])


def check(rows: Rows) -> None:
    assert len(matching(rows, RESUME)) == 55 and len(matching(rows, CLOCK)) == 26
    assert all("path" not in r and "digest" not in r for r in rows)
    oem(rows)
    discovery(rows)
    arm, earlier = pending_wait()
    prefix = load_rows(REARM) + load_rows(DVI) + load_rows(POST) + load_rows(PRIOR) + load_rows(BASE) + load_rows(WAITING)
    _, gap = rearmed_wait(arm, earlier, prefix + rows)
    assert gap == 180332791


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(STORES, "tx"), (STORES, "words"), ("second OEM client waiting", "tx"),
                (MAPPED, "owner"), (MAPPED, "physical"), (MAPPED, "source"), (CLEAR, "stores"),
                (CLEAR, "end"), (SUBMIT, "ready"), (REGISTRATION, "cursor"), (NETWORK, "rx")]
    verify(EXPECTED, "DISCOVERY", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
