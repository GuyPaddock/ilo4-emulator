"""Fork at the next scheduled GPIO retry. The two samples differ only in the index byte."""

import json
import os
import sys
import threading

from health_interface import Interface
from provider_clients import queued
from retry_lookup import word
from smif_transfer import compare_pages
from unicorn import Uc


def fork_inputs(cpu: Uc, worker: int, events: list[dict], interface: Interface) -> bool:
    assert not hasattr(interface, "tags") and threading.active_count() == 1
    pair = interface.pair = events[interface.queue_end - 1]
    assert pair["event"] == "GPIO waiting with paired VRD request" and pair["worker"] == worker
    assert word(cpu, pair["tx"] + 40) == pair["rx"] and word(cpu, pair["rx"] + 40) == pair["tx"]
    assert word(cpu, pair["server"] + 12) & ~63 == pair["head"]
    interface.brownout, = [r["task"] for r in pair["members"] if r["request"] == pair["head"] and r["partition"] == 20]
    assert events[-1]["event"] == "idle clock delivery"
    compare_pages(cpu, interface.snapshot)
    sys.stdout.flush()
    pid = os.fork()
    if not pid:
        return False
    assert os.waitpid(pid, 0) == (pid, 0)
    return True


def report(cpu: Uc, tasks: dict[int, int], events: list[dict], turn: list[dict], interface: Interface) -> None:
    pair = interface.pair
    tree = queued(cpu, interface.server, tasks, (1, 127, 190))
    old = {r["request"]: r["task"] for r in pair["members"]}
    if interface.tags:
        assert old.pop(pair["head"]) == interface.brownout
        assert word(cpu, pair["tx"] + 40) == word(cpu, pair["rx"] + 40) == 0
        assert word(cpu, pair["head"] + 40) == 0
        assert word(cpu, pair["client"] + 0x158) == 0
    else:
        assert word(cpu, pair["tx"] + 40) == pair["rx"] and word(cpu, pair["rx"] + 40) == pair["tx"]
    assert tree == old and tree[word(cpu, interface.parent + 0x124)] == interface.parent
    compare_pages(cpu, interface.snapshot)
    index = len(events) - len(turn)
    trace = dict(wake=events[index - 1], tags=interface.tags, turn=turn, pending=sorted(tree))
    print("GPIO_INDEX", json.dumps(trace), flush=True)
    if not interface.tags:
        os._exit(0)
    print("GPIO_QUEUE", json.dumps(events[interface.queue_start:interface.queue_end]), flush=True)
