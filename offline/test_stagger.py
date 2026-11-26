"""Check the spacing model at captured plateaus and across the full PWM range."""

import unittest

from fan_hold import FanHold
from stagger import PROFILES, minimum_gap, stagger_pwm


class StaggerTests(unittest.TestCase):
    """Verify command spacing and cooling precedence."""

    def test_passive_plateaus(self) -> None:
        """Spreading the rear trio alone leaves the other matched pair intact."""
        for rear in (86, 93):
            inputs = (42, 82, 82, rear, rear, rear)
            for profile, expected in (("fans 4-6", 0), ("fans 2-6", 5)):
                outputs = tuple(stagger_pwm(d, o) for d, o in zip(inputs, PROFILES[profile]))
                self.assertEqual(minimum_gap(outputs), expected)
                self.assertEqual(minimum_gap(outputs[3:]), 5)

    def test_taper_and_cooling(self) -> None:
        """Every positive step remains monotone through the taper and covers demand."""
        for offsets in PROFILES.values():
            for offset in offsets:
                previous = 0
                for demand in range(1, 256):
                    value = stagger_pwm(demand, offset)
                    self.assertGreaterEqual(value, max(demand, previous))
                    if demand >= 2:
                        self.assertLessEqual(value - previous, 1)
                    if demand >= 127:
                        self.assertEqual(value, demand)
                    previous = value

    def test_authoritative_commands(self) -> None:
        """An exceptional command or stopped fan retains the exact stock output."""
        for demand in range(256):
            self.assertEqual(stagger_pwm(demand, 16, is_normal=False), demand)
        self.assertEqual(stagger_pwm(0, 16), 0)

    def test_stagger_after_hold(self) -> None:
        """A transient dip stays suppressed and a later large rise reaches the output."""
        hold = FanHold(5)
        demands = (86, 93, 86, 93, 86, 86, 140)
        outputs = [stagger_pwm(hold.update(6, t, d), 10)
                   for t, d in zip((0, 5, 10, 13, 18, 24, 25), demands)]
        self.assertEqual(outputs, [96, 103, 103, 103, 103, 96, 140])
