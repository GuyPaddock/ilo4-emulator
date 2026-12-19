"""Link the HEALTH semaphore, device mapping and NetworkService retries to one cold startup."""

from pathlib import Path
import sys

from check_event_delivery import load_rows
from check_event_return import DELIVERY, EXPECTED as RETURN, INSTRUCTION, after_delivery
from check_health_events import LOOKUP, RESUME
from check_provider_receive_trace import matching

EXPECTED = RETURN.with_name("health-network-wait.ndjson.gz")
PENDING = "HEALTH network timer pending"
ELAPSED = "HEALTH network timer elapsed"
MAPPING = "HEALTH MR81000 mapping"
SUPERVISOR = "initial task supervisor reply"


def after_return(path: Path, earlier: list[dict]) -> list[dict]:
    events = after_delivery(path, load_rows(DELIVERY))
    assert events[:len(earlier)] == earlier
    return events[len(earlier):]


def check_mapping(previous: dict, rows: list[dict]) -> None:
    """Check the registration transfer and map through the slot returned by this lookup."""
    task = previous["task"]
    assert previous["event"] == "SAWBASE registration reply" and previous["response_word"] == 0
    directory = rows[0]
    assert directory["event"] == "SAWBASE directory link" and directory["task"] == task
    assert 0 <= directory["index"] < 1024 and directory["link"] != directory["semaphore"]
    saw, region, network = matching(rows, LOOKUP, task=task)
    assert saw["name"] == "SAWBASE" and saw["target"] == directory["semaphore"] != 0
    assert saw["handle"] != previous["handle"] and saw["response_word"] == 0
    assert region["name"] == "MR81000" and region["response_word"] == 0
    assert region["reference"] != saw["reference"] and region["handle"] != saw["handle"]
    assert network["name"] == "NetworkService" and network["response_word"] == 138
    mapping, = matching(rows, MAPPING, task=task)
    assert (mapping["local"], mapping["physical"], mapping["pages"]) == (0x600000, 0x81000000, 4096)
    assert mapping["target"] == region["target"] and mapping["source"] == region["handle"]
    view = mapping["view"]
    base, = matching(rows, SUPERVISOR, operation=7, handle=view)
    assert base["status"] == 0 and base["r3"] == mapping["local"]
    bound, = matching(rows, SUPERVISOR, operation=21, handle=view)
    assert bound["r3"] == region["handle"] and bound["status"] == 0
    assert rows.index(saw) < rows.index(base) < rows.index(region) < rows.index(mapping)
    assert rows.index(mapping) + 1 == rows.index(bound) < rows.index(network)


def check_retries(earlier: list[dict], rows: list[dict]) -> None:
    """Each retry must follow the previous deadline and resume the original task frame."""
    task = earlier[-1]["task"]
    prior, = matching(earlier, "HEALTH event timer elapsed", task=task)
    assert prior["attempt"] == 5 and prior["deadline"] == prior["now"]
    waits = matching(rows, PENDING, task=task)
    wakes = matching(rows, ELAPSED, task=task)
    assert len(waits) == 3 and len(wakes) == 2 and waits[-1] is rows[-1]
    assert len(matching(rows, LOOKUP, name="NetworkService", task=task)) == 3
    assert not matching(rows, "HEALTH event timer pending", task=task)
    positions = {id(r): i for i, r in enumerate(rows)}
    check_mapping(earlier[-1], rows[:positions[id(waits[0])]])
    start = 0
    resumed = []
    for i, wait in enumerate(waits):
        end = positions[id(wait)]
        turn = rows[start:end]
        lookup, = matching(turn, LOOKUP, name="NetworkService", task=task)
        assert lookup["response_word"] == 138 and lookup["descriptor"] == wait["descriptor"] == waits[0]["descriptor"]
        arm, block, idle = turn[-3:]
        assert arm["event"] == SUPERVISOR and arm["partition"] == 8 and arm["operation"] == 70 and arm["status"] == 0
        assert block["event"] == "timer blocked into idle" and block["task"] == task
        assert block["handle"] == arm["handle"] == 66 and block["record"] == wait["timer"] == prior["timer"]
        assert block["deadline"] == wait["deadline"] and wait["attempt"] == i + 1
        assert wait["deadline"] - wait["now"] == block["remaining_q32"] == 1 << 29
        assert wait["now"] == prior["now"] + i * (1 << 29)
        assert wait["frame"] == waits[0]["frame"] and wait["frame"][1] == block["resume"]
        assert idle["event"] == "idle clock delivery" and idle["task"] == task and idle["now"] < wait["deadline"]
        if i == len(wakes):
            break
        wake = wakes[i]
        ready = positions[id(wake)]
        assert end < ready < positions[id(waits[i + 1])]
        assert all(wait[key] == wake[key] for key in ("timer", "deadline", "attempt", "frame"))
        assert wake["now"] == wait["deadline"] and wake["counter"] == prior["counter"] + 125000 * (i + 1)
        assert not matching(rows[end:ready], RESUME, task=task)
        start = ready + 1
        frame, = matching(rows[start:positions[id(waits[i + 1])]], RESUME, task=task)
        instruction = rows[positions[id(frame)] + 1]
        assert instruction["event"] == INSTRUCTION and instruction["task"] == task
        assert instruction["r0"] == 0 and instruction["pc"] == frame["entry"] == wait["frame"][1]
        assert instruction["sp"] == wait["frame"][0]
        resumed.append(frame)
    first, second = resumed
    assert first["prefix"] != second["prefix"]
    assert (first["physical"], first["sha256"]) == (second["physical"], second["sha256"])


def check_controls(earlier: list[dict], rows: list[dict]) -> None:
    task = earlier[-1]["task"]
    for event, field, match in (
        ("SAWBASE directory link", "semaphore", {}),
        (LOOKUP, "handle", {"name": "MR81000"}),
        (MAPPING, "pages", {}),
        (MAPPING, "target", {}),
        (LOOKUP, "response_word", {"task": task, "name": "NetworkService"}),
        (PENDING, "timer", {"attempt": 2}),
        (ELAPSED, "counter", {"attempt": 1}),
        (RESUME, "physical", {"task": task}),
    ):
        i = next(i for i, r in enumerate(rows) if r["event"] == event and all(r.get(k) == v for k, v in match.items()))
        altered = rows.copy()
        altered[i] = dict(rows[i], **{field: rows[i][field] + 1})
        try:
            check_retries(earlier, altered)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {event} field {field}")


if __name__ == "__main__":
    previous = load_rows(RETURN)
    expected = load_rows(EXPECTED)
    observed = after_return(Path(sys.argv[1]), previous) if len(sys.argv) == 2 else expected
    check_retries(previous, observed)
    assert observed == expected
    check_controls(previous, observed)
    print("Verified SAWBASE lookup, 4096 mapped pages and two 125 ms HEALTH NetworkService retries.")
