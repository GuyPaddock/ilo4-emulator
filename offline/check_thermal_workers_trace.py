"""Cross-check native child registration, dispatch and sleep against CPU activation."""

import sys

from check_peci_clients_trace import verify
from check_peci_domains_trace import EXPECTED as DOMAINS, READY as CPU_READY
from check_peci_start_trace import (
    ACTIVATED, CALL, DELIVERY, ENTER, FRAME, IDENTITY, LOOKUP, PREPARED, RESUME, Rows,
    SUPERVISOR, SWITCH, load_rows, matching, single,
)

EXPECTED = DOMAINS.with_name("thermal-workers.ndjson.gz")
READY = "HEALTH thermal child ready"
REPLY = "HEALTH handler reply"
SLEEP = "HEALTH initial sleep"
WAIT = "native peer timer wait"
GROWTH = "HEALTH handler references appended"
COPY = "native single-page service copy"


def ordered(rows: Rows, *events: dict) -> None:
    """Require strict order even if two rows have identical field values."""
    positions = {id(row): i for i, row in enumerate(rows)}
    indices = [positions[id(event)] for event in events]
    assert all(a < b for a, b in zip(indices, indices[1:]))


def registration(rows: Rows, parent: int, ready: dict) -> None:
    """Match one child to both sides of its creation exchange and activation."""
    child = ready["child"]
    prepared, delivery, reply, active = (single(rows, label, child=child) for label in
                                        (PREPARED, DELIVERY, REPLY, ACTIVATED))
    assert prepared["parent"] == delivery["parent"] == ready["parent"] == parent
    assert prepared["handler"] == delivery["handler"] and prepared["state"] == 4
    for key in IDENTITY:
        assert prepared[key] == delivery[key] == active[key] == ready[key]
    refs = delivery["transfers"]
    assert [r["kind"] for r in refs] == [6, 1, 2, 2] and refs[0]["source"] == ready["handle"]
    assert len({r["owner"] for r in refs}) == 1 and len({r["reference"] for r in refs}) == 4
    assert (delivery["tx"], delivery["rx"]) == (reply["tx"], reply["rx"])
    assert reply["fields"] == [128, 0, int.from_bytes(b"FREE", "little"), 0]
    assert active["state"] == 0
    operation = single(rows, SUPERVISOR, partition=8, operation=54, handle=ready["handle"], status=0)
    ordered(rows, prepared, delivery, reply, active, operation, ready)


def entry(rows: Rows, ready: dict, target: int, link: int, size: int, frame_offset: int = 16) -> None:
    """Tie the original stack and entry page to the scheduled worker's first call."""
    child = ready["child"]
    dispatch = matching(rows, RESUME, task=child)[0]
    switch = matching(rows, SWITCH, next_task=child)[0]
    entered, frame, call = (single(rows, label, child=child) for label in (ENTER, FRAME, CALL))
    for key in IDENTITY:
        assert ready[key] == entered[key] == frame[key] == call[key]
    assert dispatch["entry"] == switch["pc"] == entered["pc"] == ready["entry"]
    assert entered["sp"] == switch["sp"] == ready["stack"][1] & ~7
    assert frame["pc"] == entered["pc"] + frame_offset
    assert frame["sp"] == call["sp"] == entered["sp"] - size
    assert (call["pc"], call["lr"]) == (target, link)
    ordered(rows, switch, dispatch, entered, frame, call)


def sleep(rows: Rows, ready: dict, timer: int, seconds: int, link: int) -> None:
    """Match caller input, converted time and actual wait for the same task."""
    task = ready["child"]
    request = single(rows, SLEEP, task=task, name=ready["name"])
    assert (request["link"], request["pc"]) == (link, 0x17A5380)
    assert (request["seconds"], request["fraction"], request["delay_us"]) == (seconds, 0, seconds * 1_000_000)
    assert ready["stack"][0] <= request["argument"] <= ready["stack"][1] - 8
    armed = single(rows, SUPERVISOR, operation=70, handle=timer, status=0)
    wait = single(rows, WAIT, task=task, handle=timer)
    assert wait["remaining_q32"] == seconds << 32
    ordered(rows, single(rows, CALL, child=task), request, armed, wait)


def rom(rows: Rows, dimm: int, mill: int) -> None:
    """Relate the two requests to the one completed response at this boundary."""
    pairs = matching(rows, "PECI ROM request paired")
    assert len(pairs) == 2
    for command, call, task, handle in ((1, pairs[0], dimm, 273), (2, pairs[1], mill, 201)):
        start = single(rows, LOOKUP, task=task, name="romchf_service", handle=handle, response_word=0)
        assert call["task"] == task and call["handle"] == handle
        assert int.from_bytes(bytes.fromhex(call["payload"])[:4], "little") == command
        sent = single(rows, COPY, task=task, worker=call["worker"], length=20, reply=0,
                      tx=call["request"], rx=call["receive"])
        done = single(rows, "PECI ROM request delivered", task=task, request=sent["tx"], receive=sent["rx"])
        assert done["source_cursor"] == call["caller"] + 32 and done["target_cursor"] == call["destination"] + 32
        ordered(rows, start, call, sent, done)
    first = pairs[0]
    reply = single(rows, "PECI ROM reply paired", task=first["worker"], client=dimm)
    assert reply["fields"] == [1, 0, 1]
    received = single(rows, COPY, task=first["worker"], worker=dimm, length=280, reply=1,
                      tx=first["receive"], rx=first["request"], declared=52)
    stores = single(rows, "HEALTH ROM destination stores", task=dimm, tx=received["tx"], rx=received["rx"])
    assert (stores["declared"], stores["written"], stores["counts"]) == (52, 52, [52, 280])
    assert [(offset, size) for _, offset, size in stores["stores"]] == [(k, 4) for k in (*range(0, 52, 4), -64, -64)]
    ordered(rows, first, reply, received, stores, single(rows, SLEEP, task=dimm), pairs[1])


def check(rows: Rows, cpu: dict) -> None:
    """Check creation order, actual dispatches and outstanding work."""
    parent = cpu["parent"]
    assert len(rows) == 461 and rows[0]["task"] == parent
    ready = matching(rows, READY)
    assert [(r["name"], r["handle"], r["entry"]) for r in ready] == [
        ("DIMM temperature mon", 224, 0x44AC8), ("DIMM TSOD bbx", 244, 0x46434),
        ("DIMM SPD bbx", 281, 0x46570), ("millbrook", 89, 0x50A00), ("drvtemp", 193, 0x4AC14)]
    assert [r["priority"] for r in matching(rows, ACTIVATED)] == [127, 126, 126, 127, 127]
    for child in ready:
        registration(rows, parent, child)
    dimm, tsod, spd, mill, drive = ready
    assert drive is rows[-1]
    for child in tsod, spd, drive:
        assert not matching(rows, RESUME, task=child["child"])
    entry(rows, cpu, 0x9B1D0, 0x40564, 68)
    entry(rows, dimm, 0x44A90, 0x44AE0, 36)
    entry(rows, mill, 0x509BC, 0x50A14, 32)
    sleep(rows, cpu, 237, 1, 0x4056C)
    sleep(rows, dimm, 238, 10, 0x44AEC)
    rom(rows, dimm["child"], mill["child"])
    init = single(rows, "HEALTH parent initializer", task=parent, caller=0x15798, pc=0x4AEC8)
    for name, handle, local, physical in (("MR802F0", 193, 0x1F03000, 0x802F0000),
                                         ("MR804F0", 218, 0x1F07000, 0x804F0000)):
        lookup = single(rows, LOOKUP, task=parent, name=name, handle=handle, response_word=0)
        mapped = single(rows, f"HEALTH {name} mapping", local=local, physical=physical, pages=1)
        ordered(rows, init, lookup, mapped, drive)
    growth = single(rows, GROWTH, before=300, after=304)
    assert growth["handles"] == [301, 302, 303, 304]
    delivery = single(rows, DELIVERY, child=drive["child"])
    for i, ref in enumerate(delivery["transfers"]):
        assert ref["owner"] == growth["namespace"] and ref["reference"] == growth["first"] + 64 * i
        assert ref["received"] == growth["handles"][i]
    ordered(rows, mill, init, growth, delivery, drive)


if __name__ == "__main__":
    cpu = single(load_rows(DOMAINS), CPU_READY)
    changes = [(PREPARED, "state"), (DELIVERY, "tx"), (REPLY, "rx"), (ACTIVATED, "priority"),
               (READY, "entry"), (ENTER, "pc"), (FRAME, "sp"), (CALL, "lr"), (WAIT, "remaining_q32"),
               (SLEEP, "seconds"), (SLEEP, "delay_us"), (GROWTH, "first"), (GROWTH, "after"),
               ("HEALTH parent initializer", "caller"), ("HEALTH ROM destination stores", "written"),
               ("HEALTH MR802F0 mapping", "physical"), ("HEALTH MR804F0 mapping", "local"), (COPY, "length")]
    verify(EXPECTED, "THERMAL_WORKERS", lambda rows: check(rows, cpu), changes,
           sys.argv[1] if len(sys.argv) == 2 else None)
