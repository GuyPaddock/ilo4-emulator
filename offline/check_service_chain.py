"""Relate populated retries to published services on the separate empty schedule."""

import check_eeprom_queue_trace as polls
from check_eeprom_frames import TASKS, dispatch
from check_fan_retry_trace import COMMON, EXPECTED as EMPTY, LOOKUP, STACK, SWITCH, service_retries
from check_volume_interface import Rows, load_rows, matching, ordered, single
from check_volume_retry import EXPECTED as POPULATED


def archived(name: str) -> Rows:
    """Load a neighboring lifecycle trace.

    Args:
        name: Stem of a compressed NDJSON capture.

    Returns:
        The capture in execution order.
    """
    return load_rows(POPULATED.with_name(name + ".ndjson.gz"))


def recovered_client(name: str, miss: dict, publication: Rows, clients: Rows, publisher: int) -> dict:
    """Connect a registration to the same client's formerly unsuccessful descriptor.

    Args:
        name: Exact service name.
        miss: Unsuccessful directory request on the schedule under test.
        publication: Ordered registration evidence from that schedule.
        clients: Later scheduler observations.
        publisher: Task that creates the service.

    Returns:
        First successful matching client reply.
    """
    link = single(publication, name + " directory endpoint", task=publisher)
    reply = single(publication, name + " registration reply", name=name, task=publisher,
                   response_word=0, transferred=1)
    ordered(publication, link, reply)
    assert miss["name"] == name and miss["response_word"] == 138
    return single(clients, LOOKUP, task=miss["task"], partition=miss["partition"],
                  descriptor=miss["descriptor"], name=name, target=link["endpoint"], response_word=0)


def reference(retries: Rows, provider: int) -> tuple[dict, dict]:
    """Check the publication chain using the empty schedule as a comparison only.

    Args:
        retries: First retry from the populated schedule.
        provider: Populated EEPROM client.

    Returns:
        First populated misses for the host and power clients.
    """
    empty = service_retries(load_rows(EMPTY))
    populated = service_retries(retries)
    assert empty == populated
    _, host, _, _, power, _, _ = empty
    launch = dispatch(load_rows(TASKS))
    assert launch["child"] == provider and launch["name"] == "VascomMsgSvcIlo"
    single(archived("eeprom-return"), "scheduled EEPROM caller return", task=provider, result=1)
    single(archived("eeprom-sync"), "provider activation request", task=provider, name="eeprom SN sync")
    single(archived("ilo-call"), "provider reached service call", task=provider, name="iLOService", lr=0x13744)
    found = recovered_client("iLOService", host, archived("ilo-endpoint"), archived("ilo-client"), provider)
    host_rows = archived("host-service")
    child = single(host_rows, "svcsHost child activated", parent=found["task"], name="hostService_VCom")
    ordered(host_rows, child, single(host_rows, "hostService directory endpoint"))
    power_found = recovered_client("hostService", power, host_rows, archived("power-host"), child["child"])
    startup = archived("power-api-trial")
    api = single(startup, "cold startup peer scheduled", name="pwrmgr_api")
    selected = single(startup, SWITCH, task=power_found["task"], next_task=api["task"], pc=api["entry"])
    ordered(startup, api, selected)
    registered = archived("power-registration-trial")
    queue = single(registered, "service queue registration reply", task=api["task"],
                   name="pwrmgr_api_queue", response_word=0)
    link = single(registered, "power API directory endpoint", task=api["task"], slot=241)
    ordered(registered, queue, link)
    return populated[1], populated[4]


def check_repeated(rows: Rows, first: Rows, task: int, count: int) -> None:
    """Verify repeated misses against the same task's original call and return.

    Args:
        rows: New interval bounded by messaging task activity.
        first: Initial populated retries.
        task: One identified service client.
        count: Expected complete attempts.
    """
    initial = single(first, LOOKUP, task=task, response_word=138)
    call = single(first, STACK, task=task, pc=0x1881864, result=0)
    returns = matching(first, STACK, task=task, pc=0x18818BC, result=138)
    assert call["returns"][:3] == COMMON and call["returns"] == returns[-1]["returns"]
    ordered(first, call, initial, returns[-1])
    attempts = [row for row in rows if row["event"] in (LOOKUP, STACK) and row.get("task") == task]
    assert attempts == [call, initial, returns[-1]] * count, (task, len(attempts), count)


def poll_intervals(rows: Rows, start: dict, worker: int) -> tuple[int, int, int]:
    """Partition an attempt at native message handoffs on the modeled Q32 clock.

    Args:
        rows: Scheduled work through one requeue, beginning after the last one.
        start: Previous blocked poll boundary.
        worker: Task serving the clock and EEPROM requests.

    Returns:
        Ticks until transfer, transfer to status, and status to the next blocked poll.
    """
    clock_reply = single(rows, "RTC I2C reply started", task=worker)
    transfer = single(rows, polls.ACK, sender=start["task"], receiver=worker)
    receipt = single(rows, polls.RETURN, task=start["task"], status_word=29, r0=0)
    again = single(rows, polls.RETRYING, task=start["task"])
    before, after = matching(rows, polls.BOUNDARY)
    timer = single(rows, polls.POLL, task=start["task"], pc=0x175F0, r0=29)
    ordered(rows, clock_reply, transfer, receipt, timer, before, again, after)
    assert rows[-1] is after and after["task"] == before["task"] == start["task"]
    now = start["now"]
    times = {}
    waits = []
    for row in rows:
        if row["event"] == "idle clock delivery":
            assert row["now"] > now
            now = row["now"]
        if row is clock_reply or row is transfer or row is receipt or row is before:
            times[id(row)] = now
        if (row["event"] in (polls.BLOCK, polls.WAIT) and row["task"] == worker
                and row["remaining_q32"] == 1 << 32 and id(transfer) in times and id(receipt) not in times):
            assert row["handle"] == 47
            waits.append(now)
    sent, received = times[id(transfer)], times[id(receipt)]
    assert times[id(clock_reply)] == sent and times[id(before)] == before["now"]
    assert len(waits) == 2 and sent <= waits[0]
    assert waits[0] + (1 << 32) <= waits[1] and waits[1] + (1 << 32) <= received
    assert start["now"] < sent < received <= before["now"] < after["now"]
    return sent - start["now"], received - sent, after["now"] - received


def empty_intervals() -> tuple[int, int, int]:
    """Measure the shared count-six attempt in the earlier empty schedule."""
    prior = archived("eeprom-cycles")[-1]
    rows = archived("worker-delays")
    end = matching(rows, polls.BOUNDARY)[1]
    single(rows, polls.POLL, task=prior["task"], count=6, pc=0x175F0)
    result = poll_intervals(rows[:rows.index(end) + 1], prior, archived("eeprom-queue")[0]["worker"])
    assert result == (4273921957, 8706942386, 21496311)
    return result


if __name__ == "__main__":
    assert __debug__
    first = load_rows(POPULATED)
    clients = reference(first, first[-1]["client"])
    for client in clients:
        check_repeated(archived("volume-i2c"), first, client["task"], 7)
    print("Empty count-six poll intervals in Q32 ticks", empty_intervals())
    print("Matched both upstream caller stacks and the separate empty-platform service publications.")
