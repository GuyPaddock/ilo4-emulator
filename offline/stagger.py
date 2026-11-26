"""Compare fixed per-fan offsets using archived PWM sweeps."""

from itertools import groupby, pairwise
from operator import itemgetter
from statistics import mean

from replay import traces


FANS = (1, 2, 3, 4, 5, 6)
PROFILES = {
    "stock": (0, 0, 0, 0, 0, 0),
    "fans 4-6": (0, 0, 0, 0, 5, 10),
    "fans 2-6": (0, 0, 5, 6, 11, 16),
}


def stagger_pwm(demand: int, offset: int, is_normal: bool = True) -> int:
    """Add a normal-mode offset, tapering linearly over demands 102 to 127."""
    if demand == 0 or not is_normal:
        return demand
    remaining = max(0, min(25, 127 - demand))
    return demand + (offset * remaining + 12) // 25


def minimum_gap(sweep: tuple[int, ...]) -> int:
    """Measure the smallest raw PWM separation of any two fans in a sweep."""
    return min(b - a for a, b in pairwise(sorted(sweep)))


def main() -> None:
    """Report sample-weighted full-array spacing and cost per workload phase."""
    for label, channels in groupby(traces(FANS), key=itemgetter(0)):
        by_fan = {fan: [pwm for _, pwm in samples] for _, fan, samples in channels}
        sweeps = list(zip(*(by_fan[fan] for fan in FANS), strict=True))
        for name, offsets in PROFILES.items():
            outputs = [tuple(stagger_pwm(d, offset) for d, offset in zip(row, offsets))
                       for row in sweeps]
            separated = sum(minimum_gap(row) >= 5 for row in outputs)
            rear_separated = sum(minimum_gap(row[3:]) >= 5 for row in outputs)
            extra = mean(sum(out) - sum(raw) for raw, out in zip(sweeps, outputs))
            print(f"{label:22} {name:9} all={separated}/{len(outputs)} "
                  f"rear={rear_separated}/{len(outputs)} "
                  f"six-fan mean duty increase={100 * extra / (255 * 6):.2f} pp")


if __name__ == "__main__":
    main()
