"""Synthetic negative controls for the scheduled HEALTH queue observer."""

import unittest

from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1

import check_provider_syslog
from health_service_queue import HealthQueue, HEALTH


class QueueObserver(unittest.TestCase):

    def setUp(self) -> None:
        fixture = check_provider_syslog.WorkerQueueTests()
        fixture.setUp()
        self.cpu, self.guest, self.events = fixture.cpu, fixture.guest, fixture.events
        self.ns, self.slots, self.prefix = fixture.ns, fixture.slots, fixture.prefix
        self.table, self.storage, self.put = fixture.table, fixture.storage, fixture.put
        self.cpu.mem_map(HEALTH.task, 4096)
        self.cpu.mem_map(0x203B5000, 4096)
        self.put(0x203B5B4C, HEALTH.task)
        self.put(HEALTH.task + 0x78, self.ns)
        self.view = self.slots + 64
        ref = self.slots + 256
        self.put(self.ns + 0x38, 5, self.slots, 5, 0)
        self.put(ref, 5 << 6 | 1)
        self.put(ref + 16, self.ns)
        self.put(ref + 32, self.view, ref, ref)
        self.put(self.view + 4, ref)
        self.put(self.view + 24, 0xF000, 0xFFFF)
        self.guest.mem_map(self.prefix + 0xF000, 4096)
        self.observer = HealthQueue(self.cpu, self.guest, self.prefix, self.events, HEALTH)

    def bind(self) -> None:
        self.observer.before_map(1, 5, 0x10000, 0x20000)
        self.put(self.table + 60, self.storage | 0xFF2)
        self.put(self.slots + 52, self.view)
        self.put(self.view + 48, self.slots)
        self.put(self.view + 60, 1)
        self.guest.reg_write(UC_ARM_REG_R0, 0xF010)
        self.guest.reg_write(UC_ARM_REG_R1, 2080)
        self.observer.visit(self.guest, 0x1883C48, 4, None)

    def finish(self, skip: int = -1) -> None:
        for offset in range(16, 2096, 4):
            if offset != skip:
                self.observer.store(self.guest, 0, self.prefix + 0xF000 + offset, 4, 0, None)
        self.observer.visit(self.guest, 0x1883C4C, 4, None)

    def test_complete_clear(self) -> None:
        self.bind()
        self.finish()
        self.assertEqual(self.events[-1]["event"], "service queue cleared")
        self.assertEqual(self.events[-1]["stores"], 520)

    def test_missing_store_on_zero_page(self) -> None:
        self.bind()
        with self.assertRaises(AssertionError):
            self.finish(skip=2092)

    def test_changed_guard_in_both_views(self) -> None:
        self.bind()
        self.put(self.storage + 2096, 1)
        self.guest.mem_write(self.prefix + 0xF830, b"\x01")
        with self.assertRaises(AssertionError):
            self.finish()

    def test_unrelated_translation_changed(self) -> None:
        self.bind()
        self.put(self.table + 64, self.storage | 0xFF2)
        with self.assertRaises(AssertionError):
            self.finish()

    def test_failed_allocation(self) -> None:
        self.events[0]["status"] = 1
        with self.assertRaises(AssertionError):
            self.bind()

    def test_wrong_owner(self) -> None:
        self.put(self.view + 20, self.ns + 64)
        with self.assertRaises(AssertionError):
            self.bind()

    def test_task_switch_during_clear(self) -> None:
        self.bind()
        self.put(0x203B5B4C, HEALTH.task + 4096)
        with self.assertRaises(AssertionError):
            self.finish()


if __name__ == "__main__":
    assert __debug__
    unittest.main()
