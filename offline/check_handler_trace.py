"""Check the CHIF handler, queued logging and SMIF publication from one cold replay."""

from hashlib import sha256
import json
from pathlib import Path
import struct
import sys

from check_sntp_trace import Position, Rows
from check_chif_log import EXPECTED as LOG, LOOKUP, RESUME, SUPERVISOR, SWITCH, load_rows, matching

EXPECTED = LOG.with_name("chif-handler.ndjson.gz")
LABEL = "CHIF_HANDLER "
PC = "CHIF startup instruction"
SCHEDULE = "cold startup peer scheduled"


def read_log(path):
    with path.open() as stream:
        rows, = (json.loads(line[len(LABEL):]) for line in stream if line.startswith(LABEL))
    return rows


def single(rows, event, **values):
    result = matching(rows, event, **values)
    assert len(result) == 1, (event, values)
    return result[0]


def check_logs(prior, rows, index):
    logger = single(prior, SCHEDULE, name="chif_blackbox_logging")["task"]
    split = matching(rows, "CHIF split request")
    assert len(split) == 7
    for entry in split:
        assert entry["task"] == logger and entry["local"] == 0xAFF4
        assert entry["lengths"] == [12, 20] and entry["physical"] == [0x22CCEFF4, 0x22CCD000]
    queued = matching(rows, "CHIF log queued")
    pending = matching(rows, "pending peer send")
    deliveries = matching(rows, "CHIF queued log delivered")
    replies = matching(rows, "CHIF queued log reply")
    assert [r["descriptor"] for r in queued] == [0xAFF4, 0xAFD8, 0xB000]
    last = -1
    for send, wait, copy, reply, count in zip(queued, pending, deliveries, replies, (4, 8, 4), strict=True):
        assert last < index(send) < index(wait) < index(copy) < index(reply)
        assert send["task"] == wait["task"] == copy["task"] == reply["task"] == logger
        assert send["request"] == wait["request"] == copy["request"] == reply["request"]
        assert wait["handle"] == 110 and send["remote"] == wait["remote"]
        assert copy["length"] == 4164 and send["digest"] == copy["digest"]
        assert copy["worker"] == reply["worker"] and copy["receive"] == reply["receive"]
        assert reply["local"] == send["descriptor"] + 32 and reply["count"] == count
        assert reply["lengths"] == ([8, 8] if count == 8 else [16])
        last = index(reply)
    direct = single(rows, "CHIF split direct reply")
    assert direct["task"] == logger and direct["local"] == 0xAFF8 and direct["lengths"] == [8, 8]
    assert direct["count"] == 8 and index(direct) > last


def check_handler(rows, parent, index):
    submit = single(rows, "CHIF handler constructor")
    assert submit is rows[0] and submit["task"] == parent
    assert (submit["pc"], submit["priority"], submit["stack_bytes"], submit["output"]) == (0x10220, 127, 4096, 0x9B5AC)
    call = single(rows, "CHIF handler activation call", task=parent)
    child = single(rows, SCHEDULE, name="chif_handler")
    assert child["entry"] == submit["entry"] == 0x13FC0 and child["handle"] == call["handle"] == 118
    handler = child["task"]
    entry = single(rows, "CHIF handler entry", task=handler)
    prepared = single(rows, "CHIF handler records ready", task=handler)
    data = bytearray(7296)
    for i in range(32):
        struct.pack_into("<I", data, 128 * i + 64, 0x2000 + 100 * i)
    assert prepared["digest"] == sha256(data).hexdigest() and prepared["stores"] == 2048
    lookup = single(rows, LOOKUP, name="IODDOORBELL", task=handler)
    assert lookup["response_word"] == 0 and lookup["handle"] == 131
    write, read = matching(rows, "native doorbell callback")
    assert (write["pc"], write["count"], write["argument"]) == (0x2001B9AC, 1, 0)
    assert (read["pc"], read["count"], read["argument"]) == (0x2001BA8C, 0, handler + 12)
    disable, enable = matching(rows, "native doorbell byte store")
    assert (disable["value"], enable["value"]) == (0, 1)
    first, second = matching(rows, "synthetic quiet doorbell")
    assert (first["pc"], second["pc"]) == (0x13BA0, 0x14A7C)
    assert first["value"] == second["value"] == 0
    assert first["physical"] == second["physical"] == 0x802000D0
    blocked = single(rows, SWITCH, task=handler, operation=153, handle=131)
    wait = single(rows, "CHIF waiting on doorbell", task=handler)
    assert wait["driver"] == write["driver"] == read["driver"] == 0x200EF4A8
    assert wait["reference"] == lookup["reference"] and wait["target"] == lookup["target"]
    assert blocked["state"] == 21 and wait["selected"] == blocked["next_task"]
    assert not matching(rows[index(wait):], RESUME, task=handler)
    order = [call, child, entry, prepared, lookup, write, disable, enable, read, first, second, blocked, wait]
    assert list(map(index, order)) == sorted(map(index, order))
    assert [(r["operation"], r["status"]) for r in matching(rows, SUPERVISOR, partition=11, handle=131)] == [
        (79, 0), (78, 0), (188, 0)]
    return wait


def check_service(
    rows: Rows, parent: int, wait: dict, index: Position, *, populated: bool = False,
) -> None:
    """Check the daemon, namespace growth and service receive through the first wait.

    Args:
        rows: Handler observations ending with the posted receive.
        parent: CHIF initial task.
        wait: Handler's earlier doorbell wait.
        index: Position of an event in this schedule.
        populated: Select the handles and registration slot of the populated run.
    """
    daemon, server = (237, 290) if populated else (234, 287)
    blackbox, xeplat, receive = (301, 302, 303) if populated else (299, 300, 301)
    store = single(rows, "CHIF parent register write", task=parent)
    sample = single(rows, "synthetic CHIF parent read", task=parent)
    assert (store["physical"], store["value"]) == (0x802000D4, 0x4000000)
    assert (sample["physical"], sample["value"]) == (0x802000B2, 0)
    call = single(rows, PC, task=parent, pc=0x1027C)
    init = single(rows, PC, task=parent, pc=0x17464)
    assert index(wait) < index(store) < index(sample) < index(call) < index(init)
    actor = parent
    previous = index(init)
    for name, handle, target, stack in (("smif_daemon", daemon, 0x183C8, 20480),
                                         ("smif_service_TASK", server, 0x17DB8, 8192)):
        constructor = single(rows, "SMIF worker constructor", task=actor, name=name)
        assert constructor["priority"] == 127 and constructor["stack_bytes"] == stack
        activation = single(rows, SUPERVISOR, partition=11, operation=54, handle=handle)
        assert activation["status"] == 0
        child = single(rows, SCHEDULE, handle=handle, name=name)
        assert constructor["entry"] == child["entry"] == target
        actor = child["task"]
        start = single(rows, PC, task=actor, pc=target)
        assert previous < index(constructor) < index(activation) < index(child) < index(start)
        previous = index(start)
        if name == "smif_daemon":
            done = single(rows, PC, task=actor, pc=0x1841C)
            assert done["r0"] == 0 and rows[index(done)-1]["operation"] == 85
            assert previous < index(done)
            previous = index(done)
    growth = [r for r in rows if "previous_total" in r]
    assert len(growth) == 2 and growth[0]["leaf"] == growth[1]["leaf"]
    for row, handle, name in zip(growth, (blackbox, xeplat), ("BLACKBOX", "xeplat_service"), strict=True):
        assert row["name"] == name and row["response_word"] == 0 and row["previous_total"] == handle - 1
        assert row["handle"] == row["new_total"] == handle
        assert row["reference"] == row["leaf"] + ((handle - 54) % 64) * 64
    service = single(rows, "SMIF service entry", task=actor)
    assert (service["handler"], service["request"], service["reply"]) == (0x2A244, 3148, 392)
    removal = single(rows, "service name removal reply", name="smif_service", task=actor)
    assert removal["response_word"] == 138
    registration = single(rows, "smif_service registration reply", task=actor, name="smif_service")
    assert registration["response_word"] == 0 and registration["transferred"] == 1
    record = single(rows, "SMIF directory record verified", task=actor)
    assert previous < index(service) < index(removal) < index(registration) < index(record)
    assert record["index"] == (200 if populated else 198) and record["endpoint"] != record["peer"]
    resumed, post, switch, ready = rows[-4:]
    assert index(record) < index(resumed)
    assert resumed["event"] == RESUME and resumed["task"] == actor
    assert (post["event"], post["partition"], post["operation"], post["status"]) == (SUPERVISOR, 11, 59, 0)
    assert (post["handle"], post["r3"]) == (receive, 304)
    assert (switch["event"], switch["task"], switch["operation"], switch["state"]) == (SWITCH, actor, 56, 21)
    assert ready["event"] == "SMIF receive posted" and ready["task"] == actor
    assert ready["peer"] == record["peer"] and ready["request"] != ready["peer"]
    assert (ready["descriptor"], ready["buffer"], ready["capacity"]) == (0xFE3E4, 0xFE48C, service["request"])
    assert ready["buffer"] + ready["capacity"] <= ready["stack"][0]
    assert not matching(rows, RESUME, partition=8)


def check(prior, rows):
    positions = {id(row): i for i, row in enumerate(rows)}

    def index(row):
        return positions[id(row)]

    parent = prior[-1]["task"]
    assert prior[-1]["pc"] == 0x101EC and rows[0]["prefix"] == prior[-1]["prefix"]
    check_logs(prior, rows, index)
    wait = check_handler(rows, parent, index)
    check_service(rows, parent, wait, index)


def controls(prior, rows):
    cases = (
        ("CHIF handler constructor", "entry", 0), ("CHIF handler records ready", "digest", ""),
        ("CHIF split request", "lengths", [32]), ("CHIF queued log delivered", "request", 0),
        ("CHIF queued log reply", "count", 0), ("CHIF split direct reply", "lengths", [16]),
        ("CHIF waiting on doorbell", "target", 0), ("synthetic quiet doorbell", "value", 1),
        ("native doorbell callback", "count", 5), ("synthetic CHIF parent read", "value", 1),
        ("SMIF worker constructor", "priority", 1), ("SMIF service entry", "request", 392),
        ("service name removal reply", "response_word", 0), ("smif_service registration reply", "transferred", 0),
        ("SMIF directory record verified", "index", 0), (LOOKUP, "new_total", 301),
        ("SMIF receive posted", "peer", 0), ("SMIF receive posted", "capacity", 392),
        ("SMIF receive posted", "buffer", 0),
    )
    for label, field, value in cases:
        i = next(i for i, row in enumerate(rows) if row["event"] == label and field in row)
        assert rows[i][field] != value
        changed = rows.copy()
        changed[i] = dict(rows[i], **{field: value})
        try:
            check(prior, changed)
        except AssertionError:
            continue
        raise AssertionError((label, field))
    return len(cases)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(LOG)
    archive = load_rows(EXPECTED)
    result = read_log(Path(sys.argv[1])) if len(sys.argv) == 2 else archive
    check(previous, result)
    count = controls(previous, result)
    assert result == archive
    print(f"Verified CHIF handler, three queued messages, SMIF registration, {len(result)} events and {count} negative controls.")
