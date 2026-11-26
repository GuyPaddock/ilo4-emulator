"""Exercise the standalone C policy using a host compiler and synthetic passes."""

import itertools
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from fan_hold import FanHold


@unittest.skipUnless(shutil.which("cc"), "standalone C qualification requires cc")
class CompiledHoldTests(unittest.TestCase):
    """Compare issued logical commands, invalidations, and disabled behavior."""

    runner: Path

    @classmethod
    def setUpClass(cls) -> None:
        """Build the test adapter outside the source tree."""
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.runner = Path(directory.name) / "policy_runner"
        source = Path(__file__).parent / "qualification" / "policy_runner.c"
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2",
                        str(source), "-o", str(cls.runner)], check=True)

    def run_events(self, events: list[str]) -> list[str]:
        """Return the adapter's observable result for each input event."""
        result = subprocess.run([self.runner], input="\n".join(events) + "\n",
                                text=True, capture_output=True, check=True)
        return result.stdout.splitlines()

    def test_differential_and_rises(self) -> None:
        """All 3,125 five-request histories agree with the oracle and cover each rise."""
        events = []
        expected = []
        for sequence in itertools.product((0, 80, 85, 93, 255), repeat=5):
            events.extend(["R 0 0 0", "C 0 5000 0"])
            expected.extend(["reset", "ok"])
            oracle = FanHold(5)
            previous_request = previous_output = sequence[0]
            for tick, request in zip((0, 1000, 3000, 6000, 11000), sequence):
                output = oracle.update(6, tick / 1000, request)
                self.assertGreaterEqual(output, request)
                if request > previous_request:
                    self.assertGreaterEqual(output, previous_output)
                events.append(f"N 6 {tick} {request}")
                expected.append(str(output))
                previous_request, previous_output = request, output
        self.assertEqual(self.run_events(events), expected)

    def test_timer_wrap_and_boundaries(self) -> None:
        """Confirm a sustained decrease on the first eligible tick at or past expiry."""
        for elapsed, expected in ((4999, "93"), (5000, "86"), (5001, "86")):
            start = 2**32 - 100
            events = ["C 0 5000 0", f"N 4 {start - 10} 93", f"N 4 {start} 86",
                      f"N 4 {(start + elapsed) % 2**32} 86"]
            self.assertEqual(self.run_events(events), ["ok", "93", "93", expected])

    def test_skipped_or_failed_dispatch(self) -> None:
        """A skip emits nothing; a failed attempt cannot seed the next ordinary pass."""
        for event, result in (("S", "-"), ("F", "110")):
            events = ["C 0 5000 0", "N 4 0 93", "N 4 1 86", "N 5 1 100",
                      f"{event} 4 2 110", "N 4 3 80", "N 5 3 80"]
            self.assertEqual(self.run_events(events), ["ok", "93", "93", "100",
                                                       result, "80", "100"])

    def test_exceptional_entry_and_reentry(self) -> None:
        """A sequence of authoritative fault/manual outputs wins until normal re-entry."""
        events = ["C 0 5000 0", "N 6 0 93", "N 6 1 86", "E 6 2 255",
                  "E 6 3 255", "E 6 4 0", "E 6 5 45", "N 6 6 82"]
        self.assertEqual(self.run_events(events), ["ok","93","93","255","255","0","45","82"])

    def test_reset_and_configuration(self) -> None:
        """A reboot disables the hold; rejection preserves a window and a change clears it."""
        events = ["C 0 5000 0", "N 4 0 93", "N 4 1000 86", "C 0 5001 0",
                  "N 4 5999 86", "C 0 1 0", "N 4 6000 82", "N 4 6001 70",
                  "N 4 6002 70", "R 0 0 0", "N 4 0 93", "N 4 1 80",
                  "C 0 5000 0", "N 1 2 93", "N 1 3 80", "C 0 0 0",
                  "N 4 4 93", "N 4 5 80"]
        self.assertEqual(self.run_events(events), ["ok","93","93","invalid","93","ok","82",
                         "82","70","reset","93","80","ok","93","80","ok","93","80"])
