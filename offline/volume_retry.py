"""Observe the original I²C pair, queued clock client and timer during fan discovery."""

from unicorn import Uc

from gpio_queue import rtc_pending
from provider_clients import owner
from retry_lookup import local_slot, word
from root_timer import q32


def sample_queue(cpu: Uc, tasks: dict[int, int], events: list[dict], stage: str) -> dict:
    """Match a still-paired request and a waiting client to the active kernel objects.

    Args:
        cpu: Kernel context with the current physical backing.
        tasks: Scheduler task-to-partition table.
        events: Earlier observations on this same branch.
        stage: Boundary at which the fan has armed timer 407.

    Returns:
        Both request identities and the I²C worker's pending timer.
    """
    rtc, = (row for row in events if row["event"] == "RTC worker queued before idle")
    paired = next(row for row in reversed(events) if row["event"] == "native single-page service copy"
                  and row["length"] == 1116 and row["reply"] == 0 and tasks[row["worker"]] == 9)
    worker, client = paired["worker"], paired["task"]
    assert tasks[client] == 25 and client != rtc["task"]
    namespace = word(cpu, worker + 0x78)
    server = local_slot(cpu, namespace, 197)
    assert server == rtc["server"] and rtc["depth"] == 1
    assert rtc_pending(cpu, tasks, rtc["task"], rtc["request"], rtc["handle"]) == rtc
    receive = local_slot(cpu, namespace, 191)
    request = word(cpu, receive + 40)
    assert (request, receive) == (paired["tx"], paired["rx"])
    assert word(cpu, request + 40) == receive and owner(cpu, request) == client
    assert word(cpu, client + 0x124) == request and word(cpu, client + 0x158) == 21
    timer = local_slot(cpu, namespace, 47)
    assert word(cpu, timer) == 47 << 6 | 7 and word(cpu, worker + 0x158) == 21
    assert word(cpu, timer + 12) == word(cpu, worker + 0x124) != 0
    deadline = q32(cpu, timer + 32)
    now = q32(cpu, 0x200EF3DC)
    assert now < deadline
    return dict(event="I2C pair during fan discovery", stage=stage, worker=worker, server=server,
                client=client, tx=request, rx=receive, waiting=rtc["task"], queued=rtc["request"],
                timer=timer, now=now, deadline=deadline)
