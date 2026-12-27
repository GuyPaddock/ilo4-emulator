"""Check native iLOService publication separately from worker and queue creation."""

import sys

from check_eeprom_sync import ACTIVATE, EXPECTED as SYNC, OBJECT, REGISTER
from check_ilo_call import CALL, EXPECTED as PREVIOUS, SEND, TRANSFER
from check_peci_clients_trace import verify
from check_thermal_workers_trace import RESUME, SWITCH, Rows, load_rows, matching, ordered, single

EXPECTED = PREVIOUS.with_name("ilo-endpoint.ndjson.gz")
POST = "provider request posted on child task"
MAP = "private RAM region mapped"
FILL = "iLOService queue page fill"
SUBMIT = "service queue registration submitted"
SECOND = "second iLOService worker waiting"
ENDPOINT = "iLOService directory endpoint"
REPLY = "iLOService registration reply"


def workers(rows: Rows, call: dict, previous_offer: dict) -> tuple[dict, dict]:
    """Check the reused slot by current type and owner across both launches."""
    sequence = []
    launches = []
    for index, (handle, request) in enumerate(((136, 154), (205, 226)), 1):
        launch = single(rows, ACTIVATE, task=call["task"], name=f'iLOService_Worker_{index}',
                        handle=handle, state=4, priority=call["priority"], entry=0x1880C98)
        child = launch["child"]
        created = single(rows, OBJECT, task=call["task"], child=child, handle=handle, state=4, operation=24)
        post = single(rows, POST, task=call["task"], child=child, request_handle=request, child_handle=handle)
        if index == 2:
            assert request == previous_offer["offer"] and post["record"] == previous_offer["record"]
        ready = single(rows, OBJECT, task=call["task"], child=child, handle=handle, state=0, operation=54)
        sequence.extend((created, post, launch, ready))
        launches.append(launch)
    first, second = launches
    assert first["child"] != second["child"] and first["top"] <= second["bottom"]
    ordered(rows, *sequence)
    return first, second


def check(rows: Rows, previous: Rows, offer: dict) -> None:
    call = single(previous, CALL)
    parent = call["task"]
    first, second = workers(rows, call, offer)
    region = single(rows, MAP, page=0x60EB000, physical=0x24087000, owner=0x23FBB000,
                    source=0x240B8B80, destination=0x240BB3C0)
    fill = single(rows, FILL, task=parent, local=0xEB01C, pc=0x1782B98, length=2092)
    stored = single(rows, "first region store completed", physical=region["physical"], pc=fill["pc"] + 4)
    queue = single(rows, SUBMIT, task=parent, name="iLOService_queue", source=228, mutex=112, ready=294)
    sent = single(previous, TRANSFER)
    accepted = single(rows, "service queue registration reply", task=parent, name=queue["name"],
                      response_word=0, cursor=queue["descriptor"] + 64, selected=sent["receiver"])
    reply = single(rows, TRANSFER, sender=sent["receiver"], receiver=sent["sender"], reply=True,
                   tx=sent["rx"], rx=sent["tx"], length=2652, first=36, pages=6,
                   destination=sent["source"] + 32)
    send = single(previous, SEND)
    event = single(rows, "local event reply", task=send["worker"], client=send["task"],
                   request=send["request"], receive=send["peer"], value=22)
    dispatches = []
    for launch in (first, second):
        dispatches.extend((single(rows, SWITCH, next_task=launch["child"], pc=launch["entry"], sp=launch["sp"]),
                           single(rows, RESUME, task=launch["child"], entry=launch["entry"])))
    waiting = single(rows, "native semaphore wait on unowned object", task=first["child"],
                     selected=second["child"], handle=233)
    joined = single(rows, SECOND, task=second["child"], first=first["child"], head=waiting["request"],
                    handle=233, semaphore=waiting["semaphore"], selected=parent, count=0xFFFFFFFE)
    assert joined["head"] != joined["request"]
    removal = single(rows, "service name removal reply", name=call["name"], response_word=138, task=parent)
    endpoint = single(rows, ENDPOINT, task=parent, slot=210, handle=296, offered=0x240B7C80,
                      endpoint=0x2637EF00, peer=0x240B7C40)
    result = single(rows, REPLY, name=call["name"], task=parent, response_word=0, transferred=1, cursor=0x7B4E4)
    ordered(rows, first, second, region, fill, stored, queue, accepted, reply, event,
            *dispatches[:3], waiting, dispatches[3], joined, removal, endpoint, result)
    assert rows[-2] is result and rows[-1] == previous[-1]


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(PREVIOUS)
    offer = single(load_rows(SYNC), REGISTER)
    controls = [(POST, "child"), (ACTIVATE, "handle"), (MAP, "physical"), (FILL, "local"), (SUBMIT, "ready"),
                (TRANSFER, "first"), (TRANSFER, "tx"), (SECOND, "head"), (SECOND, "count"), (SECOND, "first"),
                (ENDPOINT, "peer"), (ENDPOINT, "slot"), (ENDPOINT, "endpoint"), (REPLY, "cursor")]
    verify(EXPECTED, "ILO_ENDPOINT", lambda rows: check(rows, previous, offer), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
