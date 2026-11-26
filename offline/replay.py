"""Fit candidate publication periods to captured fan edges and replay ordinary PWM."""

import csv
import json
import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from itertools import groupby
from operator import itemgetter
from pathlib import Path
from typing import Iterator

from fan_hold import FanHold


EVIDENCE = Path(__file__).resolve().parents[1] / "evidence"
Sample = tuple[float, int]
Interval = tuple[float, float]


@dataclass(frozen=True)
class Edge:
    """The command changed somewhere between the last old and first new readings."""

    left: float
    right: float
    pwm: int


def traces(fans: tuple[int, ...] = (4, 5, 6)) -> Iterator[tuple[str, int, list[Sample]]]:
    """Yield independently timestamped fan traces split at workload boundaries."""
    with (EVIDENCE / "passive-fan-pwm-1s.csv").open() as stream:
        passive = list(csv.DictReader(stream))
    for fan in fans:
        yield "passive", fan, [
            (float(row[f"fan{fan}_s"]), int(row[f"fan{fan}_pwm"])) for row in passive
        ]
    for name, filename in (
        ("cuda", "m40-stock-cuda-run.ndjson"),
        ("qwen", "m40-stock-qwen-fp16.ndjson"),
    ):
        groups: dict[tuple[str, int], list[Sample]] = defaultdict(list)
        with (EVIDENCE / filename).open() as stream:
            for line in stream:
                record = json.loads(line)
                if record["kind"] == "sample":
                    for fan in fans:
                        pwm, time = record["fan_pwm_sec"][fan - 1]
                        groups[record["phase"], fan].append((time, pwm))
        for (phase, fan), samples in groups.items():
            yield f"{name}/{phase}", fan, samples


def changes(samples: list[Sample]) -> list[Edge]:
    """Bracket visible transitions without interpreting repeated reads as passes."""
    return [
        Edge(left, right, new)
        for (left, old), (right, new) in zip(samples, samples[1:])
        if old != new
    ]


def phase_intervals(edges: list[Edge], period: float, slack: float = 0) -> list[Interval]:
    """Intersect the possible phases of a constant grid with every edge bracket."""
    if not edges:
        return []
    intervals = [(edges[0].left - slack, edges[0].right + slack)]
    for edge in edges[1:]:
        lower, upper = edge.left - slack, edge.right + slack
        compatible = []
        for left, right in intervals:
            first = math.ceil((lower - right) / period)
            last = math.floor((upper - left) / period)
            for cycle in range(first, last + 1):
                compatible.append((max(left, lower - cycle * period),
                                   min(right, upper - cycle * period)))
        intervals = compatible
        if not intervals:
            break
    return intervals


def fitted_ranges(channel_edges: list[list[Edge]], slack: float) -> list[Interval]:
    """Find a common period allowing each channel its own acquisition phase."""
    bands: list[tuple[int, int]] = []
    for ms in range(4500, 6501):
        if all(phase_intervals(edges, ms / 1000, slack) for edges in channel_edges):
            if bands and bands[-1][1] == ms - 1:
                bands[-1] = (bands[-1][0], ms)
            else:
                bands.append((ms, ms))
    return [(left / 1000, right / 1000) for left, right in bands]


@dataclass(frozen=True)
class Replay:
    """Predicted transitions, time-weighted duty change and worst cooling deficit."""

    transitions: int
    extra_duty_pp: float
    max_deficit: int


def replay(samples: list[Sample], fan: int, period: float, seconds: float,
           *, update: Callable[[int, float, int], int] | None = None) -> Replay | None:
    """Replay a compatible pass grid, assuming no hidden command reversals.

    The widest compatible phase interval supplies the representative midpoint.
    Sparse traces with multiple possible ticks inside one edge are ambiguous.
    """
    edges = changes(samples)
    intervals = phase_intervals(edges, period)
    if not intervals:
        return None
    left, right = max(intervals, key=lambda pair: pair[1] - pair[0])
    phase = (left + right) / 2
    commands = {}
    for edge in edges:
        first = math.ceil((edge.left - phase) / period - 1e-10)
        last = math.floor((edge.right - phase) / period + 1e-10)
        if first != last or first in commands:
            return None
        commands[first] = edge.pwm
    start, demand = samples[0]
    end = samples[-1][0]
    if update is None:
        update = FanHold(seconds).update
    output = update(fan, start, demand)
    previous = start
    transitions = deficit = 0
    area = 0.0
    for cycle in range(math.floor((start - phase) / period) + 1,
                       math.floor((end - phase) / period) + 1):
        now = phase + cycle * period
        area += (output - demand) * (now - previous)
        demand = commands.get(cycle, demand)
        updated = update(fan, now, demand)
        transitions += int(updated != output)
        deficit = max(deficit, demand - updated)
        output, previous = updated, now
    area += (output - demand) * (end - previous)
    return Replay(transitions, 100 * area / (255 * (end - start)), deficit)


def main() -> None:
    """Print measured edge counts, compatible grids and conditional replay results."""
    for label, records in groupby(traces(), key=itemgetter(0)):
        channels = list(records)
        observed = [changes(samples) for _, _, samples in channels]
        if all(observed):
            for slack in (0.0, 0.25):
                print(f"{label} common fit (+/-{slack}s): {fitted_ranges(observed, slack)}")
        for (_, fan, samples), edges in zip(channels, observed):
            print(f"{label} fan {fan}, {len(samples)} reads, {len(edges)} edges")
            for period in (2.71, 5.42, 5.36):
                count = replay(samples, fan, period, 0)
                timed = replay(samples, fan, period, 5)
                if count is not None:
                    print(f"  T={period:.2f}s, next pass {count}, five seconds {timed}")


if __name__ == "__main__":
    main()
