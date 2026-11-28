"""Score stock two-zone fan dispatch against archived workload observations."""

import argparse
import json
from collections import Counter
from datetime import datetime
from hashlib import sha256
from io import StringIO
from pathlib import Path

from health_lifecycle import Trace, workers
from scan_history import run_scans
from stock_tail import IMAGE_HASH


def compare_workload(image: bytes, capture: Path) -> dict:
    """Replay each sampled PCI pair chronologically, then score withheld PWM values."""
    records = [json.loads(line) for line in capture.read_text().splitlines()]
    samples = [row for row in records if row["kind"] == "sample"]
    readings = [(datetime.fromisoformat(row["time"]), (row["bmc"]["pci3"][0], row["bmc"]["pci6"][0]))
                for row in samples]
    if not readings or any(not (20 <= pci3 <= 37 and 30 <= pci6 <= 35) for _, (pci3, pci6) in readings):
        raise ValueError("workload includes temperatures outside the supplied curve pieces")
    if any(first[0] >= second[0] for first, second in zip(readings, readings[1:])):
        raise ValueError("workload timestamps must increase")
    trace = Trace(StringIO(), set(), 200000 * len(readings))
    result = workers(image, trace, False, readings=readings)
    errors: dict[str, list[Counter[int]]] = {}
    previous_observed: list[int] = []
    previous_predicted: list[int] = []
    observed_changes = [0] * 6
    predicted_changes = [0] * 6
    aligned_changes = [0] * 6
    pair_errors: dict[str, list[Counter[int]]] = {}
    previous_pair: tuple[int, int] | None = None
    consecutive = 0
    max_skew = 0.0
    for row, output in zip(samples, result["passes"], strict=True):
        pair = (row["bmc"]["pci3"][0], row["bmc"]["pci6"][0])
        consecutive = consecutive + 1 if pair == previous_pair else 1
        if previous_pair is None:
            bucket = "first_sample"
        elif consecutive == 1:
            bucket = "changed_pair"
        elif consecutive == 2:
            bucket = "first_repeat"
        else:
            bucket = "second_or_later_repeat"
        previous_pair = pair
        if bucket not in pair_errors:
            pair_errors[bucket] = [Counter() for _ in range(6)]
        phase = row["phase"]
        if phase not in errors:
            errors[phase] = [Counter() for _ in range(6)]
        observed = [duty for duty, _ in row["fan_pwm_sec"]]
        predicted = [duty for _, duty in output["writes"]]
        for fan, counter in enumerate(errors[phase]):
            counter[observed[fan] - predicted[fan]] += 1
            pair_errors[bucket][fan][observed[fan] - predicted[fan]] += 1
            if previous_observed:
                actual = observed[fan] - previous_observed[fan]
                simulated = predicted[fan] - previous_predicted[fan]
                observed_changes[fan] += int(actual != 0)
                predicted_changes[fan] += int(simulated != 0)
                aligned_changes[fan] += int(actual * simulated > 0)
        previous_observed, previous_predicted = observed, predicted
        times = [row["bmc"][zone][1] for zone in ("pci3", "pci6")]
        times.extend(stamp for _, stamp in row["fan_pwm_sec"])
        max_skew = max(max_skew, max(times) - min(times))
    return dict(source=capture.name, sha256=sha256(capture.read_bytes()).hexdigest(), samples=len(samples),
                instruction_events=trace.count, observed_minus_command=errors,
                observed_minus_command_by_pair_history=pair_errors,
                observed_changes=observed_changes, predicted_changes=predicted_changes,
                aligned_direction_changes=aligned_changes, max_sample_span_seconds=round(max_skew, 3))


def main() -> None:
    """Emit per-phase, per-fan signed error counts for both recorded GPU workloads."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    image = args.elf.read_bytes()
    if not __debug__ or sha256(image).hexdigest() != IMAGE_HASH:
        parser.error("requires assertions and the archived stock application ELF")
    for sequence in ((1,) * 119 + (0, 1), (1,) * 118 + (0, 1, 1)):
        run_scans(image, sequence, retain_scans=False)
    evidence = Path(__file__).resolve().parents[2] / "evidence"
    reports = [compare_workload(image, evidence / name) for name in
               ("m40-stock-cuda-run.ndjson", "m40-stock-qwen-fp16.ndjson")]
    print(json.dumps(reports, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
