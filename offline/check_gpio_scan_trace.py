"""Validate GPIO service order, HEALTH byte loads and the PECI task handoff."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_gpio_second_trace import EXPECTED as SECOND, PEER, Rows, SUPERVISOR
from check_gpio_reply_trace import BYTE, COPY, PACKET, REPLY, RESUME, SWITCH, load_rows, matching, single

EXPECTED = SECOND.with_name("gpio-scan.ndjson.gz")
READ = "HEALTH GPIO byte consumed"
POLL = "modeled GPIO indexed read"
PREPARED = "HEALTH next child prepared"
DELIVERY = "HEALTH handler delivery"
ACTIVATED = "HEALTH child activated"
READY = "PECI monitor ready"


def check_reads(rows: Rows, prior: Rows, backlog: dict | None = None) -> None:
    """Connect each caller read to its request, register and paired copy.

    Args:
        rows: GPIO dispatches through monitor creation.
        prior: Completed second reply before HEALTH consumes the byte.
        backlog: Earlier BLACKBOX request on the empty-table schedule only.
    """
    previous = single(prior, REPLY)
    health = previous["task"]
    gpio = prior[-1]["running"]
    receive = single(prior, COPY)["tx"]
    if backlog is None:
        assert not matching(rows, POLL)
    else:
        poll = single(rows, POLL, task=gpio, physical=0x800000B8, pc=0x10A68)
        assert poll["tags"] and poll["requested"] == poll["reads"] == 2 and poll["writes"] == 1
    packets, moves = matching(rows, PACKET), matching(rows, COPY)
    loaded = matching(rows, READ)
    first = 1 if backlog is None else 0
    assert len(loaded) == 7 and len(packets) == 7 - first and len(moves) == 2 * len(packets)
    assert [r["index"] for r in loaded] == list(range(1, 8))
    assert [r["sample"] for r in loaded] == [previous["sample"]] + [0] * 6
    samples = matching(rows, BYTE)
    assert [r["index"] for r in samples] == list(range(2, 8))
    assert [r["physical"] for r in samples] == [0x80000042, 0x80000043, *range(0x80000060, 0x80000064)]
    positions = {id(row): i for i, row in enumerate(rows)}
    for index, packet in enumerate(packets, start=first):
        client = backlog if not index else prior[-1]
        assert packet["task"] == client["task"] and packet["request"] == client["request"]
        assert packet["direct"] == bool(index)
        request = bytes.fromhex("e10a00000000000002000000") if not index else bytes((225, 3, 1, index + 1)) + bytes(8)
        assert packet["payload"] == request.hex()
        offset = 2 * (index - first)
        send, reply = moves[offset:offset + 2]
        for move, returning in ((send, False), (reply, True)):
            pair = packet["request"], receive
            tasks = packet["task"], gpio
            assert move["reply"] == returning and move["advance"] == (16 if returning else 32)
            assert move["length"] == move["declared"] == (515 if returning else 12)
            assert (move["tx"], move["rx"]) == (pair[::-1] if returning else pair)
            assert (move["task"], move["worker"]) == (tasks[::-1] if returning else tasks)
        observation = poll if not index else samples[index - 1]
        if index:
            assert (observation["task"], observation["pc"], observation["width"], observation["value"]) == (gpio, 0x100F4, 1, 0)
            assert positions[id(loaded[index - 1])] < positions[id(send)]
        load = loaded[index]
        assert positions[id(send)] < positions[id(packet)] < positions[id(observation)] < positions[id(reply)] < positions[id(load)]
        frame = matching(rows[:positions[id(load)]], RESUME)[-1]
        assert frame["task"] == load["task"] == health and frame["prefix"] == load["prefix"]
        assert load["pc"] == 0x84800 and load["local"] == previous["output"] + 1


def check_scan(rows: Rows, prior: Rows, peer: Rows) -> None:
    """Require the extra queued BLACKBOX read and service binding on this path."""
    check_reads(rows, prior, single(peer, "BLACKBOX GPIO request queued"))
    positions = {id(row): i for i, row in enumerate(rows)}
    loaded = matching(rows, READ)
    health = single(prior, REPLY)["task"]
    route = single(rows, "runtime resource lookup reply", name="BLACKBOX")
    pending = single(rows, "pending peer send", task=route["task"])
    assert (pending["handle"], pending["slot"], pending["endpoint"]) == (route["handle"], route["reference"], route["target"])
    assert pending["selected"] == health and positions[id(route)] < positions[id(pending)] < positions[id(loaded[2])]


def check_child(rows: Rows, parent: int) -> None:
    """Require native registration, reference transfer, reply and activation in order."""
    prepared, delivery, reply, active, ready = (single(rows, label) for label in (
        PREPARED, DELIVERY, "HEALTH handler reply", ACTIVATED, READY))
    assert prepared["name"] == "PECI SMBIOS update monitor" and prepared["entry"] == 0x2E4DC
    assert prepared["parent"] == delivery["parent"] == ready["parent"] == parent
    assert prepared["handler"] == delivery["handler"] and prepared["state"] == 4
    assert active["state"] == 0 and active["priority"] == 127
    assert len(set(active["frames"])) == 2 and reply["child"] == active["child"]
    for key in ("child", "handle", "entry", "stack", "frames", "name"):
        assert prepared[key] == delivery[key] == active[key] == ready[key]
    refs = delivery["transfers"]
    assert [r["kind"] for r in refs] == [6, 1, 2, 2] and refs[0]["source"] == active["handle"]
    assert len({r["owner"] for r in refs}) == 1 and len({r["reference"] for r in refs}) == 4
    assert (delivery["tx"], delivery["rx"]) == (reply["tx"], reply["rx"])
    assert reply["fields"] == [128, 0, int.from_bytes(b"FREE", "little"), 0]
    assert rows[-1] is ready and not matching(rows, RESUME, task=active["child"])
    call = single(rows, SUPERVISOR, partition=8, operation=54, handle=active["handle"], status=0)
    order = [matching(rows, READ)[-1], prepared, delivery, reply, active, call, ready]
    assert [rows.index(r) for r in order] == sorted(rows.index(r) for r in order)


def check(rows: Rows, prior: Rows, peer: Rows) -> None:
    frames = matching(rows, RESUME)
    positions = {id(row): index for index, row in enumerate(rows)}
    switches = matching(rows, SWITCH)
    assert len(switches) == 28 and frames[0]["task"] == prior[-1]["running"]
    for frame, switch, following in zip(frames[:-1], switches, frames[1:], strict=True):
        assert positions[id(frame)] < positions[id(switch)] < positions[id(following)]
        assert frame["task"] == switch["task"]
        assert (switch["next_task"], switch["pc"]) == (following["task"], following["entry"])
    check_scan(rows, prior, peer)
    check_child(rows, prior[-1]["task"])


def controls(rows: Rows, prior: Rows, peer: Rows) -> int:
    """Reject altered observations independently of the complete archive comparison."""
    changes = [(SWITCH, "next_task"), (SWITCH, "pc"), (POLL, "reads"), (POLL, "requested"), (PACKET, "request"), (BYTE, "physical"),
               (BYTE, "index"), (COPY, "tx"), (COPY, "length"), (READ, "pc"), (READ, "sample"),
               (READ, "local"), ("pending peer send", "slot"), (PREPARED, "state"), (DELIVERY, "tx"),
               (ACTIVATED, "priority"), (READY, "child"), (READY, "entry")]
    for event, key in changes:
        altered = deepcopy(rows)
        matching(altered, event)[0][key] ^= 1
        try:
            check(altered, prior, peer)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    return len(changes)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prior, peer = load_rows(SECOND), load_rows(PEER)
    actual = expected = load_rows(EXPECTED)
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as stream:
            actual, = [json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("GPIO_SCAN ")]
    check(actual, prior, peer)
    count = controls(actual, prior, peer)
    assert actual == expected
    print(f"Matched {len(actual)} events through PECI monitor activation and {count} negative controls.")
