"""Check the native sync child and client semaphore after scheduled poll exhaustion."""

from dataclasses import dataclass
import sys

from check_eeprom_queue_trace import BOUNDARY, LOOKUP
from check_eeprom_return import EXPECTED as PREVIOUS, RETURN
from check_peci_clients_trace import verify
from check_thermal_workers_trace import RESUME, SUPERVISOR, SWITCH, Rows, load_rows, matching, ordered, single

EXPECTED = PREVIOUS.with_name("eeprom-sync.ndjson.gz")
CONSTRUCTOR = "scheduled EEPROM sync constructor"
OBJECT = "provider task operation completed"
ACTIVATE = "provider activation request"
OFFER = "manager received sender payload"
REGISTER = "svcsILO client semaphore registered"


@dataclass(frozen=True)
class SyncObjects:
    """Partition-local allocations for one observed schedule."""

    snmp_handle: int
    snmp_reference: int
    child_handle: int
    offer: int
    record: int


EMPTY = SyncObjects(211, 604735296, 223, 226, 604736256)
POPULATED = SyncObjects(238, 0x240B8E00, 250, 252, 0x240B7180)


def check(rows: Rows, start: dict, objects: SyncObjects = EMPTY) -> None:
    """Link the poll caller to its child, the native allocation and the registration."""
    parent = start["task"]
    peer = 0x240A9000
    call = single(rows, CONSTRUCTOR, task=parent, pc=0x17A5C90, lr=0x181A0, entry=0x185A0,
                  priority=127, argument=0, stack_bytes=5888)
    assert call["output"] == call["sp"] + 20 and call["flags"] == 0xAD
    assert call["second_word"] == 1 and call["errors"] == [0x8000, 0x8000]
    cache = call["cache"]
    assert cache == 171
    assert [(r["handle"], r["operation"], r["status"]) for r in rows[:6] if r["event"] == SUPERVISOR] == [
        (cache, 88, 0), (119, 88, 0), (cache, 153, 0), (cache, 88, 0), (119, 88, 0)]
    lookup = single(rows, LOOKUP, task=peer, name="SNMPService", handle=objects.snmp_handle, response_word=0)
    assert lookup["target"] == 641191488 and lookup["reference"] == objects.snmp_reference
    assert [(r["task"], r["next_task"]) for r in matching(rows, SWITCH)] == [(parent, peer), (peer, parent)] * 2 + [(parent, peer)]
    assert [r["task"] for r in matching(rows, RESUME)] == [peer, parent] * 2

    launch = single(rows, ACTIVATE, task=parent, name="eeprom SN sync", state=4,
                    entry=call["entry"], priority=call["priority"])
    child, handle = launch["child"], launch["handle"]
    assert child not in (parent, peer) and handle == objects.child_handle
    assert launch["bottom"] <= launch["sp"] - call["stack_bytes"] < launch["sp"] < launch["top"]
    create = single(rows, OBJECT, task=parent, child=child, handle=handle, operation=24, state=4)
    activate = single(rows, OBJECT, task=parent, child=child, handle=handle, operation=54, state=0)
    alloc = single(rows, SUPERVISOR, partition=25, handle=1, operation=85, status=0, r3=objects.offer)
    payload = single(rows, OFFER, size=len(b"reglink name=SVCSILO_CLNT_SEM\0"), pc=0x200A7558)
    registered = single(rows, REGISTER, task=parent, offer=alloc["r3"], status=0, directory_slot=208, bucket=29)
    assert registered["cursor"] == registered["descriptor"] + 32
    assert registered["record"] == objects.record and registered["broker_record"] == 641199616
    assert len(matching(rows, BOUNDARY)) == 3 and all(r == start for r in matching(rows, BOUNDARY))
    assert rows[-1] == start and rows[-2] is registered
    ordered(rows, lookup, call, create, launch, activate, alloc, payload, rows[-3], registered)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(PREVIOUS)
    assert previous[-2]["event"] == RETURN and previous[-2]["result"] == 1
    controls = [(CONSTRUCTOR, key) for key in ("lr", "stack_bytes", "entry", "cache", "flags", "output")]
    controls += [(OBJECT, "child"), (ACTIVATE, "state"), (OFFER, "size"), (REGISTER, "broker_record"),
                 (REGISTER, "offer"), (REGISTER, "directory_slot"), (BOUNDARY, "owner")]
    verify(EXPECTED, "EEPROM_SYNC", lambda rows: check(rows, previous[-1]), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
