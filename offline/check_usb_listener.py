"""Follow reporter suspension, native USB waits and the listener's two IPC exchanges."""

import sys

from check_fan_deadline import pending_wait, remaining
from check_peci_clients_trace import verify
from check_power_delay import EXPECTED as PRIOR
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single
from check_uhci_trace import SWITCH, USB, activation

EXPECTED = PRIOR.with_name("usb-listener.ndjson.gz")
REPORTER = 0x22D3D000
LISTENER = 0x23490000
SERVICE = 0x2250F000
SUSPEND = "PJFS reporter suspended"
CLOCK = "idle clock delivery"
ACCESS = "USB modeled CDROM halfword"
WAIT = "USB semaphore reference wait"
CONFIG = "partition 15 filesystem request"
PAGE = "USB network lookup reply page"
SOURCE = "network client source mapped"
REQUEST = "NetworkService request delivered"
REPLY = "NetworkService reply delivered"


def check(rows: Rows, prior: Rows, arm: dict, later: Rows) -> None:
    assert (rows[0]["task"], rows[0]["entry"]) == (prior[-2]["next_task"], prior[-2]["pc"])
    lookup = "runtime resource lookup reply"
    service = single(rows, lookup, task=REPORTER, name="iLOService", handle=96, response_word=0)
    queue = single(rows, lookup, task=REPORTER, name="BB_VCOM_MSG_Q", response_word=138)
    copy = "native single-page service copy"
    send = single(rows, copy, task=REPORTER, length=268, reply=0)
    reply = single(rows, copy, worker=REPORTER, task=send["worker"], length=268,
                   rx=send["tx"], tx=send["rx"], reply=1)
    suspend = single(rows, SUSPEND, task=REPORTER, handle=87, state=5)
    first, second = matching(rows, CLOCK)
    assert (first["task"], first["handle"], first["operation"]) == (REPORTER, 87, 98)
    assert first["now"] == first["deadline"] + 1
    assert second["counter"] - first["counter"] == 1000
    assert second["now"] - first["now"] == 4294968
    assert remaining(arm, later + rows) == 107228154
    ordered(rows, service, queue, send, reply, suspend, first, second)

    accesses = matching(rows, ACCESS)
    assert [(r["pc"], r["offset"], r["action"]) for r in accesses] == [
        (0x1C044, 0x332, "read zero"), (0x1C088, 0x92, "read zero"), (0x1C098, 0x92, "discard zero")]
    waits = []
    for task, handle in ((0x23499000, 277), (0x23493000, 302)):
        blocked = single(rows, SWITCH, task=task, handle=handle, operation=153, state=21, next_task=USB)
        reference = single(rows, WAIT, task=task, handle=handle, selected=USB)
        waits.append((blocked, reference))
    assert waits[0][1]["target"] != waits[1][1]["target"]
    child = activation(rows, 243, 0x23497000, "USB FLOPPY EP0", 0x1E8F4, 135)
    files = matching(rows, CONFIG, task=LISTENER)
    assert [r["command"] for r in files] == [18, 8, 8, 13, 4, 9]
    assert files[1]["path"] == files[2]["path"] == files[0]["path"] + "/usbvms.bin"
    page = single(rows, PAGE, task=LISTENER, local=0x21800C, physical=LISTENER + 4096)
    ordered(rows, second, *accesses, *waits[0], *child, *waits[1], *files, page)

    exchanges = []
    for offset in (0x2180F0, 0x2180F8):
        source = single(rows, SOURCE, task=LISTENER, handle=307, physical=page["physical"],
                        address=0x12000000 + offset, endpoint=0x2637E3C0)
        request = single(rows, REQUEST, sender=LISTENER, receiver=SERVICE, source=offset,
                         length=860, first=316, pages=3)
        response = single(rows, REPLY, sender=SERVICE, receiver=LISTENER, destination=offset + 32,
                          length=860, first=860, pages=3, tx=request["rx"], rx=request["tx"])
        exchanges.extend((source, request, response))
    assert rows[-1]["task"] == SERVICE and rows[-1]["next_task"] == LISTENER
    ordered(rows, page, *exchanges, rows[-1])


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prior = load_rows(PRIOR)
    arm, later = pending_wait("power-delay")
    controls = [(SUSPEND, "handle"), (CLOCK, "now"), (ACCESS, "offset"), (WAIT, "handle"),
                (CONFIG, "command"), (PAGE, "local"), (SOURCE, "endpoint"), (REQUEST, "first"), (REPLY, "rx")]
    verify(EXPECTED, "USB_LISTENER", lambda rows: check(rows, prior, arm, later), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
