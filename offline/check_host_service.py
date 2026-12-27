"""Check the host's first service exchange and subsequent endpoint publication."""

import sys

from check_ilo_client import BOUNDARY, COPY, EXPECTED as CLIENT, LOOKUP, PREVIOUS as ENDPOINT
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = CLIENT.with_name("host-service.ndjson.gz")
PAIR = "iLOService paired and queued receives"
WAIT = "second iLOService worker waiting"
STORES = "host transfer stores"
ASM = "host shared synthetic ASM page"
READ = "modeled host register read"
WRITE = "discarded host register store"
CHILD = "svcsHost child activated"
DPT = "svcsHost DPT wait"
DIRECTORY = "hostService directory endpoint"
REGISTER = "hostService registration reply"


def check(rows: Rows, previous: Rows, prior_wait: dict) -> None:
    host = previous[-1]["task"]
    before = single(previous, BOUNDARY)
    first, second = matching(rows, BOUNDARY)
    assert first["now"] > before["now"] and dict(before, now=first["now"]) == first == second
    provider = before["task"]
    pair = single(rows, PAIR, task=provider, selected=prior_wait["first"])
    assert pair["paired"] != pair["queued"]
    wait = single(rows, WAIT, task=pair["selected"], first=prior_wait["task"], selected=provider,
                  semaphore=prior_wait["semaphore"], head=prior_wait["request"], request=prior_wait["head"])
    request, reply = matching(rows, COPY)
    sent, returned = matching(rows, STORES)
    for direction, (copy, stores) in enumerate(((request, sent), (reply, returned))):
        sender, receiver = (provider, host) if direction else (host, provider)
        tx, rx = (pair["paired"], pair["client"]) if direction else (pair["client"], pair["paired"])
        assert copy["reply"] == direction and copy["advance"] == (16 if direction else 32)
        assert copy["task"] == stores["sender"] == sender
        assert copy["worker"] == stores["receiver"] == receiver
        assert copy["tx"] == stores["tx"] == tx and copy["rx"] == stores["rx"] == rx
        assert copy["length"] == copy["declared"] == stores["count"] == 4 * stores["words"] == 268
    worker_page, host_page = matching(rows, ASM)
    assert worker_page["task"] == wait["task"] and host_page["task"] == host
    assert worker_page["physical"] == host_page["physical"] == 0xD0000000
    power, log, led, vcom = matching(rows, CHILD)
    assert [c["name"] for c in (power, log, led, vcom)] == [
        "p84_pwr_mon", "p84_log_data", "health_led", "hostService_VCom"]
    assert all(c["parent"] == host and c["priority"] == 127 for c in (power, log, led, vcom))
    lookup = single(rows, LOOKUP, task=log["child"], name="IODDPT", handle=144, response_word=0)
    read = single(rows, READ, task=log["child"], offset=190, width=2, value=0)
    setup = single(rows, WRITE, task=host, offset=225, width=1, value=0)
    write = single(rows, WRITE, task=read["task"], offset=read["offset"], width=2, value=read["value"] | 0x33)
    blocked = single(rows, DPT, task=log["child"], selected=led["child"], reference=lookup["reference"],
                     target=lookup["target"], driver=0x200EF62C)
    endpoint = single(rows, DIRECTORY, task=vcom["child"], slot=211, handle=154)
    registered = single(rows, REGISTER, task=endpoint["task"], name="hostService", response_word=0, transferred=1)
    assert registered is rows[-1]
    ordered(rows, request, sent, pair, first, worker_page, wait, reply, returned, second,
            setup, host_page, power, log, led, lookup, read, write, blocked, vcom, endpoint, registered)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(CLIENT)
    prior_wait = single(load_rows(ENDPOINT), WAIT)
    controls = [(PAIR, "paired"), (BOUNDARY, "fan"), (COPY, "tx"), (STORES, "words"), (WAIT, "head"),
                (ASM, "physical"), (CHILD, "parent"), (READ, "value"), (WRITE, "offset"), (DPT, "target"),
                (DIRECTORY, "task"), (REGISTER, "transferred")]
    verify(EXPECTED, "HOST_SERVICE", lambda rows: check(rows, previous, prior_wait), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
