"""Join the late IP client to network, GPIO and filesystem transfers."""

import sys

from check_board_wait import EXPECTED as BOARD
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = BOARD.with_name("ip-return.ndjson.gz")
OEM = 0x24074000
CLIENT = 0x2407C000
SERVER = 0x2250F000
GPIO = 0x23240000
QUEUE = "service queue registration reply"
SEMAPHORE = "OEM semaphore receive"
MAP = "network client source mapped"
SEND = "NetworkService request delivered"
REPLY = "NetworkService reply delivered"
LATCH = "GPIO modeled latch change"
COPY = "native single-page service copy"
SOURCE = "IP to ROM source during PJFS dispatch"
END = "svcsILO filesystem header and path delivered"


def check(rows: Rows, endpoint: int, retained: int) -> None:
    child = single(rows, "provider request posted on child task", task=OEM, child_handle=379, request_handle=386)
    fill = single(rows, "OEM queue page fill", task=OEM, local=0x10102C, length=2108)
    queue = single(rows, QUEUE, name="OEM_service_queue", task=OEM, response_word=0, selected=child["child"])
    wait = single(rows, "native semaphore wait on unowned object", task=child["child"], handle=372, selected=OEM)
    posts = matching(rows, SEMAPHORE)
    assert [(r["task"], r["handle"], r["ready"]) for r in posts] == [(OEM, 377, 376), (OEM, 391, 390)]
    page = single(rows, MAP, task=CLIENT, handle=338, endpoint=endpoint)
    sent = single(rows, SEND, sender=CLIENT, receiver=SERVER, length=860, first=316, pages=3)
    assert page["address"] & 0x1FFFFFF == sent["source"]
    reply = single(rows, REPLY, sender=SERVER, receiver=CLIENT, length=860, tx=sent["rx"], rx=sent["tx"])
    assert reply["destination"] == sent["source"] + 32
    call = single(rows, COPY, task=CLIENT, worker=GPIO, length=12, reply=0)
    payload = single(rows, "IP to ROM GPIO request", task=CLIENT, payload="e10d00002000000004000000")
    latch = single(rows, LATCH, task=GPIO, physical=0xD1000004, previous=retained, value=0x80)
    result = single(rows, COPY, task=GPIO, worker=CLIENT, tx=call["rx"], rx=call["tx"], length=515, reply=1)
    request = single(rows, "svcsILO filesystem request", task=CLIENT, command=8, path="i:/vol0/cfg/ilo.bin")
    source = single(rows, SOURCE, task=CLIENT, descriptor=request["descriptor"], physical=page["physical"])
    end = single(rows, END, client=CLIENT, descriptor=source["descriptor"], receive_request=source["receiver"],
                 worker=source["worker"], selected=source["worker"], header_bytes=72, path_bytes=20)
    ordered(rows, child, fill, queue, wait, *posts, page, sent, reply, call, payload, latch, result, request, source, end)
    assert end is rows[-1]


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prior = load_rows(BOARD.with_name("second-log.ndjson.gz"))
    first = single(prior, LATCH, task=GPIO, physical=0xD1000004, previous=0x80, value=0xA0)
    earlier = load_rows(BOARD.with_name("eeprom-queue.ndjson.gz"))
    endpoint, = {r["endpoint"] for r in matching(earlier, MAP)}
    controls = [(MAP, "endpoint"), (QUEUE, "selected"), (SEMAPHORE, "ready"), (MAP, "address"), (SEND, "first"),
                (REPLY, "rx"), (COPY, "tx"), (LATCH, "previous"), (SOURCE, "physical"), (END, "path_bytes")]
    verify(EXPECTED, "IP_RETURN", lambda rows: check(rows, endpoint, first["value"]),
           controls, sys.argv[1] if len(sys.argv) == 2 else None)
