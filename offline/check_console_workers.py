"""Check the console workers through the next eleven idle clock deliveries."""

import sys

from check_console_start import EXPECTED as PRIOR, STOP, TEXT
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PRIOR.with_name("console-workers.ndjson.gz")
COMPARE = "console shared comparison"
SELECTOR = "console selector read"
MAP = "log queue client mapping"
STORE = "console log queue store"
WAIT = "console log queue wait"
REGISTER = "service queue registration submitted"
SEND = "console BLACKBOX delivery"
COPY = "BLACKBOX reply progress"
REPLY = "resumed client BLACKBOX reply"
SUSPEND = "console parent suspended"
CLOCK = "idle clock delivery"
PARENT = 0x2426A000
LOGGER = 0x2424B000
RTC = (0x2264B000, 55)


def check(rows: Rows) -> None:
    pending = load_rows(PRIOR)[-1]
    assert pending["event"] == STOP and pending["task"] == TEXT
    assert not any({"path", "digest", "sha256"} & row.keys() for row in rows)
    compare = single(rows, COMPARE, task=TEXT, pc=0x44E8C, reads=1, source=0x221BD5C0,
                     view=0x242667C0, alias=pending["physical"] - 0x40000000)
    selector = single(rows, SELECTOR, task=TEXT, pc=0x65BC0, physical=0x80200070, value=0)
    timer = single(rows, "native peer timer wait", task=TEXT, handle=219, remaining_q32=1 << 32)
    mapping = single(rows, MAP, name="lcq_live_logs", task=LOGGER, first_handle=215,
                     local=0xF000, physical=0x24097000, view=0x24102E80, ready=217)
    stores = matching(rows, STORE, task=LOGGER)
    assert [(r["offset"], r["value"]) for r in stores] == [(32, 2), (4, 1), (56, 0), (4, 2), (60, 0)]
    wait = single(rows, WAIT, task=LOGGER, target=mapping["targets"][2], node=0x24266380, selected=0x22D3F000)
    assert [r["address"] for r in matching(rows, "first region store")] == [0x1A11604C, 0x1A11708C]
    channels = matching(rows, REGISTER)
    assert [(r["task"], r["source"], r["name"]) for r in channels] == [
        (0x24249000, 271, "VSPCHANNEL_queue"), (0x24247000, 279, "CFGCHANNEL_queue")]
    for row in channels:
        single(rows, "service queue registration reply", task=row["task"], name=row["name"], response_word=0)
    exchanges = [r for r in rows if r["event"] in (SEND, COPY, REPLY)]
    assert len(exchanges) == 131 * 3
    for i in range(0, len(exchanges), 3):
        send, copy, reply = exchanges[i:i+3]
        assert (send["event"], copy["event"], reply["event"]) == (SEND, COPY, REPLY)
        assert send["handle"] == 276 and send["length"] == 4164
        assert send["task"] == reply["task"] == PARENT
        assert send["worker"] == copy["task"] == reply["worker"] == 0x24C05000
        assert send["receive"] == copy["tx"] == reply["receive"]
        assert send["request"] == copy["rx"] == reply["request"]
        assert copy["count"] == reply["count"] in (4, 8)
    suspend = single(rows, SUSPEND, task=PARENT, handle=4, state=5)
    clocks = matching(rows, CLOCK)
    assert [(r["task"], r["handle"]) for r in clocks] == [
        (PARENT, 4), RTC, (0x240B1000, 1), *[RTC]*4, (0x249F6000, 47), *[RTC]*3]
    now = 555871310446
    for row in clocks:
        assert now < row["now"] and row["deadline"] <= row["now"]
        now = row["now"]
    assert rows[-1] is clocks[-1] and now == 555905683069
    ordered(rows, compare, selector, timer, mapping, *stores, wait, channels[0], channels[1],
            exchanges[-1], suspend, clocks[0])


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(COMPARE, "alias"), (SELECTOR, "value"), (MAP, "view"), (STORE, "offset"),
                (WAIT, "target"), (REGISTER, "source"), (SEND, "length"), (COPY, "rx"),
                (REPLY, "count"), (SUSPEND, "state"), (CLOCK, "handle")]
    verify(EXPECTED, "CONSOLE_WORKERS", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
