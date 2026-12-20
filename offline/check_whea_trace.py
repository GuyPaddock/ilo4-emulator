"""Verify CHIF's layout control and the first HEALTH binding to the published SMIF endpoint."""

from hashlib import sha256
import json
from pathlib import Path
import struct
import sys

from check_handler_trace import EXPECTED as HANDLER, SCHEDULE, single
from check_smif_trace import EXPECTED as SMIF, LOOKUP, RESUME, SUPERVISOR, SWITCH, load_rows, matching

EXPECTED = SMIF.with_name("chif-whea.ndjson.gz")
Rows = list[dict]
OFFSET = 0x7000
ASM = 0x172000


def read_log(path: Path) -> Rows:
    runs = []
    with path.open() as stream:
        for line in stream:
            if line.startswith(("CHIF_WHEA_ZERO ", "CHIF_WHEA ")):
                label, raw = line.split(" ", 1)
                runs.append(dict(offset=0 if label == "CHIF_WHEA_ZERO" else OFFSET, events=json.loads(raw)))
    return runs


def check_input(zero: Rows, rows: Rows) -> None:
    """Verify that the two runs agree through UEFI delivery and differ at the layout decision."""
    for run, offset in ((zero, 0), (rows, OFFSET)):
        initial = bytearray(32768)
        initial[106] = 1  # The existing backing has one nonzero byte at this checkpoint.
        assert run[0]["event"] == "synthetic ASM layout"
        assert run[0]["original"] == sha256(initial).hexdigest()
        assert (run[0]["offset"], run[0]["size"]) == (offset, 0)
        struct.pack_into("<I", initial, 24, offset)
        assert run[0]["digest"] == sha256(initial).hexdigest()
    lookup = single(rows, LOOKUP, name="uefi_api", partition=11)
    query = single(rows, "CHIF UEFI query")
    reply = single(rows, "CHIF UEFI reply")
    copy = single(rows, "native single-page service copy")
    decision = single(rows, "CHIF WHEA input")
    assert lookup["previous_total"] == 306 and lookup["new_total"] == lookup["handle"] == query["handle"] == 307
    assert query["command"] == 1 and query["length"] == 292
    assert lookup["task"] == query["task"] == copy["worker"] == reply["client"] == decision["task"]
    assert (query["tx"], query["rx"], reply["task"]) == (copy["rx"], copy["tx"], copy["task"])
    assert (copy["length"], copy["declared"], copy["reply"]) == (152, 152, 1)
    assert reply["status"] == decision["result"] == 0
    assert (decision["base"], decision["end"]) == (ASM, ASM + 32767)
    selected = single(rows, "CHIF WHEA selection")
    before = single(zero, "CHIF WHEA selection")
    assert zero[1:zero.index(before)] == rows[1:rows.index(selected)]
    assert before["count"] == selected["count"] == 4
    assert before["start"] == ASM + 0x50000 and selected["start"] == ASM + OFFSET
    assert matching(zero, "CHIF board sample") == matching(rows, "CHIF board sample")
    assert [(r["physical"], r["value"]) for r in matching(zero, "CHIF board sample")] == [(0x80200070, 0)] * 2
    assert (zero[-2]["event"], zero[-2]["address"], zero[-2]["pc"]) == ("CHIF record load", before["start"], 0x2CE74)
    assert (zero[-1]["event"], zero[-1]["local"], zero[-1]["descriptor"]) == ("CHIF unmapped record", before["start"], 0)
    assert not matching(zero, "CHIF record store")
    assert rows.index(lookup) < rows.index(query) < rows.index(copy) < rows.index(reply) < rows.index(decision)


def check_records(rows: Rows) -> None:
    pages = matching(rows, "CHIF shared ASM page")
    assert [(r["local"], r["descriptor"]) for r in pages] == [(ASM, 0xD0000FF2), (ASM + OFFSET, 0xD0007FF2)]
    expected = bytearray(32768)
    expected[106] = 1
    struct.pack_into("<I", expected, 24, OFFSET)
    loads = matching(rows, "CHIF record load")
    stores = matching(rows, "CHIF record store")
    finish = single(rows, "CHIF records initialized")
    assert len(loads) == 4 and len(stores) == 16 and finish["pc"] == 0x2CF54
    for i, load in enumerate(loads):
        base = OFFSET + 1024 * i
        assert (load["index"], load["address"]) == (i, ASM + base)
        group = stores[3*i:3*i+3]
        assert [(r["offset"], r["width"], r["value"]) for r in group] == [
            (base, 4, int.from_bytes(b"CPER", "little")), (base + 20, 4, 0), (base + 115, 1, 0)]
        assert rows.index(load) < rows.index(group[0]) < rows.index(group[-1]) < rows.index(finish)
        expected[base:base+4] = b"CPER"
        later = stores[12+i]
        assert (later["offset"], later["width"], later["value"]) == (base + 20, 4, 0)
        assert rows.index(later) > rows.index(finish)
    assert sha256(expected).hexdigest() == finish["digest"]


def check_peers(rows: Rows) -> None:
    pair = single(rows, "deferred BLACKBOX pair")
    delivery = single(rows, "deferred BLACKBOX delivery")
    reply = single(rows, "deferred BLACKBOX reply")
    for field in ("request", "task", "peer", "worker"):
        assert pair[field] == delivery[field] == reply[field]
    assert pair["sha256"] == delivery["sha256"] and pair["size"] == delivery["received"] == 4164
    assert delivery["pages"] == 5 and delivery["cursor"] == pair["local"] + 32
    assert pair["selected"] != pair["worker"] and reply["count"] == 8 and reply["selected"] == pair["task"]
    assert rows.index(pair) < rows.index(delivery) < rows.index(reply)

    monitor = single(rows, SCHEDULE, name="reset_monitor")
    assert monitor["entry"] == 0x12CB4
    active = single(rows, SWITCH, partition=11, handle=monitor["handle"], operation=54)
    assert active["next_task"] == monitor["task"] and active["pc"] == monitor["entry"]
    queued = single(rows, "provider client send", task=monitor["task"], depth=1)
    switch = rows[rows.index(queued)-1]
    assert (switch["event"], switch["task"], switch["priority"], switch["state"]) == (SWITCH, monitor["task"], 190, 21)
    assert queued["peer"] == switch["priority"] and queued["name"] == "iLOEvents"
    receive = single(rows, "event receive in client context", client=monitor["task"])
    ref = single(rows, "provider client reference", task=monitor["task"])
    answer = single(rows, "provider client reply", client=monitor["task"], second=1)
    assert queued["request"] == ref["tx"] == answer["request"]
    assert queued["worker"] == receive["task"] == ref["worker"] == answer["task"]
    assert receive["receive"] == ref["rx"] == answer["receive"]
    assert rows.index(queued) < rows.index(receive) < rows.index(ref) < rows.index(answer)


def check_platform(rows: Rows) -> None:
    init = single(rows, SCHEDULE, name="platdef_init_task")
    update = single(rows, SCHEDULE, name="chif_platdef_update")
    query = single(rows, SUPERVISOR, partition=11, operation=7, handle=14)
    view = single(rows, "CHIF platform definition view")
    assert (init["entry"], update["entry"]) == (0x78AC4, 0x78970)
    assert view["task"] == update["task"] and query["status"] == 0
    assert query["r3"] == view["base"] == 0x127000 and view["other"] == 0x18F000
    assert view["length"] == 0x30000 and view["matching"] == 3
    assert view["descriptors"] == [p for p in range(0x2295BFF2, 0x2298CFF2, 4096) if p != 0x22974FF2]
    assert rows.index(init) < rows.index(query) < rows.index(update) < rows.index(view)


def check_binding(rows: Rows, wait: dict, record: dict) -> None:
    elapsed = single(rows, "HEALTH SMIF timer elapsed")
    for field in ("task", "timer", "frame", "deadline", "attempt"):
        assert elapsed[field] == wait[field]
    assert elapsed["now"] == wait["deadline"] and elapsed["attempt"] == 2
    first, health = matching(rows, LOOKUP, name="smif_service")
    assert (first["partition"], health["partition"]) == (7, 8)
    assert first["response_word"] == health["response_word"] == 0
    assert first["target"] == health["target"] == record["endpoint"]
    assert rows.index(elapsed) < rows.index(first) and rows[-1] is health
    resumed = single(rows, RESUME, partition=8)
    page = single(rows, "HEALTH SMIF reply page")
    assert page["task"] == resumed["task"] == health["task"] == wait["task"]
    assert resumed["entry"] == elapsed["frame"][1] and health["handle"] == 100
    assert health["descriptor"] == wait["descriptor"] == 0x155F64
    assert health["first_page"] != health["second_page"] == page["physical"]
    assert page["local"] == 0x15605C and health["cursor"] == page["local"] + 16
    assert rows.index(first) < rows.index(resumed) < rows.index(page) < rows.index(health)


def check(zero: Rows, rows: Rows, wait: dict, record: dict) -> None:
    check_input(zero, rows)
    check_records(rows)
    check_peers(rows)
    check_platform(rows)
    check_binding(rows, wait, record)


def controls(zero: Rows, rows: Rows, wait: dict, record: dict) -> int:
    cases = (
        ("CHIF unmapped record", "descriptor", 1), ("synthetic ASM layout", "size", 4096),
        ("CHIF UEFI query", "command", 2), ("CHIF UEFI reply", "status", 1),
        ("CHIF shared ASM page", "descriptor", 0), ("CHIF WHEA selection", "count", 3),
        ("CHIF record store", "width", 1), ("CHIF records initialized", "digest", ""),
        ("deferred BLACKBOX delivery", "sha256", ""), ("deferred BLACKBOX reply", "count", 4),
        ("event receive in client context", "receive", 0), ("CHIF platform definition view", "matching", 0),
        ("CHIF platform definition view", "descriptors", []), ("HEALTH SMIF timer elapsed", "deadline", 0),
        ("HEALTH SMIF reply page", "physical", 0), (LOOKUP, "target", 0), (LOOKUP, "cursor", 0),
    )
    for label, field, value in cases:
        control = label == "CHIF unmapped record"
        changed = (zero if control else rows).copy()
        i = max(i for i, r in enumerate(changed) if r["event"] == label)
        assert changed[i][field] != value
        changed[i] = dict(changed[i], **{field: value})
        try:
            check(changed if control else zero, rows if control else changed, wait, record)
        except AssertionError:
            continue
        raise AssertionError((label, field))
    return len(cases)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous, = (r["events"] for r in load_rows(SMIF) if r["sample"] == 0)
    pending = matching(previous, "HEALTH SMIF timer pending")[-1]
    directory = single(load_rows(HANDLER), "SMIF directory record verified")
    archive = load_rows(EXPECTED)
    actual = read_log(Path(sys.argv[1])) if len(sys.argv) == 2 else archive
    assert [r["offset"] for r in actual] == [0, OFFSET]
    base, continuation = [r["events"] for r in actual]
    check(base, continuation, pending, directory)
    count = controls(base, continuation, pending, directory)
    assert archive == actual
    print(f"Verified the {len(base)}-event control, {len(continuation)} events through HEALTH's SMIF binding "
          f"and {count} negative controls.")
