"""Follow the log worker's view binding and native queue registration after HEALTH wait 30."""

from pathlib import Path
import sys

from check_event_delivery import load_rows
from check_health_network_wait import ELAPSED, LOOKUP, PENDING, RESUME, SUPERVISOR, matching
from check_stack_poll import LOG, POLL, after_split, check_health

EXPECTED = LOG.with_name("health-log-queue.ndjson.gz")
ADR = LOG.with_name("health-adr.ndjson.gz")
REQUEST = "log queue region requested"
FILL = "log queue private page fill"
SUBMIT = "service queue registration submitted"
REPLY = "service queue registration reply"


NAMES = ("lcq_health", "lcq_ahs", "lcq_amail", "lcq_syslog", "lcq_live_logs", "lcq_snmp", "LogService_queue")
PREFIXES = {
    30: (0x16000000, 0x12000000),
    31: (0x04000000, 0x02000000),
    32: (0x10000000, 0x0A000000),
    33: (0x0C000000, 0x12000000),
    34: (0x0A000000, 0x08000000),
}


def check_registration(rows, name):
    pos = {id(row): i for i, row in enumerate(rows)}
    request, = matching(rows, REQUEST)
    task = request["task"]
    frame = matching(rows[:pos[id(request)]], RESUME)[-1]
    assert frame["partition"] == 25 and frame["task"] == task
    submitted, = matching(rows, SUBMIT, task=task)
    reply, = matching(rows, REPLY, task=task)
    startup = rows[pos[id(frame)]:pos[id(reply)]]
    assert not matching(startup[1:], RESUME)

    def allocation(op):
        row, = matching(startup, SUPERVISOR, partition=25, operation=op)
        assert row["status"] == 0
        return row["r3"]

    region, = matching(startup, "private RAM region mapped")
    bind, = matching(startup, SUPERVISOR, partition=25, handle=request["reference"], operation=21)
    assert bind["status"] == 0
    assert request["owner"] == region["owner"] and request["view"] == region["destination"]
    assert region["page"] == frame["prefix"] + request["local"]
    assert region["physical"] % 4096 == 0
    assert region["source"] not in (request["slot"], request["view"])
    if name == "lcq_health":
        assert request["slot"] != request["view"] and request["reference"] == 257
        assert request["local"] == 0xF000 and not matching(startup, SUPERVISOR, operation=5)
    else:
        assert request["slot"] == request["view"] and allocation(5) == request["reference"]
    base, = matching(startup, SUPERVISOR, operation=7, handle=request["reference"])
    assert base["status"] == 0 and base["r3"] == request["local"]
    assert bind["r3"] == request["source"] == submitted["source"] == allocation(19)
    assert submitted["mutex"] == allocation(93) and submitted["ready"] == allocation(85)
    fill, = matching(startup, FILL, task=task)
    assert fill["local"] == request["local"] + 28 and fill["pc"] == 0x1782B98
    assert (fill["caller"], fill["start"], fill["length"]) == (0x1782FFC, fill["local"], 2092)
    assert fill["words"] == [0] * 4
    index = pos[id(fill)]
    first, completed, verified = rows[index + 1:index + 4]
    assert first["event"] == "first region store" and first["address"] == frame["prefix"] + fill["local"]
    assert first["value"] == 0 and first["size"] == 4
    assert completed["event"] == "first region store completed" and completed["pc"] == fill["pc"] + 4
    assert completed["physical"] == region["physical"]
    assert verified["event"] == "mapped page verified at next request" and verified["partition"] == 25
    received, = matching(startup, "manager received sender payload")
    assert received["size"] == len(name) + 34
    assert submitted["name"] == reply["name"] == name
    switch = rows[pos[id(reply)] - 1]
    assert switch["event"] == "native task switch" and switch["task"] == task
    assert (switch["operation"], switch["handle"], switch["state"]) == (152, 5, 0)
    assert switch["next_task"] == reply["selected"] != task
    assert reply["cursor"] == submitted["descriptor"] + 64 and reply["response_word"] == 0
    order = [frame, request, region, bind, base, fill, verified, submitted, received, reply]
    indices = [pos[id(row)] for row in order]
    assert indices == sorted(set(indices))
    return region, submitted, verified["sha256"]


def check_service(rows):
    replies = [i for i, row in enumerate(rows) if row["event"] == REPLY]
    assert len(replies) == len(matching(rows, REQUEST)) == len(NAMES)
    start = 0
    regions, submissions, hashes = [], [], set()
    for name, end in zip(NAMES, replies, strict=True):
        region, submitted, digest = check_registration(rows[start:end + 1], name)
        regions.append(region)
        submissions.append(submitted)
        hashes.add(digest)
        start = end + 1
    assert len({r["owner"] for r in regions}) == len(hashes) == 1
    for key in ("source", "destination", "physical"):
        assert len({r[key] for r in regions}) == len(NAMES)
    assert len({s["task"] for s in submissions}) == 1
    assert len({s[key] for s in submissions for key in ("source", "mutex", "ready")}) == 3 * len(NAMES)
    task = submissions[-1]["task"]
    rest = rows[start:]
    endpoint, = matching(rest, "log service endpoint receive", task=task)
    ready, = matching(rest, "log queue semaphore receive", task=task)
    assert ready["ready"] == submissions[-1]["ready"] != endpoint["service"]
    assert len({endpoint["record"], endpoint["endpoint"], ready["record"], ready["semaphore"]}) == 4
    posted = []
    for event, target in ((endpoint, "service"), (ready, "ready")):
        i = rest.index(event)
        call = rest[i - 1]
        assert call["event"] == SUPERVISOR and call["partition"] == 25
        assert (call["operation"], call["handle"], call["r3"], call["status"]) == (
            59, event["handle"], event[target], 0)
        posted.append(i)
    registration, = matching(rest, "LogService registration reply", task=task)
    assert registration["transferred"] == 1 and registration["response_word"] == 0
    allocation, = matching(rest[:rest.index(registration)], SUPERVISOR, partition=25, operation=58)
    assert allocation["status"] == 0 and allocation["r3"] == endpoint["service"]
    assert rest.index(registration) < posted[0] < posted[1]
    wait = rest[posted[1] + 1]
    assert wait["event"] == "native task switch" and wait["task"] == task
    assert (wait["operation"], wait["state"]) == (56, 21)
    assert rest.index(wait) < rest.index(matching(rest, ELAPSED)[0])


def check_schedule(previous, rows):
    check_health(previous, rows, 35, first=30, prefixes=PREFIXES)
    selected, = matching(rows, "monitor task selected after idle")
    i = rows.index(selected)
    clock, yielded, resumed = rows[i - 1], rows[i + 1], rows[i + 2]
    assert clock["event"] == "idle clock delivery" and yielded["event"] == "monitor task yielded"
    assert selected["priority"] == 128 and selected["task"] == yielded["task"]
    assert selected["counter"] == yielded["counter"] == clock["counter"]
    assert resumed["event"] == RESUME and yielded["entry"] == resumed["entry"]
    assert yielded["selected"] == resumed["task"] == clock["task"]
    pending = matching(rows, PENDING)[-1]
    child, switch, send, end = rows[-4:]
    assert child["event"] == "cold startup peer scheduled" and child["name"] == "nvdimm_adr_mon_task"
    assert switch["event"] == "native task switch" and switch["partition"] == 47
    assert send["event"] == "provider client send" and send["name"] == "iLOEvents"
    assert send["task"] == switch["task"] and send["handle"] == switch["handle"]
    assert end["event"] == "HEALTH waiting at ADR monitor dispatch"
    assert child["task"] == switch["next_task"] == end["selected"]
    assert child["entry"] == switch["pc"] == end["entry"] == 0x11E24
    for field in ("task", "timer", "deadline"):
        assert pending[field] == end[field]
    assert 0 < end["remaining_q32"] < pending["deadline"] - pending["now"]


def check_adr(dispatch: dict, rows: list[dict], *, synchronous_restart: bool = False) -> None:
    """Join the monitor's wait to the other task's ROM transfer.

    Args:
        dispatch: Selection of the ADR monitor.
        rows: Execution from monitor entry through the ROM request copy.
        synchronous_restart: Require operation 91 to return to its own caller
            after restart. The empty-table control switches tasks instead.
    """
    child = dispatch["selected"]
    assert rows[0]["event"] == RESUME and rows[0]["entry"] == dispatch["entry"]
    assert rows[0]["task"] == child and rows[0]["partition"] == 47
    reads = matching(rows, "modeled ADR read")
    stores = matching(rows, "ADR store without effect")
    assert rows[1:9] == reads + stores
    assert all(row["task"] == child for row in reads + stores)
    assert [(r["physical"], r["size"], r["value"]) for r in reads] == [
        (0x800000B4, 4, 0), (0x800000B0, 4, 0)]
    assert [(r["physical"], r["size"]) for r in stores] == [(0x8000004E, 2), (0x80000100, 4)] * 3
    assert [r["value"] for r in stores] == [6, 64, 30, 1 << 30, 31, 1 << 31]
    wait, = matching(rows, "native task switch", task=child, operation=153)
    queued, = matching(rows, "task queued on endpoint", task=child)
    assert wait["state"] == 21 and wait["handle"] == queued["handle"]
    client = wait["next_task"]
    assert queued["selected"] == client != child
    lookup, = matching(rows, LOOKUP, task=client, name="romchf_service")
    assert lookup["response_word"] == 0
    restart, = matching(rows, "supervisor restart", task=client, operation=91)
    assert restart["next_r3"] == restart["prior_r3"] + 17
    index = rows.index(restart)
    same, frame, switched = rows[index + 1:index + 4]
    assert same["event"] == "native same-task restart" and frame["event"] == RESUME
    assert same["task"] == same["next_task"] == frame["task"] == client
    assert restart["pc"] == same["resume"] == same["pc"] == frame["entry"]
    assert switched["resume"] == restart["pc"] + 4
    if synchronous_restart:
        assert switched["event"] == SUPERVISOR and switched["status"] == 0
        assert switched["partition"] == frame["partition"] == 47 and switched["r3"] == restart["next_r3"]
        following = rows[index + 4]
        assert following["event"] == "native task switch" and following["task"] == client
        assert (following["handle"], following["operation"]) == (5, 152)
    else:
        assert switched["event"] == "native task switch" and switched["task"] == client
    assert switched["handle"] == same["handle"] == 71 and switched["operation"] == same["operation"] == 91
    pair, switch, delivered = rows[-3:]
    assert pair["event"] == "NVDIMM ROM request paired" and switch["event"] == "native task switch"
    assert delivered["event"] == "NVDIMM ROM request delivered"
    assert switch["task"] == pair["task"] == delivered["task"] == client
    assert (switch["operation"], switch["handle"], switch["state"]) == (152, lookup["handle"], 21)
    assert switch["next_task"] == pair["worker"] != client
    assert delivered["length"] == pair["length"] == 20
    assert delivered["request"] == pair["request"] != pair["receive"] == delivered["receive"]
    assert pair["caller"] + 32 == delivered["source_cursor"]
    assert pair["destination"] + 32 == delivered["target_cursor"]
    assert rows.index(wait) < rows.index(queued) < rows.index(lookup) < index


def check_adr_controls(dispatch, rows):
    for event, field in (("modeled ADR read", "value"), ("ADR store without effect", "size"),
                         ("supervisor restart", "next_r3"), ("NVDIMM ROM request paired", "receive"),
                         ("NVDIMM ROM request delivered", "target_cursor")):
        altered = rows.copy()
        index = next(i for i, row in enumerate(rows) if row["event"] == event)
        altered[index] = dict(rows[index], **{field: rows[index][field] + 1})
        try:
            check_adr(dispatch, altered)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {event} field {field}")


def controls(previous, rows):
    probes = [(REQUEST, "slot"), (FILL, "length"), ("first region store completed", "physical"),
              (SUBMIT, "ready"), (REPLY, "cursor"), ("log queue semaphore receive", "record"),
              ("log service endpoint receive", "service"), ("monitor task yielded", "counter"),
              ("HEALTH waiting at ADR monitor dispatch", "timer")]
    for event, key in probes:
        altered = rows.copy()
        i = next(i for i, row in enumerate(rows) if row["event"] == event)
        value = rows[i][key] + 1
        if event == REQUEST:
            value = rows[i]["view"]
        if event == "log queue semaphore receive":
            value = matching(rows, "log service endpoint receive")[0]["record"]
        altered[i] = dict(rows[i], **{key: value})
        try:
            check_service(altered)
            check_schedule(previous, altered)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {event} field {key}")


if __name__ == "__main__":
    through_adr = "--through-adr" in sys.argv
    paths = [Path(arg) for arg in sys.argv[1:] if arg != "--through-adr"]
    assert len(paths) <= 1
    previous = load_rows(POLL) + load_rows(LOG)
    expected = load_rows(EXPECTED)
    extension = load_rows(ADR) if through_adr else []
    if paths:
        combined = after_split(paths[0])
        assert combined[:len(previous)] == previous
        observed = combined[len(previous):]
    else:
        observed = expected + extension
    if through_adr:
        observed, continuation = observed[:len(expected)], observed[len(expected):]
        check_adr(observed[-1], continuation)
        assert continuation == extension
        check_adr_controls(observed[-1], continuation)
        print(f"Verified {len(continuation)} more events through the NVDIMM worker's ROM service request.")
    check_service(observed)
    check_schedule(previous, observed)
    assert observed == expected
    controls(previous, observed)
    print(f"Verified {len(observed)} events, seven log queues, both receives and HEALTH wait 35.")
