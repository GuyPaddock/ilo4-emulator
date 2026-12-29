"""Interactive, process-local replay branches for development on a disposable tree."""

import gzip
import importlib
import json
import os
from pathlib import Path
import select
import signal
import sys
import threading
import time


def trial(path: Path, resume) -> int | None:
    """Run the continuation only in a child, leaving the calling parent at the same boundary."""
    if threading.active_count() != 1:
        raise RuntimeError("Trial replay requires a single Python thread")
    sys.stdout.flush()
    sys.stderr.flush()
    with path.open("xb") as log:
        child = os.fork()
        if not child:
            os.dup2(log.fileno(), 1)
            os.dup2(log.fileno(), 2)
            signal.alarm(180)
            resume()
            return
    started = time.monotonic()
    _, status = os.waitpid(child, 0)
    print(f"{path.name} exited {os.waitstatus_to_exitcode(status)} after {time.monotonic() - started:.2f}s",
          file=sys.stderr, flush=True)
    return child


def check_fan_prefix(rows: list[dict]) -> None:
    """Verify the continuous run up to the service child before permitting branches."""
    offset = 0
    for name, count in (("power-api-trial", 528), ("power-registration-trial", 344),
                        ("fan-power-trial", 1465), ("fan-sleep-trial", 1030)):
        with gzip.open(f"evidence/lifecycle/{name}.ndjson.gz") as archive:
            expected = [json.loads(line) for line in archive]
        if len(expected) != count or rows[offset:offset + count] != expected:
            raise AssertionError(f"Cold prefix diverged from {name} at offset {offset}")
        offset += count
    if len(rows) != offset:
        raise AssertionError("Unexpected continuation after nested HEALTH activation")


def explore(module, directory: Path, rows: list[dict], *,
            snmp_rows: list[dict] | None = None, power_rows: list[dict] | None = None,
            monitor_rows: list[dict] | None = None, fan_rows: list[dict] | None = None,
            idle_seconds=900) -> None:
    """Wait at one verified dispatch. Only the child returns to the emulator."""
    with gzip.open("evidence/lifecycle/network-client.ndjson.gz") as archive:
        if rows != [json.loads(line) for line in archive]:
            raise AssertionError("Cold prefix diverged from the network client recording")
    if snmp_rows is not None:
        with gzip.open("evidence/lifecycle/snmp-log.ndjson.gz") as archive:
            if snmp_rows != [json.loads(line) for line in archive]:
                raise AssertionError("Cold prefix diverged from the SNMP log recording")
    if power_rows is not None:
        if snmp_rows is None:
            raise ValueError("Power wake trials require the SNMP log prefix")
        with gzip.open("evidence/lifecycle/power-wake.ndjson.gz") as archive:
            if power_rows != [json.loads(line) for line in archive]:
                raise AssertionError("Cold prefix diverged from the power wake recording")
    if monitor_rows is not None:
        if power_rows is None:
            raise ValueError("Monitor trials require the power wake prefix")
        with gzip.open("evidence/lifecycle/power-monitor.ndjson.gz") as archive:
            if monitor_rows != [json.loads(line) for line in archive]:
                raise AssertionError("Cold prefix diverged from the power monitor recording")
    if fan_rows is not None:
        if monitor_rows is None:
            raise ValueError("Fan sleep trials require the power monitor prefix")
        check_fan_prefix(fan_rows)
    print(f"Exploratory worker trials in {directory}. Edit the disposable {module.__file__}.",
          file=sys.stderr, flush=True)
    for number in range(1, 101):
        print("Enter run to branch or quit to discard the checkpoint.", file=sys.stderr, flush=True)
        if not select.select([sys.stdin], [], [], idle_seconds)[0]:
            break
        command = sys.stdin.readline()
        if not command or command.strip() == "quit":
            break
        if command.strip() != "run":
            continue
        if not trial(directory / f"trial-{number}.log", lambda: importlib.reload(module)):
            return
    raise SystemExit(0)
