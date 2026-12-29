"""Check the engine, CHIF and HEALTH continuation during timer 407."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_dvc_buffer import ARM, ENGINE, EXPECTED as BUFFER, FILL, REPLY, TRANSFER
from check_iml_trial import FAN, PREFIX, RESUME, SWITCH, WAIT, load_rows, matching, ordered, single

EXPECTED = PREFIX.with_name("engine-resume-trial.ndjson.gz")
IML = PREFIX.with_name("iml-trial.ndjson.gz")
SNAPSHOT = "fan platform snapshot"
AMS = "AMS listener transfer"
HOST = "hostService payload copied"
VIEW = "CHIF platform definition view"
BOARD = "modeled engine board word"


def check_pair(request: dict, reply: dict) -> None:
    assert (request["tx"], request["rx"]) == (reply["rx"], reply["tx"])
    assert (request["sender"], request["receiver"]) == (reply["receiver"], reply["sender"])


def check_engine(rows: list[dict]) -> None:
    previous = load_rows(BUFFER)
    last = matching(previous, FILL)[-1]
    old_send = matching(previous, TRANSFER)[-1]
    board = matching(rows, BOARD)
    assert [r["physical"] - 0xC0000000 for r in board] == [0x408, 0x40C, 0x88, 0x8C, 0x88, 0x8C]
    assert all(r["width"] == 4 and r["sample"] == 0 and r["task"] == ENGINE for r in board)
    fill = single(rows, FILL, task=ENGINE, prefix=0x1E000000, slot=2, stores=3, reads=3,
                  length_pc=0x1782B4C, offset=2920, cleared=1460, second_bytes=284)
    assert all(fill[k] == last[k] for k in ("source", "view", "local", "physical"))
    assert fill["second_page"] == last["physical"] + 4096
    request = single(rows, TRANSFER, sender=ENGINE, stores=528, split=[1164, 948], length=2112)
    assert all(request[k] == old_send[k] for k in ("reference", "endpoint", "peer"))
    reply = single(rows, REPLY, receiver=ENGINE, length=2112, reply=True)
    check_pair(request, reply)
    arm = single(rows, ARM, task=ENGINE, handle=208, duration=2147483647)
    resume = single(rows, "resumed timer operation", task=ENGINE, handle=208)
    wait = single(rows, WAIT, task=ENGINE, handle=208, remaining_q32=arm["duration"])
    ordered(rows, *board, fill, request, reply, arm, resume, wait)


def check_clients(rows: list[dict]) -> None:
    acquired = single(rows, "provider client reference", task=0x22CB8000, previous_total=429, new_total=430)
    listener = single(rows, "cold startup peer scheduled", task=0x22CA4000, name="AMS Listener")
    transferred = single(rows, "provider event with endpoint transferred", task=listener["task"],
                         previous_total=430, new_total=431, acquired=431, leaf=acquired["leaf"])
    request, reply = matching(rows, AMS)
    check_pair(request, reply)
    assert request["tx"] == transferred["tx"] and request["sender"] == listener["task"]
    assert [(r["reply"], r["length"], r["pages"], r["destination_split"]) for r in (request, reply)] == [
        (False, 4112, 5, 660), (True, 2652, 6, 1224)]
    view = single(rows, VIEW, matching=3, length=196608)
    assert len(view["descriptors"]) == 48 and view["descriptors"][1] == 0x2295CFF2
    cpu = single(rows, "HEALTH worker sleep", name="cpu", delay_us=1000000)
    calls = matching(rows, HOST)
    assert len(calls) == 6
    host_reference = acquired["leaf"] + ((432 - 1 - 53) % 64) * 64
    for command, send, response in zip((9, 10, 11), calls[::2], calls[1::2], strict=True):
        check_pair(send, response)
        assert send["command"] == command and (send["length"], response["length"]) == (4360, 4364)
        assert all(r["stores"] * 4 == r["length"] and r["reference"] == host_reference
                   for r in (send, response))
    selected = single(rows, "cold startup peer scheduled", name="SNMP_CLIENT_THRD", task=0x22CA1000)
    ordered(rows, acquired, listener, transferred, request, reply, view, cpu, *calls, selected, rows[-1])
    assert rows[-1]["event"] == SWITCH and rows[-1]["next_task"] == selected["task"]


def check(rows: list[dict]) -> None:
    assert len(rows) == 1923 and len(matching(rows, RESUME)) == 272
    prior = load_rows(IML)
    assert prior[-2]["next_task"] == rows[0]["task"] == ENGINE
    check_engine(rows)
    check_clients(rows)
    wait = prior[-3]
    now = wait["now"]
    samples = 0
    for i, row in enumerate(rows):
        if row["event"] in ("idle clock delivery", "modeled runnable clock sample"):
            assert now <= row["now"] < wait["deadline"]
            now = row["now"]
        if row["event"] == VIEW:
            assert rows[i+1]["event"] == SNAPSHOT
        if row["event"] == SNAPSHOT:
            assert row["now"] == now and row["task"] == FAN
            assert row["timer"] == wait["timer"] and row["deadline"] == wait["deadline"]
            assert row["physical"] == 0x2295C000 and row["nonzero"] == 1
            assert all(row[k] == 0 for k in ("range_a", "range_b", "output_start", "output_count"))
            samples += 1
    assert samples == 12 and now == matching(rows, SNAPSHOT)[-1]["now"] == 559024022599
    assert len(matching(rows, "idle clock delivery")) == 140 and not matching(rows, RESUME, task=FAN)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    rows = load_rows(EXPECTED)
    check(rows)
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as log:
            turns = [json.loads(line.split(" ", 1)[1]) for line in log if line.startswith("AFTER_SLEEP ")]
        assert len(turns) == 607 and all(turn[0]["event"] == RESUME for turn in turns)
        for segment, expected in ((turns[:21], load_rows(PREFIX)), (turns[21:335], load_rows(IML)), (turns[335:], rows)):
            assert [r for turn in segment for r in turn] == expected
    for name, key in ((FILL, "second_bytes"), (AMS, "rx"), (HOST, "stores"), (SNAPSHOT, "output_count"),
                      (SNAPSHOT, "timer"), (SNAPSHOT, "now")):
        altered = deepcopy(rows)
        matching(altered, name)[0][key] ^= 1
        try:
            check(altered)
        except AssertionError:
            continue
        raise AssertionError((name, key))
    print("Checked 272 turns, two-page engine fill, AMS, hostService, 12 fan samples and six negative controls.")
