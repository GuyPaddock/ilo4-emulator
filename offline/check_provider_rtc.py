"""Exercise address translation, RTC access guards and differential trace checks."""

import struct
import unittest

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_PC

from check_health_route_trace import check_route
from check_provider_rtc_trace import DIRECTORY, check_continuation, read_trace
from health_route import stack_words
from provider_rtc import bind_selector


class FrameTests(unittest.TestCase):
    task = 0x10000
    prefix = 0x18000000

    def put(self, address, *words):
        self.cpu.mem_write(address, struct.pack(f"<{len(words)}I", *words))

    def setUp(self):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x10000, 0x10000)
        self.cpu.mem_map(0xa0004000, 4096)
        self.put(self.task + 0x1ec, 0x3000, 0x5000)
        self.put(0xa0004000 + (self.prefix >> 20) * 4, 0x11001)
        self.put(0x1100c, 0x19ffe, 0x14ffe)
        # A single frame straddles two virtually adjacent, physically disjoint pages.
        self.put(0x19ff8, 0x4050, 0x4008)
        self.put(0x14000, 0x7faa8, 0x7fa78)
        self.put(0x14044, 0, 0x4054, 0x6be18, 0x6be10)

    def frames(self):
        return stack_words(self.cpu, self.task, self.prefix, 0x4004)

    def test_frame_crosses_pages(self):
        self.assertEqual(self.frames(), [(0x4004, 0x4008, 0x7faa8, 0x7fa78),
                                         (0x4050, 0x4054, 0x6be18, 0x6be10)])

    def test_reject_unmapped_second_page(self):
        self.put(0x11010, 0)
        with self.assertRaises(AssertionError):
            self.frames()

    def test_reject_cycle(self):
        self.put(0x19ff8, 0x4004)
        with self.assertRaises(AssertionError):
            self.frames()

    def test_stop_at_stack_boundary(self):
        self.put(0x19ff8, 0x5000)
        self.assertEqual(len(self.frames()), 1)


class AccessTests(unittest.TestCase):
    class Observer:
        def mmio_map(self, page, length, read, user, write, other):
            self.read = read
            self.write = write

        def hook_add(self, kind, callback, **kwargs):
            self.flags = callback

        def reg_read(self, reg):
            assert reg == UC_ARM_REG_PC
            return self.pc

    def setUp(self):
        self.cpu = self.Observer()
        self.cpu.pc = 0x11704
        self.events = []
        bind_selector(self.cpu, 0x5f02000, 0x4000000, 1, self.events, 0)

    def test_reject_other_accesses(self):
        with self.assertRaises(AssertionError):
            self.cpu.read(self.cpu, 0x70, 2, None)
        with self.assertRaises(AssertionError):
            self.cpu.read(self.cpu, 0x74, 4, None)
        with self.assertRaises(AssertionError):
            self.cpu.write(self.cpu, 0x70, 4, 1, None)
        self.cpu.pc = 0x21230
        with self.assertRaises(AssertionError):
            self.cpu.read(self.cpu, 0x70, 4, None)
        self.assertEqual(self.events, [])

    def test_single_read_only(self):
        self.assertEqual(self.cpu.read(self.cpu, 0x70, 4, None), 0)
        with self.assertRaises(AssertionError):
            self.cpu.read(self.cpu, 0x70, 4, None)
        self.assertEqual(len(self.events), 1)


class ContinuationTests(unittest.TestCase):
    def test_reject_different_gate_or_saved_return(self):
        lines = (DIRECTORY / "health-fan-route.log").read_text().splitlines()
        _, attempts = check_route(lines)
        self.assertEqual(attempts, 200)
        for original, changed in (("0x15484 0x0", "0x15484 0x1"), (" 7 32", " 7 35"),
                                  ("0x15580", "0x15584"), ("0x6be18", "0x6be24")):
            with self.subTest(original=original):
                altered = [line.replace(original, changed) for line in lines]
                with self.assertRaises(AssertionError):
                    check_route(altered)

    def test_detect_corrupted_records(self):
        previous = read_trace("usb")
        for bit in (0, 1):
            rows = read_trace(f"rtc-{bit}")
            check_continuation(previous, rows, bit)
            for name, field in (("RTC worker flags", "after"), ("shared selector read", "value"),
                                ("rtc_service registration reply", "cursor"),
                                ("pending EEPROM clocks", "health_deadline"),
                                ("USB interrupt wait still linked", "request"),
                                ("native task switch", "next_task")):
                with self.subTest(bit=bit, name=name):
                    row = next(r for r in rows if r["event"] == name)
                    row[field] ^= 1
                    with self.assertRaises(AssertionError):
                        check_continuation(previous, rows, bit)
                    row[field] ^= 1


if __name__ == "__main__":
    unittest.main()
