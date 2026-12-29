"""Check process isolation and log ownership without booting firmware."""

import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_R0

from worker_trials import check_fan_prefix, explore, trial


class WorkerTrialTests(unittest.TestCase):
    def test_failed_child_leaves_cpu_memory_and_observer_unchanged(self):
        cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        cpu.mem_map(0x1000, 4096)
        cpu.mem_write(0x1000, b"start")
        cpu.reg_write(UC_ARM_REG_R0, 17)
        events = ["pending"]

        def resume():
            print(cpu.reg_read(UC_ARM_REG_R0), bytes(cpu.mem_read(0x1000, 5)).decode(), *events, flush=True)
            cpu.mem_write(0x1000, b"trial")
            cpu.reg_write(UC_ARM_REG_R0, 44)
            events.clear()

        with TemporaryDirectory() as directory:
            for status in (1, 0):
                path = Path(directory) / f"{status}.log"
                parent = os.getpid()
                try:
                    pid = trial(path, resume)
                finally:
                    if os.getpid() != parent:
                        os._exit(status)
                self.assertGreater(pid, 0)
                self.assertEqual(path.read_text(), "17 start pending\n")
                self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 17)
                self.assertEqual(cpu.mem_read(0x1000, 5), b"start")
                self.assertEqual(events, ["pending"])
                with self.assertRaises(ChildProcessError):
                    os.waitpid(pid, os.WNOHANG)
            with self.assertRaises(FileExistsError):
                trial(path, resume)

    def test_reject_divergent_checkpoint_before_any_trial(self):
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(AssertionError, "diverged"):
                explore(None, Path(directory), [], idle_seconds=0)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_reject_divergent_second_checkpoint_before_any_trial(self):
        with gzip.open("evidence/lifecycle/network-client.ndjson.gz") as archive:
            prior = [json.loads(line) for line in archive]
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(AssertionError, "SNMP log"):
                explore(None, Path(directory), prior, snmp_rows=[], idle_seconds=0)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_fan_checkpoint_rejects_phase_changes_and_extra_rows(self):
        def load(name):
            with gzip.open(f"evidence/lifecycle/{name}.ndjson.gz") as archive:
                return [json.loads(line) for line in archive]

        launch, registration, power, sleep = (
            load(name) for name in ("power-api-trial", "power-registration-trial",
                                    "fan-power-trial", "fan-sleep-trial"))
        rows = launch + registration + power + sleep
        check_fan_prefix(rows)
        for name, changed in (
            ("power-api-trial", rows[1:]),
            ("power-registration-trial", launch + power + registration + sleep),
            ("fan-power-trial", launch + registration + load("fan-power-high") + sleep),
            ("fan-sleep-trial", rows[:-1]),
            ("Unexpected continuation", rows + rows[-1:]),
        ):
            with self.subTest(name=name), self.assertRaisesRegex(AssertionError, name):
                check_fan_prefix(changed)
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "monitor prefix"):
                explore(None, Path(directory), load("network-client"), fan_rows=rows, idle_seconds=0)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_power_checkpoint_requires_both_prefixes_and_low_board_case(self):
        def recording(name):
            with gzip.open(f"evidence/lifecycle/{name}.ndjson.gz") as archive:
                return [json.loads(line) for line in archive]

        prior = recording("network-client")
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "SNMP log prefix"):
                explore(None, Path(directory), prior, power_rows=[], idle_seconds=0)
            with self.assertRaisesRegex(AssertionError, "power wake"):
                explore(None, Path(directory), prior, snmp_rows=recording("snmp-log"),
                        power_rows=recording("power-wake-high"), idle_seconds=0)
            with self.assertRaisesRegex(ValueError, "power wake prefix"):
                explore(None, Path(directory), prior, monitor_rows=[], idle_seconds=0)
            with self.assertRaisesRegex(AssertionError, "power monitor"):
                explore(None, Path(directory), prior, snmp_rows=recording("snmp-log"),
                        power_rows=recording("power-wake"), monitor_rows=recording("power-monitor")[:-1],
                        idle_seconds=0)
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
