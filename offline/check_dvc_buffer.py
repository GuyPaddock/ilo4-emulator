"""Check the partition 1 engine's shared buffer and subsequent timer handoff."""

import sys

from check_busy_worker import CALL, CLOCK, COPY, POLL, WAIT
from check_engine_service import ENGINE, EXPECTED as PRIOR, LOOKUP, RESUME, SWITCH, TRANSFER
from check_fan_deadline import engine_time
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, single

EXPECTED = PRIOR.with_name("dvc-buffer.ndjson.gz")
FILL = "engine buffer fill"
BOARD = "engine board access"
ARM = "preempted timer arm"
REPLY = "dlbuf transfer"


def buffers(rows: Rows) -> None:
    source = single(load_rows(PRIOR.with_name("health-stack-poll.ndjson.gz")), LOOKUP, name="MRDVCBUF")
    assert (source["handle"], source["response_word"]) == (62, 0)
    board = matching(rows, BOARD)
    assert len(board) == 15 and all(r["task"] == ENGINE for r in board)
    assert [r["offset"] for r in board] == [
        0x480, 0x700, 0x470, 0xC0, 0xC0, 0xC0, 0x418, 0x41C, 0x424, 0x41C, 0x468, 0x88, 0x8C, 0x88, 0x8C]
    assert [r["sample"] for r in board if r["write"]] == [0, 0, 0, 64, 0, 0x27F00000, 1460, 0xFFFFFFFF]
    assert board[8]["width"] == 2 and all(r["sample"] == 0 for r in board if not r["write"])
    link = single(rows, LOOKUP, name="dlbuf")
    assert (link["task"], link["handle"], link["response_word"]) == (ENGINE, 215, 0)
    fills, sends, replies = (matching(rows, event) for event in (FILL, TRANSFER, REPLY))
    assert [(r["offset"], r["stores"], r["reads"]) for r in fills] == [(0, 7, 4), (0, 6, 3), (1460, 3, 3)]
    indices = [i for i, row in enumerate(rows) if row["event"] in (FILL, TRANSFER, REPLY)]
    assert [rows[i]["event"] for i in indices] == [FILL, TRANSFER, REPLY] * 3
    for fill, send, reply in zip(fills, sends, replies, strict=True):
        assert fill["source"] == source["target"] and fill["view"] == 0x27F600C0
        assert (fill["task"], fill["local"], fill["physical"], fill["cleared"]) == (ENGINE, 0x6D000, 0x67FC0000, 1460)
        assert send["endpoint"] == link["target"] == 0x2637DA80 and send["reference"] == link["reference"]
        assert send["sender"] == reply["receiver"] == ENGINE and send["receiver"] == reply["sender"] == 0x23D86000
        assert send["tx"] == reply["rx"] and send["rx"] == reply["tx"] and reply["reply"]
        assert send["length"] == reply["length"] == 2112 and send["stores"] == 528 and send["split"] == [1164, 948]


def check(rows: Rows) -> None:
    prior = load_rows(PRIOR.with_name("engine-grid.ndjson.gz"))
    assert len(rows) == 553 and rows[0]["event"] == RESUME
    assert (rows[0]["task"], rows[0]["entry"]) == (prior[-2]["next_task"], prior[-2]["pc"])
    timer = load_rows(PRIOR.with_name("busy-grid.ndjson.gz"))[-1]
    start = matching(prior, CLOCK)[-1]["now"]
    assert engine_time(rows, timer, start, 1000, buffer=True) == 556378060752
    buffers(rows)
    posted = single(rows, ARM, task=ENGINE, handle=208)
    assert posted["deadline"] == matching(rows, CLOCK)[4]["now"] + posted["duration"] == 558461119889
    assert [r["operation"] for r in matching(rows, SWITCH, task=ENGINE, handle=208)] == [70, 153]
    assert single(rows, WAIT, task=ENGINE, handle=208)["remaining_q32"] == posted["duration"] == 0x7FFFFFFF
    client = 0x25D71000
    assert [(r["sender"], r["length"], r["stores"]) for r in matching(rows, COPY)] == [
        (client, 588, 147), (0x23844000, 12, 3), (client, 16456, 4114), (0x23844000, 1880, 470)]
    assert [r["command"] for r in matching(rows, "secmgr filesystem request")] == [8, 12, 9] * 2
    assert single(rows, WAIT, task=client, handle=97)["remaining_q32"] == 1 << 29
    assert single(rows, LOOKUP, task=0x23609000, name="HEALTH")["response_word"] == 138
    assert rows[-2]["next_task"] == 0x24F5B000 and rows[-1]["task"] == POLL


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(RESUME, "entry"), (CLOCK, "target"), (CLOCK, "counter"), (WAIT, "remaining_q32"),
                (FILL, "source"), (FILL, "stores"), (BOARD, "sample"), (TRANSFER, "stores"),
                (TRANSFER, "endpoint"), (REPLY, "tx"), (ARM, "duration"), (COPY, "length"), (CALL, "budget")]
    verify(EXPECTED, "DVC_BUFFER", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
