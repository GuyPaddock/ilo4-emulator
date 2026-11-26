"""Check ordinary cooling transitions, protective precedence and captured traces."""

import itertools
import unittest

from fan_hold import FanHold
from replay import changes, phase_intervals, replay, traces


class HoldTests(unittest.TestCase):
    """Model expectations concern emitted PWM for each physical fan and pass."""

    def test_rising_request_at_expiry(self) -> None:
        """A rebound below the original pending level still restarts the timer."""
        model = FanHold(5)
        passes = [(0, 100), (1, 90), (3, 80), (6, 85), (10, 85), (11, 85)]
        self.assertEqual([model.update(4, t, d) for t, d in passes],
                         [100, 100, 100, 100, 100, 85])

    def test_pulse_and_sustained_fall(self) -> None:
        """A one-pass dip vanishes and a sustained lower level returns in full."""
        model = FanHold()
        demand = [86, 93, 86, 93, 86, 86]
        self.assertEqual([model.update(4, t, d) for t, d in enumerate(demand)],
                         [86, 93, 93, 93, 93, 86])

    def test_partial_rebound_and_further_decrease(self) -> None:
        """Cancel the stale deeper drop and confirm each further drop separately."""
        model = FanHold()
        demands = [100, 80, 90, 75, 70, 70]
        self.assertEqual([model.update(4, t, d) for t, d in enumerate(demands)],
                         [100, 100, 100, 90, 75, 70])

    def test_elapsed_time(self) -> None:
        """Irregular pass spacing never releases early, even at a partial rebound."""
        model = FanHold(5)
        timeline = [(0, 93), (2, 80), (6.99, 86), (10, 86), (11.98, 86),
                    (11.99, 86), (12, 110)]
        self.assertEqual([model.update(5, t, d) for t, d in timeline],
                         [93, 93, 93, 93, 93, 86, 110])

    def test_exceptional_modes_and_reentry(self) -> None:
        """Native emergency and service outputs win and re-entry seeds fresh demand."""
        for seconds, override in itertools.product((0, 5), (0, 35, 255)):
            with self.subTest(seconds=seconds, override=override):
                model = FanHold(seconds)
                model.update(4, 0, 93)
                model.update(4, 2, 86)
                self.assertEqual(model.update(4, 3, override, normal=False), override)
                self.assertEqual(model.update(4, 4, 79), 79)

    def test_channel_isolation(self) -> None:
        """Fans 4–6 confirm independently while fans 1–3 pass through."""
        model = FanHold()
        for fan in range(1, 7):
            model.update(fan, 0, 93)
        for fan in (1, 2, 3):
            self.assertEqual(model.update(fan, 1, 86), 86)
        self.assertEqual(model.update(4, 1, 86), 93)
        self.assertEqual(model.update(5, 2, 86), 93)
        self.assertEqual(model.update(6, 3, 110), 110)
        self.assertEqual(model.update(4, 4, 86), 86)

    def test_timer_only_at_pass_boundary(self) -> None:
        """A pass just short of five seconds leaves the release for the following pass."""
        model = FanHold(5)
        times = (0, 4.99, 9.98, 14.97)
        demands = (93, 86, 86, 86)
        self.assertEqual([model.update(4, t, d) for t, d in zip(times, demands)],
                         [93, 93, 93, 86])

    def test_normal_output_bounds(self) -> None:
        """Every modeled normal output covers stock demand and any new peak immediately."""
        for policy in (0, 5):
            for sequence in itertools.product((0, 35, 86, 93, 255), repeat=5):
                model = FanHold(policy)
                previous = sequence[0]
                previous_demand = sequence[0]
                for time, demand in zip((0, 1, 3, 6, 14), sequence):
                    output = model.update(6, time, demand)
                    self.assertGreaterEqual(output, demand)
                    self.assertLessEqual(output, max(demand, previous))
                    if demand > previous_demand:
                        self.assertEqual(output, max(previous, demand))
                    previous_demand = demand
                    previous = output

    def test_captured_replays(self) -> None:
        """Both cadence hypotheses fit the passive events and give distinct pulse counts."""
        for label, fan, samples in traces():
            if label not in ("passive", "cuda/load", "qwen/inference"):
                continue
            for period, seconds in itertools.product((2.71, 5.42), (0, 5)):
                with self.subTest(label=label, fan=fan, period=period, seconds=seconds):
                    result = replay(samples, fan, period, seconds)
                    if label == "cuda/load" and period == 5.42:
                        if fan == 4:
                            self.assertIsNone(result)
                        continue
                    self.assertIsNotNone(result)
                    assert result is not None
                    self.assertEqual(result.max_deficit, 0)
                    self.assertGreaterEqual(result.extra_duty_pp, 0)
                    if label == "passive":
                        self.assertEqual(len(changes(samples)), 9)
                        expected = 9 if period == 2.71 and seconds == 0 else 3
                        self.assertEqual(result.transitions, expected)
                    elif label == "qwen/inference":
                        self.assertEqual(result.transitions, 3 if period == 2.71 and seconds == 0 else 1)
                    else:
                        self.assertEqual(result.transitions, 7 if seconds == 0 else 5)

    def test_constant_readings(self) -> None:
        """Repeated polls of one level supply no evidence of a pass or its phase."""
        samples = [(t, 86) for t in range(20)]
        self.assertFalse(changes(samples))
        self.assertFalse(phase_intervals(changes(samples), 5.42))

    def test_sgemm_common_period(self) -> None:
        """The slower compatible SGEMM grid preserves demand on all three channels."""
        tested = []
        for label, fan, samples in traces():
            if label == "cuda/load":
                tested.append(fan)
                self.assertEqual(max(value for _, value in samples), 110)
                for seconds in (0, 5):
                    result = replay(samples, fan, 5.36, seconds)
                    self.assertIsNotNone(result)
                    assert result is not None
                    self.assertEqual((result.transitions, result.max_deficit), (5, 0))
        self.assertEqual(tested, [4, 5, 6])


if __name__ == "__main__":
    unittest.main()
