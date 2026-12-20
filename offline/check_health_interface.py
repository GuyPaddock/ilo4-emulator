"""Isolated stock HEALTH child prologues and negative controls for the transfer observer."""

from pathlib import Path
import struct
import sys
import unittest

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP

from check_health_route import application
from check_provider_i2c import execute, mapping
from health_interface import Child, Interface, Offered, stack_page
from smif_transfer import Pages
from retry_lookup import word


class ChildEntries(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.image = application(firmware)

    def test_servicer_first_call(self) -> None:
        guest = mapping(self.image, 8)
        top = guest.reg_read(UC_ARM_REG_SP)
        execute(guest, 0x2A480, 0xAFFFC)
        self.assertEqual(guest.reg_read(UC_ARM_REG_SP), top - 40)
        self.assertEqual(guest.reg_read(UC_ARM_REG_R1), top - 28)
        self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x2A4A0)
        self.assertEqual(word(guest, top - 12), top)

    def test_daemon_constructs_first_interval(self) -> None:
        guest = mapping(self.image, 8)
        top = guest.reg_read(UC_ARM_REG_SP)
        execute(guest, 0x2A560, 0x17A52F4)
        self.assertEqual(guest.reg_read(UC_ARM_REG_SP), top - 104)
        self.assertEqual(guest.reg_read(UC_ARM_REG_R0), 1)
        self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x2A594)
        execute(guest, 0x17A52F4, 0x17A5318)
        self.assertEqual(guest.mem_read(guest.reg_read(UC_ARM_REG_SP) + 8, 8), struct.pack("<II", 1, 0))

    def test_observer_requires_selection_and_matching_text_before_execution(self) -> None:
        guest = mapping(self.image, 8)
        top = guest.reg_read(UC_ARM_REG_SP)
        guest.mem_map(0x203B5000, 4096)
        guest.mem_map(0xA0004000, 0x6000)
        guest.mem_write(0xA0004000, struct.pack("<I", 0xA0008001))
        guest.mem_write(0xA0004040, struct.pack("<I", 0xA0009001))
        guest.mem_write(0xA0008000 + 42*4, struct.pack("<I", 0x2AAAE))
        guest.mem_write(0xA0009000 + 2*4, struct.pack("<I", 0x1002FFE))
        interface = Interface(1, (top - 4096, top))
        stack = Pages(interface.bounds)
        stack.capture(guest, 0, top - 4096, 4096)
        child = Child(111, 2, "eh_intf_servicer", 0x2A480, [top - 4096, top], stack, activated=True)
        interface.children[2] = child
        guest.reg_write(UC_ARM_REG_PC, child.entry)
        code = bytes(guest.mem_read(0x10000, 0x1B000))
        events = []
        with self.assertRaises(AssertionError):
            interface.observe(guest, guest, 2, 0, events, code)
        guest.mem_write(0x203B5B4C, struct.pack("<I", 2))
        with self.assertRaises(AssertionError):
            interface.observe(guest, guest, 2, 0, events, bytes(len(code)))
        interface.observe(guest, guest, 2, 0, events, code)
        self.assertFalse(events)
        execute(guest, child.entry, 0xB0000)
        self.assertEqual([r["event"] for r in events], [
            "HEALTH child entered", "HEALTH child stack frame", "HEALTH child first call"])


class ObjectTransfer(unittest.TestCase):
    """An inline source, one existing reference, and a new reference in a paged slot."""

    def setUp(self) -> None:
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x1000, 0x6000)
        self.cpu.mem_write(0x1038, struct.pack("<4I", 66, 0x2000, 2, 0x3000))
        self.put(0x3000, 0x4000)
        self.put(0x2000, 1 << 6 | 6)
        self.put(0x2010, 0x6000)
        self.put(0x2040, 2 << 6 | 1)
        self.put(0x2050, 0x1000)
        self.put(0x2060, 0x2000)
        self.put(0x4000, 3 << 6 | 1)
        self.put(0x4010, 0x1000)
        self.put(0x4020, 0x2000)

    def put(self, address: int, value: int) -> None:
        self.cpu.mem_write(address, struct.pack("<I", value))

    def test_direct_and_indirect_reach_same_task(self) -> None:
        for handle, kind in ((1, 6), (2, 1)):
            offered = Offered.capture(self.cpu, 0x1000, handle, kind)
            result = offered.transferred(self.cpu, 0x1000, 3)
            self.assertEqual((result["target"], result["reference"]), (0x2000, 0x4000))

    def test_copy_of_reference_must_resolve_underlying_object(self) -> None:
        offered = Offered.capture(self.cpu, 0x1000, 2, 1)
        self.put(0x4020, 0x2040)
        with self.assertRaises(AssertionError):
            offered.transferred(self.cpu, 0x1000, 3)

    def test_replaced_task_link_rejected(self) -> None:
        offered = Offered.capture(self.cpu, 0x1000, 1, 6)
        self.put(0x2010, 0x6100)
        with self.assertRaises(AssertionError):
            offered.transferred(self.cpu, 0x1000, 3)

    def test_wrong_destination_owner_rejected(self) -> None:
        offered = Offered.capture(self.cpu, 0x1000, 1, 6)
        self.put(0x4010, 0x1100)
        with self.assertRaises(AssertionError):
            offered.transferred(self.cpu, 0x1000, 3)

    def test_descriptor_must_fit_entirely_in_task_stack(self) -> None:
        self.cpu.mem_map(0xA0004000, 0x4000)
        self.put(0xA0004000, 0x5001)
        self.put(0x5008, 0x6FFE)
        self.cpu.mem_write(0x11EC, struct.pack("<II", 0x2020, 0x2180))
        page = stack_page(self.cpu, 0x1000, 0, 0x2110, (0x6000, 0x7000))
        self.assertEqual(page.frames, {0x2000: 0x6000})
        for address in (0x201F, 0x2111):
            with self.assertRaises(AssertionError):
                stack_page(self.cpu, 0x1000, 0, address, (0x6000, 0x7000))


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    firmware = Path(sys.argv.pop())
    unittest.main()
