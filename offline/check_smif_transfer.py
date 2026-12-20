"""Test CHIF command 2 in isolation and validate the emulator's memory comparisons."""

from pathlib import Path
import struct
import sys
import unittest

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R5, UC_ARM_REG_SP

from check_health_route import application
from check_provider_i2c import execute, mapping
from retry_lookup import word
from smif_transfer import Pages, compare_pages

REQUEST = 0xFE48C
OUTPUT = 0xFC000
LENGTH = OUTPUT + 500
SLOTS = 0x9398C
STRIDE = 76


class CommandTwo(unittest.TestCase):
    image: bytes

    @classmethod
    def setUpClass(cls) -> None:
        cls.image = application(firmware)

    def setUp(self) -> None:
        self.guest = mapping(self.image, 11)
        for reg, address in ((UC_ARM_REG_R0, REQUEST), (UC_ARM_REG_R1, OUTPUT), (UC_ARM_REG_R2, LENGTH)):
            self.guest.reg_write(reg, address)
        self.body = bytearray(3148)
        struct.pack_into("<I12x32sH", self.body, 0, 2, b"eh_intf_daemon", 16)
        self.guest.mem_write(REQUEST, bytes(self.body))
        self.guest.mem_write(OUTPUT, b"\xa5" * 392)
        for i in range(10):
            self.set_slot(i, 0xFFFF)

    def set_slot(self, index: int, value: int) -> None:
        self.guest.mem_write(SLOTS + STRIDE * index + 40, struct.pack("<H", value))

    def test_dispatch_copies_registration_fields(self) -> None:
        execute(self.guest, 0x2A244, 0x2A2C0, 600)
        self.assertEqual(word(self.guest, LENGTH), 392)
        self.assertEqual(self.guest.mem_read(OUTPUT, 392), struct.pack("<I", 2) + b"\xa5" * 388)
        temporary = self.guest.reg_read(UC_ARM_REG_R0)
        self.assertEqual(self.guest.mem_read(temporary, 76), self.body[8:84])

    def test_first_free_slot_receives_name_and_identifier(self) -> None:
        self.set_slot(0, 0)
        before = self.guest.mem_read(SLOTS, 10 * STRIDE)
        execute(self.guest, 0x2A244, 0x10674, 3000)
        self.assertEqual(self.guest.reg_read(UC_ARM_REG_R5), SLOTS + STRIDE)
        before[STRIDE+8:STRIDE+42] = self.body[16:50]
        self.assertEqual(self.guest.mem_read(SLOTS, 10 * STRIDE), before)

    def test_duplicate_after_free_slot_reaches_diagnostic(self) -> None:
        self.set_slot(5, 16)
        before = self.guest.mem_read(SLOTS, 10 * STRIDE)
        execute(self.guest, 0x2A244, 0x10630, 3000)
        label = word(self.guest, self.guest.reg_read(UC_ARM_REG_SP) + 4)
        self.assertEqual(self.guest.mem_read(label, 24), b"chif: Already registered")
        self.assertEqual(self.guest.mem_read(SLOTS, 10 * STRIDE), before)


class PhysicalPages(unittest.TestCase):
    def setUp(self) -> None:
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x200000, 0x5000)
        self.cpu.mem_map(0xA0004000, 0x4000)
        self.view = Pages((0x201000, 0x205000))
        self.bind(0x4000000, 0x204000, 0x201000)
        self.view.capture(self.cpu, 0x4000000, REQUEST, 3148)

    def bind(self, prefix: int, first: int, second: int) -> None:
        self.cpu.mem_write(0xA0004000 + (prefix >> 20)*4, struct.pack("<I", 0x200001))
        self.cpu.mem_write(0x200000 + 254*4, struct.pack("<II", first | 0xFFE, second | 0xFFE))

    def test_full_page_check_across_descending_frames(self) -> None:
        payload = bytes(i % 251 for i in range(3148))
        expected = self.view.expected(self.cpu, [(REQUEST, payload)])
        self.assertEqual(self.view.data(self.cpu, REQUEST, 3148), bytes(3148))
        self.cpu.mem_write(0x20448C, payload[:2932])
        self.cpu.mem_write(0x201000, payload[2932:])
        self.assertEqual(self.view.data(self.cpu, REQUEST, 3148), payload)
        compare_pages(self.cpu, expected)
        self.cpu.mem_write(0x2010D8, b"\xff")
        with self.assertRaises(AssertionError):
            compare_pages(self.cpu, expected)

    def test_changed_prefix_requires_identical_frames(self) -> None:
        self.bind(0x6000000, 0x204000, 0x201000)
        self.view.verify(self.cpu, 0x6000000)
        self.bind(0x6000000, 0x204000, 0x202000)
        with self.assertRaises(AssertionError):
            self.view.verify(self.cpu, 0x6000000)

    def test_alias_rejected(self) -> None:
        self.bind(0x6000000, 0x201000, 0x201000)
        with self.assertRaises(AssertionError):
            Pages(self.view.bounds).capture(self.cpu, 0x6000000, REQUEST, 3148)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    firmware = Path(sys.argv.pop())
    unittest.main()
