"""Distinguish the queue transfer from the first linked power API directory entry."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_power_api_trial import API, CLOCK, EXPECTED as LAUNCH, SAMPLE, check as check_launch
from check_thermal_workers_trace import RESUME, load_rows, matching, ordered, single

EXPECTED = LAUNCH.with_name("power-registration-trial.ndjson.gz")
TRANSFER = "provider event with endpoint transferred"
QUEUE = "service queue registration submitted"
LINK = "power API directory endpoint"
COPY = "native single-page service copy"


def check(rows):
    assert len(rows) == 344
    assert len(matching(rows, RESUME)) == 44
    assert [r["matches"] for r in matching(rows, SAMPLE)] == [0] * 44
    assert [r["counter"] for r in matching(rows, CLOCK)] == [
        69836583, 69837583, 69837584, 69838584, 69838585]
    copies = matching(rows, COPY)
    assert [r["length"] for r in copies] == [108, 20, 340, 280]
    for sent, received in zip(copies[:2], copies[2:]):
        assert (sent["tx"], sent["rx"], sent["reply"]) == (received["rx"], received["tx"], 0)
        assert received["reply"] == 1
    assert [(r["length"], r["stores"]) for r in matching(rows, "hostService payload copied")] == [
        (4360, 1090), (4364, 1091)]
    single(rows, "power delay argument", task=0x23990000, handle=47, duration=1 << 32)
    transfer = single(rows, TRANSFER, task=API, offered=227, acquired=420, previous_total=419, new_total=420)
    queue = single(rows, QUEUE, task=API, source=251, mutex=252, ready=253, name="pwrmgr_api_queue")
    reply = single(rows, "service queue registration reply", task=API, name=queue["name"], response_word=0)
    link = single(rows, LINK)
    assert (link["task"], link["handle"], link["slot"]) == (API, 255, 241)
    assert (link["server"], link["endpoint"]) == (0x2398B240, 0x26380A40)
    ordered(rows, transfer, queue, reply, link, single(rows, CLOCK, task=API, operation=56, handle=1))


def compare(log, prefix, rows):
    lines = log.read_text().splitlines()
    turns = [json.loads(line.split(" ", 1)[1]) for line in lines if line.startswith("POWER_API_TURN ")]
    assert len(turns) == 92
    assert [r for turn in turns[:48] for r in turn] == prefix
    assert [r for turn in turns[48:] for r in turn] == rows
    assert [line for line in lines if line.startswith("API_")] == [
        "API_SITE 0x1cd50", "API_SITE 0x5e024", "API_HANDLES 226 227", "API_SITE 0x5e1e0",
        "API_SITE 0x5e204", "API_REPLY 0", "API_SITE 0x5f030", "API_TEST 226 0",
        "API_SITE 0x5e220", "API_SITE 0x5e230", "API_SITE 0x1cd80", "API_SITE 0x1881164",
        "API_SITE 0x18811c4"]


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prefix, rows = load_rows(LAUNCH), load_rows(EXPECTED)
    check_launch(prefix)
    check(rows)
    if len(sys.argv) == 2:
        compare(Path(sys.argv[1]), prefix, rows)
    for event, key in [(SAMPLE, "matches"), (COPY, "tx"), (TRANSFER, "offered"), (QUEUE, "mutex"),
                       (LINK, "server"), (LINK, "endpoint"), (CLOCK, "counter")]:
        altered = deepcopy(rows)
        matching(altered, event)[0][key] ^= 1
        try:
            check(altered)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    print("Checked 528 launch and 344 registration events with seven registration negative controls.")
