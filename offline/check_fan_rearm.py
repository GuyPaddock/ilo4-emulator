"""Join the fan timer, USB queue publication and DVI client observations."""

from copy import deepcopy
import sys

from check_fan_deadline import FAN, TIMER, pending_wait, rearmed_wait
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single
from check_usb_keyboard import EXPECTED as PRIOR, OFFER, REPLY, QUEUED

EXPECTED = PRIOR.with_name("fan-rearm.ndjson.gz")
USB = 0x23485000
DVI = 0x224A0000
HOST_CLIENT = 0x229F4000
CREATE = "USB service constructor"
SIZE = "USB service queue dimensions"
VIEW = "USB service view resolved"
MAP = "private RAM region mapped"
COPY = "hostService payload copied"
CLIENT = "USB queue client mapping"
ATTACH = "USB queue client store verified"
LOOKUP = "runtime resource lookup reply"
RECEIVE = "provider event with endpoint transferred"
RETURN = "provider client reply"


def check_worker(rows: Rows, prior: Rows) -> None:
    child = single(prior, "cold startup peer scheduled", name="usb_service_TASK", task=USB, handle=356)
    assert rows[0]["task"] == prior[-2]["next_task"] == USB
    assert rows[0]["entry"] == prior[-2]["pc"] == child["entry"] == 0x1D218
    create = single(rows, CREATE, task=USB, name="usb_service", pc=0x1881164, child=356,
                    handler=0x2055C, request=460, reply=3084)
    size = single(rows, SIZE, task=USB, entries=4, width=512, pc=0x18811C4)
    view = single(rows, VIEW, task=USB, handle=258, view=9947, source=380, local=0x6F000)
    page = single(rows, MAP, destination=view["target"], page=rows[0]["prefix"] + view["local"],
                  physical=view["physical"], owner=0x23241000)
    store = single(rows, "first region store", address=page["page"] + 28, size=4, value=0)
    done = single(rows, "first region store completed", physical=page["physical"], pc=0x1782B9C)
    queue = single(rows, OFFER, name="usb_service_queue", task=USB, source=view["source"], mutex=381, ready=382)
    reply = single(rows, REPLY, name=queue["name"], task=USB, response_word=0, cursor=queue["descriptor"] + 64)
    idle = single(rows, "idle clock delivery", task=USB, operation=56)
    ordered(rows, create, size, view, page, store, done, queue, reply, idle)

    queued = matching(prior, QUEUED)
    assert len(queued) == 2
    transfers = []
    for post in queued:
        received = single(rows, RECEIVE, task=post["task"], tx=post["request"], worker=0x240B1000)
        returned = single(rows, RETURN, client=post["task"], request=post["request"],
                          task=received["worker"], receive=received["rx"])
        transfers.extend((received, returned))
    ordered(rows, idle, *transfers)


def check_dvi(rows: Rows, prior: Rows, wait: dict) -> None:
    host = single(rows, LOOKUP, task=HOST_CLIENT, name="hostService", handle=412, previous_total=411, new_total=412)
    send = single(rows, COPY, sender=HOST_CLIENT, reference=host["reference"], endpoint=host["target"], length=4360)
    reply = single(rows, COPY, receiver=HOST_CLIENT, sender=send["receiver"], length=4364, tx=send["rx"], rx=send["tx"])
    keyboard = single(prior, OFFER, name="USB_KB_Mouse_Queue")
    client = single(rows, CLIENT, task=DVI, name=keyboard["name"], first_handle=103, ready=105, local=0xE000)
    assert client["handles"] == [keyboard[k] for k in ("source", "mutex", "ready")]
    source = single(prior, MAP, source=client["targets"][0], owner=client["owner"])
    assert source["physical"] == client["physical"] == 0x2348C000
    store = single(rows, ATTACH, task=DVI, physical=client["physical"], offset=80, previous=1, value=2)
    irc = single(rows, OFFER, task=DVI, name="P84_IRC_QUEUE", source=134, mutex=135, ready=136)
    posted = single(rows, REPLY, task=DVI, name=irc["name"], response_word=0)
    region = single(rows, LOOKUP, task=DVI, name="MRDVCCRC", response_word=0, handle=145)
    board = single(rows, "DVI board sample", task=DVI, pc=0x12830, physical=0xC00000A0, size=4, value=0)
    device = single(rows, LOOKUP, task=DVI, name="IODDVC", response_word=0, handle=148)
    ordered(rows, host, wait, send, reply, client, store, irc, posted, region, board, device)
    assert device is rows[-1]


def check(rows: Rows, prior: Rows, arm: dict, earlier: Rows) -> None:
    check_worker(rows, prior)
    wait, gap = rearmed_wait(arm, earlier, rows)
    assert gap == 532571650
    check_dvi(rows, prior, wait)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prior = load_rows(PRIOR)
    arm, earlier = pending_wait()
    controls = [(CREATE, "handler"), (SIZE, "entries"), (VIEW, "view"), (MAP, "physical"),
                (RECEIVE, "tx"), (RETURN, "receive"), (LOOKUP, "response_word"), (COPY, "reference"),
                (CLIENT, "physical"), (ATTACH, "offset")]
    verify(EXPECTED, "FAN_REARM", lambda rows: check(rows, prior, arm, earlier), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
    for field in ("record", "now", "deadline", "remaining_q32"):
        altered = deepcopy(load_rows(EXPECTED))
        single(altered, "native peer timer wait", task=FAN, handle=TIMER)[field] ^= 1
        try:
            rearmed_wait(arm, earlier, altered)
        except AssertionError:
            continue
        raise AssertionError(field)
    print("Rejected four altered fan timer fields.")
