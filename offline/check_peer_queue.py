"""Follow partition 47's service queue and HEALTH retries in the same cold execution."""

from pathlib import Path
import sys

from check_event_delivery import load_rows
from check_health_network_wait import (
    ELAPSED, EXPECTED as NETWORK, LOOKUP, PENDING, RESUME, RETURN, SUPERVISOR, after_return, matching,
)

EXPECTED = NETWORK.with_name("health-peer-queue.ndjson.gz")
FILL = "NVDIMM private page fill"
RETRY = "HEALTH network retry instruction"


def after_network(path: Path, previous: list[dict]) -> list[dict]:
    rows = after_return(path, load_rows(RETURN))
    assert rows[:len(previous)] == previous
    return rows[len(previous):]


def check_queue(rows: list[dict]) -> None:
    fill, = matching(rows, FILL)
    task = fill["task"]
    position = {id(row): index for index, row in enumerate(rows)}
    frame = matching(rows[:position[id(fill)]], RESUME)[-1]
    assert frame["partition"] == 47 and frame["task"] == task
    startup = rows[position[id(frame)]:position[id(fill)]]
    region, = matching(startup, "private RAM region mapped")
    assert region["page"] == frame["prefix"] + 0x5000
    assert region["source"] != region["destination"] and region["physical"] % 4096 == 0

    def allocated(op):
        row, = matching(startup, SUPERVISOR, partition=47, operation=op)
        assert row["status"] == 0
        return row["r3"]

    source, view = allocated(19), allocated(5)
    bases = matching(startup, SUPERVISOR, operation=7, handle=source)
    assert bases and all(row["status"] == 0 and row["r3"] == region["physical"] for row in bases)
    bind, = matching(startup, SUPERVISOR, operation=21)
    assert bind["status"] == 0 and (bind["r3"], bind["handle"]) == (source, view)
    base, = matching(startup, SUPERVISOR, operation=7, handle=view)
    assert base["r3"] == 0x5000 and base["status"] == 0
    assert fill["local"] == fill["start"] == base["r3"] + 12 + 8 * 4
    assert (fill["pc"], fill["caller"], fill["length"]) == (0x1782B98, 0x1782FFC, 2108)
    assert fill["words"] == [0, 0, 0, 0]
    index = position[id(fill)]
    first, complete, verified, submitted = rows[index + 1:index + 5]
    assert first["event"] == "first region store" and first["address"] == frame["prefix"] + fill["local"]
    assert first["value"] == fill["words"][0] and first["size"] == 4
    assert complete["event"] == "first region store completed" and complete["pc"] == fill["pc"] + 4
    assert complete["physical"] == region["physical"]
    assert verified["event"] == "mapped page verified at next request" and verified["partition"] == 47
    assert submitted["event"] == "service queue registration submitted" and submitted["task"] == task
    assert (submitted["source"], submitted["mutex"], submitted["ready"]) == (source, allocated(93), allocated(85))
    reply, = matching(rows, "service queue registration reply", task=task)
    assert reply["name"] == submitted["name"] == "nvdimm_service_queue"
    assert reply["response_word"] == 0 and reply["cursor"] == submitted["descriptor"] + 64
    request, = matching(rows, "nvdimm_service registration submitted", task=task)
    registered, = matching(rows, "nvdimm_service registration reply", task=task)
    assert registered["name"] == request["name"] == "nvdimm_service"
    assert registered["response_word"] == 0 and registered["transferred"] == 1
    assert registered["cursor"] == request["descriptor"] + 32
    endpoint, = matching(rows, SUPERVISOR, partition=47, operation=58)
    assert endpoint["status"] == 0
    receives = matching(rows[position[id(registered)]:], SUPERVISOR, partition=47, operation=59)
    assert [r["r3"] for r in receives] == [endpoint["r3"], submitted["ready"]]
    assert all(r["status"] == 0 for r in receives)
    blocked = rows[position[id(receives[-1])] + 1]
    assert blocked["event"] == "native task switch" and blocked["task"] == task
    assert (blocked["operation"], blocked["state"]) == (56, 21)
    wake = matching(rows, ELAPSED)[0]
    order = [region, bind, base, fill, submitted, reply, endpoint, request, registered, *receives, blocked, wake]
    indices = [position[id(r)] for r in order]
    assert indices == sorted(set(indices))


def check_retries(previous: list[dict], rows: list[dict]) -> None:
    wait = previous[-1]
    assert wait["event"] == PENDING and wait["attempt"] == 3
    task = wait["task"]
    wakes = matching(rows, ELAPSED, task=task)
    pending = matching(rows, PENDING, task=task)
    assert len(wakes) == len(pending) == 5 and rows[-1] is pending[-1]
    assert len(matching(rows, RETRY)) == 10
    position = {id(row): index for index, row in enumerate(rows)}
    counter = matching(previous, ELAPSED)[-1]["counter"]
    start = 0
    for attempt, (wake, next_wait) in enumerate(zip(wakes, pending, strict=True), 3):
        counter += 125000
        assert wait["attempt"] == wake["attempt"] == attempt and next_wait["attempt"] == attempt + 1
        assert wait["timer"] == wake["timer"] == next_wait["timer"]
        assert wait["frame"] == wake["frame"] == next_wait["frame"]
        assert wait["deadline"] == wake["now"] == wake["deadline"] == next_wait["now"]
        assert wake["counter"] == counter and next_wait["deadline"] - next_wait["now"] == 1 << 29
        end = position[id(next_wait)]
        frame, = matching(rows[start:end], RESUME, task=task)
        retry, result = matching(rows[start:end], RETRY, task=task)
        lookup, = matching(rows[start:end], LOOKUP, task=task, name="NetworkService")
        assert lookup["descriptor"] == wait["descriptor"] == next_wait["descriptor"]
        assert retry["name"] == result["name"] == 0x1C2E8A8
        assert (retry["pc"], retry["count"], retry["result"]) == (0x1881864, attempt - 1, 0)
        assert (result["pc"], result["count"], result["result"]) == (0x18818BC, attempt, 138)
        assert result["result"] == lookup["response_word"]
        assert start <= position[id(wake)] < position[id(frame)] < position[id(retry)]
        assert position[id(retry)] < position[id(lookup)] < position[id(result)] < end
        wait, start = next_wait, end + 1


def check_controls(previous, rows):
    for label, field in ((FILL, "length"), (FILL, "local"), ("private RAM region mapped", "physical"),
                         ("service queue registration submitted", "mutex"),
                         ("nvdimm_service registration reply", "transferred"),
                         (RETRY, "count"), (ELAPSED, "counter"), (PENDING, "timer")):
        index = next(i for i, r in enumerate(rows) if r["event"] == label)
        altered = rows.copy()
        altered[index] = dict(rows[index], **{field: rows[index][field] + 1})
        try:
            check_queue(altered)
            check_retries(previous, altered)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {label} field {field}")


if __name__ == "__main__":
    previous = load_rows(NETWORK)
    expected = load_rows(EXPECTED)
    observed = after_network(Path(sys.argv[1]), previous) if len(sys.argv) == 2 else expected
    check_queue(observed)
    check_retries(previous, observed)
    assert observed == expected
    check_controls(previous, observed)
    print("Verified partition 47 queue ownership and registration, first store and five HEALTH network retries.")
