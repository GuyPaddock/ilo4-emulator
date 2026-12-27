"""Join the synchronization child to the original messaging task's service call."""

import sys

from check_eeprom_sync import ACTIVATE, EXPECTED as PREVIOUS, LOOKUP
from check_peci_clients_trace import verify
from check_thermal_workers_trace import RESUME, SUPERVISOR, SWITCH, Rows, load_rows, matching, ordered, single

EXPECTED = PREVIOUS.with_name("ilo-call.ndjson.gz")
TRANSFER = "SNMP transfer"
REFERENCE = "client shares provider reference"
SEND = "provider client send"
CALL = "provider reached service call"


def check(rows: Rows, previous: Rows) -> None:
    launch = single(previous, ACTIVATE, name="eeprom SN sync")
    child, parent = launch["child"], launch["task"]
    lookup = single(previous, LOOKUP, name="SNMPService", response_word=0)
    peer = lookup["task"]
    assert previous[-3]["next_task"] == peer
    first, second, third = matching(rows, RESUME, partition=25)
    assert [r["task"] for r in (first, second, third)] == [peer, child, parent]
    assert first["entry"] == previous[-3]["pc"]
    transfer = single(rows, TRANSFER, sender=peer, receiver=0x24639000, tx=0x240B9240, rx=0x24641A00,
                      length=1284, first=660, pages=4, reply=False)
    scheduled = single(rows, SWITCH, task=peer, handle=lookup["handle"], next_task=child, operation=152, state=21)
    assert scheduled["pc"] == second["entry"] == launch["entry"] and scheduled["sp"] == launch["sp"]
    started = single(rows, SUPERVISOR, partition=25, handle=launch["handle"], operation=91, status=0)
    share = single(rows, REFERENCE, name="iLOEvents", task=child, handle=113)
    assert share["original_task"] != child
    switch = single(rows, SWITCH, task=child, handle=share["handle"], operation=152, state=21, next_task=parent)
    send = single(rows, SEND, task=child, handle=share["handle"], name=share["name"], worker=share["worker"],
                  server=share["server"], peer=share["receive"], depth=0)
    assert third["entry"] == switch["pc"] == 0x1780A28
    call = single(rows, CALL, task=parent, pc=0x1880BE4, lr=0x13744, name="iLOService",
                  handler=0x13178, priority=127, stack=16384)
    assert rows[-2] is call and rows[-1] == previous[-1]
    ordered(rows, first, transfer, scheduled, second, started, share, switch, send, third, call)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(PREVIOUS)
    controls = [(TRANSFER, key) for key in ("tx", "rx", "length", "first", "pages")]
    controls += [(SWITCH, "sp"), (SUPERVISOR, "handle"), (REFERENCE, "handle"), (SEND, "peer"),
                 (CALL, "task"), (CALL, "handler"), (CALL, "lr"), (CALL, "stack")]
    verify(EXPECTED, "ILO_CALL", lambda rows: check(rows, previous), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
