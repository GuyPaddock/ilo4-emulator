"""Observe the scheduled GPIO backlog while BLACKBOX and RTC execute."""

import struct

from cold_startup_peers import peer_wait
from health_interface import Interface, task_name
from provider_clients import owner, queued
from retry_lookup import local_slot, word
from smif_transfer import compare_pages
from unicorn import Uc


def waiting_gpio(cpu: Uc, tasks: dict[int, int], interface: Interface) -> dict:
    """Inspect the existing delivery, separate timer wait and still queued callers."""
    worker, = [task for task in tasks if tasks[task] == 14 and task_name(cpu, task) == "Initial"]
    namespace = word(cpu, worker + 0x78)
    server = local_slot(cpu, namespace, 59)
    assert server == interface.server and word(cpu, server) == 59 << 6 | 2
    assert word(cpu, server + 16) == interface.binding["target"]
    rx = local_slot(cpu, namespace, 53)
    tx = word(cpu, rx + 40)
    assert owner(cpu, rx) == worker and word(cpu, tx + 40) == rx
    client = owner(cpu, tx)
    assert tasks[client] == 5 and task_name(cpu, client) == "gpio_mon"
    assert word(cpu, client + 0x158) == 21 and word(cpu, client + 0x124) == tx
    timer = local_slot(cpu, namespace, 47)
    wait = peer_wait(cpu, worker, 47, timer)
    assert word(cpu, timer + 12) == word(cpu, worker + 0x124) != rx
    tree = queued(cpu, server, tasks, (1, 127, 190))
    assert tree[word(cpu, interface.parent + 0x124)] == interface.parent and tx not in tree
    compare_pages(cpu, interface.snapshot)
    return dict(event="GPIO waiting with paired VRD request", worker=worker, client=client, tx=tx, rx=rx,
                src=word(cpu, tx + 36), dst=word(cpu, rx + 36), timer=timer, remaining_q32=wait["remaining_q32"],
                head=word(cpu, server + 12) & ~63, server=server,
                members=[dict(task=t, request=q, partition=tasks[t], priority=word(cpu, q+40)) for q, t in tree.items()])


def rtc_pending(cpu: Uc, tasks: dict[int, int], task: int, request: int, handle: int) -> dict:
    """Identify the I2C endpoint independently through the resource directory."""
    slot = local_slot(cpu, word(cpu, task + 0x78), handle)
    assert word(cpu, slot) == handle << 6 | 1 and task_name(cpu, task) == "Realtime Clock"
    endpoint = word(cpu, slot + 32)
    server = word(cpu, endpoint + 16)
    assert word(cpu, endpoint) & 63 == 2 and word(cpu, server) == 197 << 6 | 2
    assert word(cpu, server + 16) == endpoint
    directory = bytes(cpu.mem_read(word(cpu, 0x20009C00), 1024 * 100))
    offset, = [i for i in range(0, len(directory), 100) if directory.startswith(b"I2CService\0", i)]
    record, = struct.unpack_from("<I", directory, offset + 88)
    assert word(cpu, record) & 63 == 3 and word(cpu, record + 4) == endpoint
    senders = queued(cpu, server, tasks, (1, 127, 190))
    assert senders[request] == task
    return dict(event="RTC worker queued before idle", task=task, request=request, service="I2CService",
                endpoint=endpoint, server=server, depth=len(senders), handle=handle)
