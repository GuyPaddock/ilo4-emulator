"""Check the control and tagged GPIO dispatch against the last queued callers."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_gpio_queue_trace import COPY, EXPECTED as QUEUE, RESUME, SWITCH, load_rows
from check_health_interface_trace import SUPERVISOR

EXPECTED = QUEUE.with_name("gpio-index.ndjson")
POLL = "modeled GPIO indexed read"
WAIT = "native peer timer wait"
STORE = "discarded GPIO board store"


def check(branches: list[dict], pair: dict) -> None:
    control, tagged = branches
    assert control["tags"] is False and tagged["tags"] is True
    assert control["wake"] == tagged["wake"] and control["wake"]["counter"] == 43106550
    zero = control["turn"]
    assert [r["event"] for r in zero] == [RESUME, POLL, SUPERVISOR, SWITCH, WAIT]
    assert (zero[3]["handle"], zero[3]["operation"], zero[3]["state"]) == (47, 153, 21)
    assert zero[4]["handle"] == 47 and zero[4]["remaining_q32"] == 214748364
    check_turns(branches, pair)


def check_turns(branches: list[dict], pair: dict) -> None:
    """Compare the two indexed-read outcomes after a schedule-specific wake.

    Args:
        branches: Zero and tagged executions sharing the same waiting clients.
        pair: GPIO worker, paired VRD request and pending tree before dispatch.
    """
    control, tagged = branches
    assert control["tags"] is False and tagged["tags"] is True
    zero, indexed = control["turn"], tagged["turn"]
    assert zero[0] == indexed[0] and zero[0]["task"] == pair["worker"]
    assert [r["event"] for r in indexed] == [
        RESUME, POLL, SUPERVISOR, COPY, SUPERVISOR, COPY, SUPERVISOR, SUPERVISOR, STORE, SUPERVISOR, COPY, SWITCH,
    ]
    for branch, reads in ((control, 2), (tagged, 128)):
        poll = branch["turn"][1]
        assert poll["tags"] is branch["tags"] and poll["task"] == pair["worker"]
        assert (poll["requested"], poll["writes"], poll["reads"], poll["value"]) == (128, 1, reads, 0)
        assert (poll["pc"], poll["physical"]) == (0x10A9C, 0x800000B8)
    assert (zero[2]["handle"], zero[2]["operation"], zero[2]["status"]) == (47, 70, 0)
    members = {r["request"]: r for r in pair["members"]}
    assert sorted(members) == control["pending"]
    first = members.pop(pair["head"])
    assert (first["partition"], first["priority"]) == (20, 190)
    assert sorted(members) == tagged["pending"]
    assert any(r["partition"] == 8 for r in members.values())

    def transfer(row: dict, source: int, target: int, tx: int, rx: int, reply: bool) -> None:
        assert (row["task"], row["worker"], row["tx"], row["rx"]) == (source, target, tx, rx)
        assert row["length"] == row["declared"] == (515 if reply else 12)
        assert row["advance"] == (16 if reply else 32) and row["reply"] == int(reply)

    worker, receive = pair["worker"], pair["rx"]
    transfer(indexed[3], worker, pair["client"], receive, pair["tx"], True)
    transfer(indexed[5], first["task"], worker, first["request"], receive, False)
    transfer(indexed[10], worker, first["task"], receive, first["request"], True)
    calls = [(r["handle"], r["operation"], r["status"]) for r in indexed if r["event"] == SUPERVISOR]
    assert calls == [(53, 106, 0), (53, 66, 0), (53, 59, 0), (1, 56, 0), (53, 106, 0)]
    store = indexed[8]
    assert (store["physical"], store["pc"], store["width"], store["value"]) == (0xD1000037, 0x10B1C, 1, 1)
    switch = indexed[-1]
    assert (switch["handle"], switch["operation"], switch["state"]) == (53, 66, 0)
    assert switch["task"] == worker and switch["next_task"] == first["task"]


def controls(branches: list[dict], pair: dict) -> int:
    mutations = [
        (0, 1, "reads", 128), (0, 3, "state", 0), (0, 4, "remaining_q32", 0),
        (1, 1, "tags", False), (1, 1, "physical", 0), (1, 1, "reads", 127),
        (1, 3, "rx", pair["head"]), (1, 3, "length", 512), (1, 5, "tx", pair["tx"]),
        (1, 6, "operation", 66), (1, 8, "width", 4), (1, 8, "value", 0),
        (1, 10, "worker", pair["client"]), (1, 11, "next_task", pair["client"]),
        (1, None, "pending", branches[0]["pending"]),
    ]
    for branch, index, field, replacement in mutations:
        changed = deepcopy(branches)
        row = changed[branch] if index is None else changed[branch]["turn"][index]
        assert row[field] != replacement
        row[field] = replacement
        try:
            check(changed, pair)
        except AssertionError:
            continue
        raise AssertionError((branch, index, field))
    return len(mutations)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(QUEUE)[-1]
    archive = [json.loads(line) for line in EXPECTED.read_text().splitlines()]
    actual = archive
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as stream:
            actual = [json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("GPIO_INDEX ")]
    check(actual, previous)
    count = controls(actual, previous)
    assert actual == archive
    print(f"Matched both GPIO retry inputs, VRD and brownout deliveries and {count} negative controls.")
