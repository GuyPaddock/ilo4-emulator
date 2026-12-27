"""Compare immediate and pending listener calls before USB keyboard queue publication."""

import sys

from check_fan_deadline import pending_wait, remaining
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single
from check_uhci_trace import USB, activation
from check_usb_listener import CLOCK, CONFIG, EXPECTED as PRIOR, LISTENER

EXPECTED = PRIOR.with_name("usb-keyboard.ndjson.gz")
BUFFER = "listener InetServer buffer"
IMMEDIATE = "USB InetServer immediate"
PENDING = "USB InetServer pending"
QUEUED = "iLOEvents client queued into idle"
STORE = "first region store completed"
OFFER = "service queue registration submitted"
REPLY = "service queue registration reply"
SLICE = "USB parent continued slice"


def check(rows: Rows, prior: Rows, arm: dict, later: Rows) -> None:
    assert rows[0]["task"] == prior[-1]["next_task"] == LISTENER
    assert rows[0]["entry"] == prior[-1]["pc"]
    buffer = single(rows, BUFFER, task=LISTENER, local=0x189EF0, length=28, pc=0x200B3018)
    immediate = single(rows, IMMEDIATE, task=LISTENER, handle=308, cursor=0x18A1FC)
    enter = single(rows, "provider callback entry", task=LISTENER, handle=308, operation=60, pc=0x17A3F04)
    leave = single(rows, "provider callback return", task=LISTENER, operation=168,
                   pc=enter["resume"], sp=enter["saved_sp"])
    pending = single(rows, PENDING, task=LISTENER, request=immediate["request"],
                     cursor=0x18A1DC, receiver=0x2637F240)
    assert buffer["request"] != pending["request"]
    clocks = matching(rows, CLOCK)
    assert len(clocks) == 8 and clocks[0]["handle"] == 306 and clocks[0]["task"] == LISTENER
    assert remaining(arm, later + rows) == 90031105
    ordered(rows, buffer, immediate, enter, leave, pending, *clocks)

    child = activation(rows, 317, 0x2348D000, "USB KB EP0", 0x1E8F4, 203)
    a, b = matching(rows, QUEUED, handle=139)
    assert a["endpoint"] == b["endpoint"] == 0x2637D440
    assert (a["task"], b["task"]) == (0x22610000, 0x2260B000)
    assert a["request"] != b["request"]
    first = single(rows, STORE, physical=0x2348C000, pc=0x1782B9C)
    queue = "USB_KB_Mouse_Queue"
    remove = single(rows, "service name removal reply", task=USB, name=queue, response_word=138)
    offer = single(rows, OFFER, task=USB, name=queue, source=337, mutex=338, ready=339)
    reply = single(rows, REPLY, task=USB, name=queue, cursor=offer["descriptor"] + 64, response_word=0)
    ordered(rows, clocks[3], *child, a, clocks[4], b, clocks[6], clocks[7], first, remove, offer, reply)

    directory, opened, read, closed = matching(rows, CONFIG, task=USB)
    assert opened["path"] == directory["path"] + "/usbvms.bin"
    assert [r["command"] for r in (directory, opened, read, closed)] == [18, 8, 12, 9]
    assert read["reply_capacity"] == 72
    result = single(rows, "partition 15 filesystem reply prepared", command=12, first=72, fourth=72)
    slices = matching(rows, SLICE, task=USB)
    assert [(r["index"], r["pause"], r["resume"]) for r in slices] == [
        (5, 0x1AD8200, 0x1780A0C), (6, 0x19A7E50, 0x1780A70)]
    lookup = single(rows, "runtime resource lookup reply", task=USB, name="secmgr_service", response_word=138)
    ordered(rows, reply, directory, opened, read, result, closed, *slices, lookup)
    assert lookup is rows[-1] and rows[-2]["next_task"] == 0x23485000


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prior = load_rows(PRIOR)
    arm, later = pending_wait("usb-listener")
    controls = [(BUFFER, "local"), (IMMEDIATE, "cursor"), (PENDING, "request"), (QUEUED, "endpoint"),
                (STORE, "physical"), (OFFER, "mutex"), (REPLY, "cursor"), (SLICE, "pause"), (CONFIG, "command")]
    verify(EXPECTED, "USB_KEYBOARD", lambda rows: check(rows, prior, arm, later), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
