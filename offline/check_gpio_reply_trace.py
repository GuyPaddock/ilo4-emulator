"""Check GPIO client order and the return to HEALTH across three synthetic byte values."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_gpio_queue_trace import COPY, EXPECTED as QUEUE, RESUME, SWITCH, load_rows, matching, single
from check_health_interface_trace import EXPECTED as INTERFACE

EXPECTED = QUEUE.with_name("gpio-reply.ndjson.gz")
PACKET = "GPIO packet delivered"
BYTE = "modeled GPIO byte read"
REPLY = "HEALTH GPIO reply checked"


def check(traces: list[dict], pair: dict, request: dict) -> None:
    blackbox, = (m["task"] for m in pair["members"] if m["partition"] == 34)
    check_transfers(traces, pair, request, [20, 20, 49, 8, 34, 25, 8], blackbox)


def check_transfers(traces: list[dict], pair: dict, request: dict, clients: list[int], selected: int) -> None:
    """Link GPIO copies to original callers across three synthetic input bytes.

    Args:
        traces: Matched sample runs through the first HEALTH resubmission.
        pair: Outstanding GPIO receive and queued callers.
        request: HEALTH's first command and original buffer locations.
        clients: Expected service order for this schedule.
        selected: Next scheduled task after the final send.
    """
    assert [t["sample"] for t in traces] == [165, 255, 0]
    members = {m["partition"]: m for m in pair["members"]}
    assert members[8]["task"] == request["task"] and members[8]["request"] == request["request"]
    common = None
    for trace in traces:
        sample = trace["sample"]
        rows = deepcopy(trace["events"])
        packets = matching(rows, PACKET)
        assert [r["partition"] for r in packets] == clients
        first, second = packets[3], packets[-1]
        assert first["payload"] == request["payload"] and second["payload"] == "e10301010000000000000000"
        assert [r["direct"] for r in packets] == [False] * (len(clients) - 1) + [True]
        assert len(matching(rows, "brownout request queued")) == 2
        transfers = iter(matching(rows, COPY))
        positions = {id(r): i for i, r in enumerate(rows)}
        for packet in packets:
            member = members[packet["partition"]]
            assert member["request"] == packet["request"] and member["task"] == packet["task"]
            for reply in range(1 if packet["direct"] else 2):
                move = next(transfers, None)
                assert move is not None and move["reply"] == reply
                assert move["length"] == move["declared"] == (515 if reply else 12)
                assert move["advance"] == (16 if reply else 32)
                endpoints = (member["task"], pair["worker"])
                records = (member["request"], pair["rx"])
                assert (move["task"], move["worker"]) == (endpoints[::-1] if reply else endpoints)
                assert (move["tx"], move["rx"]) == (records[::-1] if reply else records)
                if reply:
                    assert positions[id(packet)] < positions[id(move)]
                else:
                    assert positions[id(move)] + 1 == positions[id(packet)]
        assert next(transfers, None) is None
        read, checked = single(rows, BYTE), single(rows, REPLY)
        assert read["task"] == pair["worker"] and (read["pc"], read["physical"], read["width"]) == (0x100F4, 0x80000040, 1)
        assert read["value"] == checked["sample"] == sample
        assert checked["length"] == request["capacity"] and len(checked["pages"]) == 1
        assert all(checked[key] == request[key] for key in ("task", "descriptor", "output"))
        resume = single(rows, RESUME, task=first["task"])
        instruction = single(rows, "HEALTH event client instruction", task=first["task"])
        assert resume["entry"] == instruction["pc"] == 0x1780A28 and instruction["r0"] == 0
        path = (first, read, checked, *packets[4:-1], resume, instruction, second)
        indexes = [positions[id(r)] for r in path]
        assert indexes == sorted(set(indexes))
        assert rows[-2] is second
        last = rows[-1]
        assert last["event"] == SWITCH and last["task"] == request["task"]
        assert (last["handle"], last["operation"], last["state"]) == (request["handle"], 152, 21)
        assert last["next_task"] == selected
        read["value"] = checked["sample"] = 0
        if common is None:
            common = rows
        assert rows == common


def controls(traces: list[dict], pair: dict, request: dict) -> int:
    mutations = [
        (PACKET, "direct", False), (PACKET, "payload", request["payload"]), (PACKET, "request", 0),
        (BYTE, "value", 0), (BYTE, "physical", 0), (BYTE, "width", 2), (REPLY, "sample", 0),
        (REPLY, "output", 0), (REPLY, "length", 512), (COPY, "tx", 0), (COPY, "reply", 1),
        (SWITCH, "state", 0), (SWITCH, "next_task", pair["worker"]),
    ]
    for label, key, value in mutations:
        changed = deepcopy(traces)
        row = matching(changed[0]["events"], label)[-1]
        assert row[key] != value
        row[key] = value
        try:
            check(changed, pair, request)
        except AssertionError:
            continue
        raise AssertionError((label, key))
    return len(mutations)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    pair = load_rows(QUEUE)[-1]
    request = load_rows(INTERFACE)[-1]
    actual = archive = load_rows(EXPECTED)
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as stream:
            actual = [json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("GPIO_REPLY ")]
    check(actual, pair, request)
    count = controls(actual, pair, request)
    assert actual == archive
    print(f"Matched three {len(actual[0]['events'])}-event GPIO replies through HEALTH's next request and {count} negative controls.")
