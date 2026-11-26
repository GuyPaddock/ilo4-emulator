"""Check what the spacing of two observable PWM edges can establish."""

import unittest

from dip_timing import bracket_dips


class DipTimingTests(unittest.TestCase):
    """Exercise the timing bound around release and rebound."""

    def test_timestamp_slack_removes_guarantee(self) -> None:
        """A seven-second return can admit a low issue at expiry and a later rising issue."""
        dips = bracket_dips([(0, 93), (2, 86), (5, 86), (6.950, 93)])
        self.assertEqual(len(dips), 1)
        self.assertEqual((dips[0].minimum_ms, dips[0].maximum_ms), (3000, 6950))
        self.assertTrue(dips[0].must_suppress(2000, 24))
        self.assertFalse(dips[0].must_suppress(2000, 25))

    def test_only_eligible_complete_returns_count(self) -> None:
        """A large drop, partial rebound, zero command or unfinished decrease earns no credit."""
        for demands in ((93, 84, 93), (93, 86, 92), (5, 0, 5), (93, 86, 86)):
            with self.subTest(demands=demands):
                self.assertEqual(bracket_dips(list(enumerate(demands))), [])
