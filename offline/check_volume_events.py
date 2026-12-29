"""Check event discovery and GPIO dispatch while the HEALTH fan index is populated."""

from pathlib import Path
import sys

from check_event_publication import HANDOFF, check_publication
from check_fan_volume import EXPECTED as VOLUME, HEALTH, SNAPSHOT
from check_health_events import LOOKUP, RESUME
from check_reload_trace import EXPECTED as RELOAD, read_log
from check_thermal_workers_trace import SWITCH, load_rows, matching, ordered, single

EXPECTED = VOLUME.with_name("volume-events.ndjson.gz")
PAIRED = "GPIO request paired before copy"
SLEEP = "HEALTH event timer pending"
WAKE = "HEALTH event timer elapsed"
TRANSFER = "single descriptor event transfer"
INSTRUCTION = "HEALTH event client instruction"
REBUILD = "HEALTH rebuilt index"
RELEASE = "HEALTH reload locks released"
QUEUED = "HEALTH notification queued into Idle"


def continuation(path: Path, prefix: list[dict]) -> list[dict]:
    """Require the cold event digest and all prior occupied observations."""
    cold, observed = read_log(path)
    assert cold == load_rows(RELOAD)[0]
    assert observed[:len(prefix)] == prefix
    return observed[len(prefix):]


def check_gpio(rows: list[dict]) -> None:
    """Separate the sender's preemption from the kernel transfer on another turn."""
    paired = single(rows, PAIRED, task=0x22601000, handle=135, tx=0x22618300,
                    rx=0x2321AFC0, selected=0x22613000, cursor=0x48B74)
    index = rows.index(paired)
    lookup = single(rows, LOOKUP, task=paired["task"], handle=135, name="GpioService", response_word=0)
    preempted, resumed = rows[index-1], rows[index+1]
    assert preempted["event"] == SWITCH and preempted["operation"] == 152
    assert preempted["task"] == paired["task"] and preempted["next_task"] == paired["selected"]
    assert preempted["state"] == 0 and resumed["event"] == RESUME and resumed["task"] == paired["selected"]
    copy = single(rows, "native single-page service copy", task=paired["task"], worker=0x23240000,
                  tx=paired["tx"], rx=paired["rx"], advance=32, length=12, reply=0)
    pos = rows.index(copy)
    switch = rows[pos+1]
    assert switch["event"] == SWITCH and switch["task"] == resumed["task"]
    assert switch["next_task"] == copy["worker"] and switch["handle"] == 133
    assert rows[pos+2]["event"] == RESUME and rows[pos+2]["task"] == copy["worker"]
    ordered(rows, lookup, preempted, paired, resumed, copy, switch)


def check_wakes(rows: list[dict], prefix: list[dict]) -> None:
    """Follow the original timer and saved frame across native clock deliveries."""
    last = prefix[-1]
    timer = prefix[-3]
    waits = matching(rows, SLEEP, task=HEALTH)
    wakes = matching(rows, WAKE, task=HEALTH)
    snapshots = matching(rows, SNAPSHOT)
    replies = matching(rows, LOOKUP, task=HEALTH, name="iLOEvents")
    assert len(waits) == len(wakes) == len(snapshots) == len(replies) == 5
    assert timer["event"] == "runtime lookup timer armed" and timer["handle"] == 66
    assert [r["response_word"] for r in replies] == [138] * 4 + [0]
    frame = waits[0]["frame"]
    assert frame[1] == last["pc"]
    sequence = []
    for i, (wait, wake, reply) in enumerate(zip(waits, wakes, replies, strict=True), 1):
        assert wait["frame"] == wake["frame"] == frame
        assert wait["timer"] == wake["timer"] == timer["record"]
        assert wait["attempt"] == wake["attempt"] == i
        assert wait["deadline"] == wake["deadline"] == wait["now"] + (5 << 32)
        assert wake["now"] == wake["deadline"] and wake["counter"] == timer["board_counter"] + i*5000000
        assert wait["descriptor"] == reply["descriptor"]
        assert snapshots[i-1] == last
        sequence.extend((wait, snapshots[i-1], wake, reply))
    ordered(rows, *sequence)


def check_index(rows: list[dict], prefix: list[dict]) -> None:
    """Distinguish the builder's result from the descriptor visible after unlocking."""
    pages = matching(rows, "HEALTH reload alias", task=HEALTH)
    expected = [(0x9E734, 0x190F84, 2), (0x9F07C, 0x18F000, 4),
                (0x9F088, 0x191005, 1), (0x1782BC0, 0x192000, 4)]
    assert [(r["pc"], r["local"], r["size"]) for r in pages] == expected
    for page in pages:
        offset = (page["local"] & ~4095) - 0x190000
        assert page["physical"] == prefix[-1]["physical"] + offset
        assert page["writable"] == (page is pages[-1])
    host = single(rows, "HEALTH host request", command=9, key="CQSBKT", transport=12, initial_status=1)
    entry = single(rows, "HEALTH index entry", build=3, lr=0x69728, task=HEALTH)
    built, unlocked = matching(rows, REBUILD, task=HEALTH)
    assert (built["pc"], built["count"]) == (0x69728, 6)
    assert (unlocked["pc"], unlocked["count"]) == (0x699C8, 7)
    for index in (built, unlocked):
        assert index["offsets"] == prefix[-1]["offsets"] + list(range(0x23E0, 0x35C0, 208))
        assert index["types"] == [1] + [3] * 7 + [10] * 22
        assert index["registers"] == [16, 17, 18, 19, 20, 21, 0]
        assert index["flags"] == [int(index is unlocked)] * 8
    stores = matching(rows, "HEALTH index store", build=3, offset=0x1F50)
    assert [(r["pc"], r["width"], r["value"]) for r in stores[-3:]] == [
        (0x9D608, 2, 6), (0x9CDFC, 2, 0), (0x9F318, 2, 7)]
    release = single(rows, RELEASE, descriptor=7, handles=prefix[-1]["locks"])
    assert release["table"] == unlocked["table"] != built["table"]
    assert release["stores"] == 5439 and release["nonzero"] == 1081
    ordered(rows, *pages[:3], host, pages[3], entry, stores[-3], built, *stores[-2:], unlocked, release)


def check_delivery(rows: list[dict]) -> None:
    """Check the two actual transfers and the separate final blocked submission."""
    post = single(rows, "provider event paired during HEALTH wait", task=HEALTH, retries=4)
    provider = single(rows, HANDOFF)["task"]
    check_publication(rows[:rows.index(post)+1], provider)
    offer = single(rows, "provider event with endpoint transferred", task=0x23219000, length=40)
    sent = single(rows, "native iLOEvents send", task=offer["task"], handle=52)
    assert offer["worker"] == sent["receiver"] == post["worker"]
    assert offer["rx"] == sent["paired"] == post["request"] and offer["tx"] == sent["sender"]
    assert offer["service"] == sent["server"] == post["endpoint"]
    restarts = matching(rows, "supervisor restart", task=0x24118000, operation=185)
    assert [(r["prior_r3"], r["next_r3"]) for r in restarts] == [(60920, 60928), (60928, 61056), (61056, 61080)]
    reference = single(rows, "provider client reference", task=0x22609000, kind=2)
    assert reference["rx"] == post["request"] and reference["service"] == post["endpoint"]
    lookup = single(rows, LOOKUP, task=HEALTH, name="iLOEvents", response_word=0)
    binding = single(rows, "provider binding resolved by endpoint", name="iLOEvents", task=HEALTH)
    assert lookup["handle"] == binding["handle"] == 90 and lookup["reference"] == binding["reference"]
    assert lookup["target"] == binding["endpoint"] and binding["server"] == post["endpoint"]
    worker = binding["worker"]
    assert worker == post["worker"] and binding["receive"] == post["request"]
    first, second = matching(rows, TRANSFER, client=HEALTH)
    send, pending = matching(rows, "provider client send", name="iLOEvents", task=HEALTH)
    assert send["request"] == first["request"] == second["request"] == pending["request"]
    for transfer in (first, second):
        assert transfer["count"] == 40 and transfer["task"] == worker
        assert transfer["receive"] == binding["receive"]
    for request in (send, pending):
        assert request["worker"] == worker and request["handle"] == lookup["handle"]
        assert request["peer"] == 127 and request["depth"] == 1 and request["server"] == binding["server"]
    assert first["message"] == [4, 0, 0, 0, 0, 0, 0, 127, 0, 0]
    assert second["message"] == [2, 0, 0, 0, 0, 0, 0, 126, 0, 0]
    assert (first["operation"], first["saved_r0"]) == (152, 90)
    assert (second["operation"], second["saved_r0"]) == (59, 58)
    call, last = matching(rows, INSTRUCTION, task=HEALTH, pc=0x7E46C)
    assert call["r0"] == last["r0"] == binding["handle"]
    returned = single(rows, INSTRUCTION, task=HEALTH, pc=0x7E470, r0=0)
    assert call["sp"] == returned["sp"]
    caller = single(rows, INSTRUCTION, task=HEALTH, pc=0x64A28, r0=0)
    loaded = single(rows, "HEALTH platform load return", result=0)
    notice = single(rows, "HEALTH event call", code=126)
    resumed = single(rows, INSTRUCTION, task=HEALTH, pc=0x699D0, r0=0)
    sleep = matching(rows, "native peer timer wait", task=worker)[-1]
    assert sleep["handle"] == 167 and sleep["remaining_q32"] == 429496
    idle = rows[-1]
    assert idle["event"] == QUEUED and idle["task"] == HEALTH and idle["handle"] == pending["handle"]
    assert idle["request"] == pending["request"] and idle["resume"] == 0x1780A28
    assert idle["idle"] == 0x221C3000 and idle["message"] == [4, 0, 0, 0, 0, 0, 0, 128, 0, 0]
    ordered(rows, post, offer, sent, *restarts, reference, lookup, call, binding, first, returned, caller, loaded,
            single(rows, "HEALTH host request"), single(rows, RELEASE), notice, send,
            second, sleep, resumed, last, pending, idle)


def check(rows: list[dict], prefix: list[dict]) -> None:
    check_gpio(rows)
    check_wakes(rows, prefix)
    check_index(rows, prefix)
    check_delivery(rows)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prefix = load_rows(VOLUME)
    rows = load_rows(EXPECTED)
    check(rows, prefix)
    if len(sys.argv) == 2:
        assert continuation(Path(sys.argv[1]), prefix) == rows
    for label, key in ((PAIRED, "selected"), (WAKE, "frame"), (SNAPSHOT, "count"),
                       (TRANSFER, "message"), (REBUILD, "registers"), (RELEASE, "descriptor"),
                       (QUEUED, "message")):
        row = next(r for r in rows if r["event"] == label and (label != TRANSFER or r["client"] == HEALTH))
        original, row[key] = row[key], None
        try:
            check(rows, prefix)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"accepted altered {label} {key}")
        finally:
            row[key] = original
    print(f"Checked {len(rows)} events, five wakes, transfers 127 and 126, index rebuild and queued 128.")
