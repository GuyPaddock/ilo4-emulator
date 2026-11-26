"""Bound the timing of observed PWM dips using each fan's own read timestamps."""

from bisect import bisect_right
from dataclasses import dataclass

from replay import Sample, changes, traces


@dataclass(frozen=True)
class Dip:
    """A return to the previous PWM level with one eligible downward step between.

    Attributes:
        high: PWM count before and after the dip.
        low: PWM count inside the dip.
        minimum_ms: Shortest duration consistent with the two edge brackets.
        maximum_ms: Longest duration consistent with the two edge brackets.
    """

    high: int
    low: int
    minimum_ms: int
    maximum_ms: int

    def must_suppress(self, gap_ms: int, uncertainty_ms: int) -> bool:
        """Check whether there is time to issue the decrease and then its rebound.

        Args:
            gap_ms: Assumed minimum spacing between same-channel issues.
            uncertainty_ms: Allowed timestamp error per edge endpoint.

        Returns:
            True when an ordinary seeded hold cannot expire on an intervening issue.
        """
        if gap_ms < 1000 or uncertainty_ms < 0:
            raise ValueError("requires at least 1 s between issues and nonnegative timestamp error")
        # At this spacing the sixth low issue cannot precede the time deadline.
        return self.maximum_ms + 2 * uncertainty_ms < 5000 + gap_ms


def bracket_dips(samples: list[Sample]) -> list[Dip]:
    """Measure complete, isolated drops of one to eight counts.

    Args:
        samples: Chronological host readings with millisecond or coarser timestamps.

    Returns:
        Only high-low-high returns observed on this channel, in chronological order.
    """
    edges = changes(samples)
    high = samples[0][1]
    result = []
    for down, rebound in zip(edges, edges[1:]):
        if 0 < high - down.pwm <= 8 and down.pwm > 0 and rebound.pwm == high:
            result.append(Dip(high, down.pwm, round(rebound.left * 1000) - round(down.right * 1000),
                              round(rebound.right * 1000) - round(down.left * 1000)))
        high = down.pwm
    return result


def workload_schedule(channels: list[list[Sample]], *, at_expiry: bool) -> list[tuple[int, int]]:
    """Construct a schedule consistent with every rear-channel read in a workload.

    Args:
        channels: Three synchronized demand series with individually timed reads.
        at_expiry: Place the silent pass in the final dip at five seconds, or halfway.

    Returns:
        An ordinary issue schedule in integer milliseconds and raw PWM counts.
    """
    common = []
    for edges in zip(*(changes(samples) for samples in channels), strict=True):
        assert len({edge.pwm for edge in edges}) == 1
        first = max(round(edge.left * 1000) for edge in edges) + 1
        last = min(round(edge.right * 1000) for edge in edges)
        assert first <= last
        common.append((first, last, edges[0].pwm))
    start = min(round(samples[0][0] * 1000) for samples in channels)
    end = max(round(samples[-1][0] * 1000) for samples in channels)
    schedule = [(start, channels[0][0][1])]
    # Fix all visible edges across both witnesses, widening the final dip only
    # within the observed common brackets. Only one unchanged pass will move.
    anchors = [((left + right) // 2, duty) for left, right, duty in common[:-2]]
    anchors.extend([(common[-2][0], common[-2][2]), (common[-1][1], common[-1][2])])
    assert anchors[-3][1] == anchors[-1][1] > anchors[-2][1]
    for index, (tick, duty) in enumerate([*anchors, (end, anchors[-1][1])]):
        previous, level = schedule[-1]
        width = tick - previous
        if index == len(anchors) and width < 2000:
            break  # Capture ends before another ordinary pass is needed.
        if index == len(anchors) - 1:
            assert 7000 <= width < 10000
            schedule.append((previous + (5000 if at_expiry else width // 2), level))
        else:
            parts = (width + 5999) // 6000
            for step in range(1, parts):
                schedule.append((previous + width * step // parts, level))
        schedule.append((tick, duty))
    assert all(2000 <= b - a <= 6000 for (a, _), (b, _) in zip(schedule, schedule[1:]))
    ticks = [tick for tick, _ in schedule]
    for samples in channels:
        for time, duty in samples:
            assert schedule[bisect_right(ticks, round(time * 1000)) - 1][1] == duty
    return schedule


def main() -> None:
    """Print conditional bounds independently for each rear fan and workload."""
    for name, fan, samples in traces():
        dips = bracket_dips(samples)
        if name == "passive":
            bounds = [(dip.minimum_ms, dip.maximum_ms) for dip in dips]
            print(f"passive fan {fan} dip intervals (ms): {bounds}")
        counts = [sum(dip.must_suppress(2000, slack) for dip in dips) for slack in (0, 50, 250)]
        print(f"{name} fan {fan}: {len(dips)} returns; forced suppressions with 0/50/250 ms slack: {counts}")


if __name__ == "__main__":
    main()
