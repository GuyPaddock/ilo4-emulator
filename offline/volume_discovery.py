"""Observe the simulated service directory during populated fan discovery."""

import os
import struct

from unicorn import Uc

from provider_clients import owner, queued
from retry_lookup import word
from root_timer import q32

NAMES = ("GpioService", "I2CService", "iLOEvents", "iLOService", "hostService", "pwrmgr_api")


def sample(cpu: Uc, stage: str) -> dict:
    """Read exact registered names and their endpoint links without invoking a lookup.

    Args:
        cpu: Simulated kernel context.
        stage: Poll boundary or end of the observation window.

    Returns:
        Directory matches and the time of the snapshot.
    """
    address = word(cpu, 0x20009C00)
    table = bytes(cpu.mem_read(address, 102400))
    services = {}
    for name in NAMES:
        key = name.encode("ascii") + bytes(1)
        slots = [i for i in range(0, len(table), 100) if table.startswith(key, i)]
        if not slots:
            services[name] = None
            continue
        assert len(slots) == 1
        offset = slots[0]
        record = struct.unpack_from("<I", table, offset + 88)[0]
        endpoint = word(cpu, record + 4)
        services[name] = dict(slot=offset // 100, record=record, kind=word(cpu, record),
                              endpoint=endpoint, peer=word(cpu, endpoint + 16))
    return dict(event="fan discovery directory", stage=stage, address=address,
                now=q32(cpu, 0x200EF3DC), services=services)


def indexed_input() -> bool:
    """Select only the simulated GPIO response after the backlog is witnessed."""
    mode = os.environ.get("REPLAY_VOLUME_GPIO", "zero")
    assert mode in ("zero", "indexed")
    return mode == "indexed"


def backlog(cpu: Uc, tasks: dict[int, int], endpoint: int, server: int, request: int, rx: int) -> dict:
    """Separate queued BLACKBOX and messaging requests from the active VRD pair.

    Args:
        cpu: Kernel context when BLACKBOX blocks.
        tasks: Task partitions.
        endpoint: Resolved GpioService reference target.
        server: Peer observed during interface initialization.
        request: Sender's kernel request.
        rx: GPIO receive record.

    Returns:
        Both queued clients and the active pair at the same instant.
    """
    assert word(cpu, endpoint + 16) == server and word(cpu, server + 16) == endpoint
    pending = queued(cpu, server, tasks, (1, 127, 190))
    assert len(pending) == 2 and pending[request] == 0x24BFE000
    assert set(pending.values()) == {0x240A0000, 0x24BFE000}
    tx = word(cpu, rx + 40)
    assert tx not in pending and word(cpu, tx + 40) == rx
    assert owner(cpu, tx) == 0x22601000 and owner(cpu, rx) == 0x23240000
    assert word(cpu, 0x22601000 + 0x124) == tx
    clients = sorted([tasks[task], task, node] for node, task in pending.items())
    return dict(event="BLACKBOX queued behind VRD", task=pending[request], request=request,
                endpoint=endpoint, server=server, tx=tx, rx=rx, clients=clients)
