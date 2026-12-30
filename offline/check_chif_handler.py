"""Exercise stock CHIF parent, handler and linked kernel driver in isolated mappings."""

from pathlib import Path
import struct
import sys
import unittest

from unicorn import UC_ARCH_ARM, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
    UC_CPU_ARM_926,
)

from check_health_route import application
from check_provider_i2c import execute, mapping
from chif_handler import DRIVER, HANDLER, next_record, observe, shared_records, verify_growth
from chif_transfer import chunks
from linked_network_startup import initialize_linked_devices
from retry_lookup import word
from verify_processor_query import load_kernel, make_service_machine


class HandlerTest(unittest.TestCase):
    initial_slots = 298

    @classmethod
    def setUpClass(cls):
        cls.image = application(firmware)

    def test_handler_prepares_shared_records(self):
        for selector, target in ((0, 0x17A54D8), (1, 0x17A5C90)):
            with self.subTest(selector=selector):
                events = []
                guest = mapping(self.image, 11)
                observe(None, guest, 1, 0, events)
                guest.mem_write(0x17D81DC, struct.pack("<I", selector))
                guest.mem_map(0x1000, 32768)
                guest.mem_write(0x1000, b"\xa5" * 32768)
                # The cold parent obtains this address via the MRSHMW mapping.
                guest.mem_write(0x93960, struct.pack("<I", 0x1000))
                execute(guest, 0x10198, target, 400)
                constructor, = events
                self.assertEqual(constructor["entry"], HANDLER)
                guest.mem_write(constructor["output"], struct.pack("<I", 123))
                guest.reg_write(UC_ARM_REG_R0, 0)
                execute(guest, 0x10224, 0x17821A4)
                self.assertEqual(events[-1]["handle"], 123)
                # Reuse the same address space and a synthetic stack for isolated child entry.
                execute(guest, constructor["entry"], 0x17A3948, 50000)
                self.assertEqual(events[-1]["name"], "IODDOORBELL")
                expected = shared_records()
                self.assertEqual(guest.mem_read(0x1000, 32768), expected + b"\xa5" * (32768 - len(expected)))

    def test_failure_skips_activation(self):
        guest = mapping(self.image, 11)
        guest.reg_write(UC_ARM_REG_R0, 12)
        execute(guest, 0x10224, 0x10470)
        self.assertEqual(guest.reg_read(UC_ARM_REG_R0), 12)

    def test_message_boundaries(self):
        self.assertEqual(list(chunks(0xAFF4, 32)), [(0xAFF4, 12), (0xB000, 20)])
        self.assertEqual(list(chunks(0xAFF8, 16)), [(0xAFF8, 8), (0xB000, 8)])
        self.assertEqual(list(chunks(0xB000, 32)), [(0xB000, 32)])
        for start, size in ((0x1FFFFFF, 2), (0xAFF4, 0), (0xAFF4, 4165)):
            with self.assertRaises(AssertionError):
                list(chunks(start, size))

    def test_table_growth_rejects_wrong_slot_and_replaced_leaf(self):
        cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        cpu.mem_map(0x1000, 0x4000)
        namespace, directory, leaf = 0x1000, 0x2000, 0x3000
        total = self.initial_slots
        handle = total + 1
        cpu.mem_write(namespace + 0x38, struct.pack("<6I", total, 0x1100, 53, directory, 2, total - 53))
        cpu.mem_write(directory + 12, struct.pack("<I", leaf))
        offered = next_record(cpu, namespace, 11, "BLACKBOX")
        cpu.mem_write(leaf + ((total - 53) % 64) * 64, b"\x01")
        with self.assertRaises(AssertionError):
            next_record(cpu, namespace, 11, "BLACKBOX")
        with self.assertRaises(AssertionError):
            verify_growth(cpu, namespace, handle, offered)
        cpu.mem_write(namespace + 0x38, struct.pack("<I", handle))
        cpu.mem_write(namespace + 0x4C, struct.pack("<I", handle - 53))
        verify_growth(cpu, namespace, handle, offered)
        with self.assertRaises(AssertionError):
            verify_growth(cpu, namespace, handle + 1, offered)
        cpu.mem_write(directory + 12, struct.pack("<I", 0x4000))
        with self.assertRaises(AssertionError):
            verify_growth(cpu, namespace, handle, offered)

    def test_parent_selects_second_store_on_low_bit(self):
        for sample in (0, 1, 0xFFFE, 0xFFFF):
            with self.subTest(sample=sample):
                guest = mapping(self.image, 11)
                page = 0x1F02000
                guest.mem_map(page, 4096)
                guest.mem_write(page + 0xB2, struct.pack("<H", sample))
                accesses = []

                def record(machine, access, address, width, value, data):
                    accesses.append((machine.reg_read(UC_ARM_REG_PC), address - page, width, value))

                guest.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, record, begin=page, end=page + 4095)
                execute(guest, 0x1023C, 0x55D60)
                expected = [(0x10244, 0xD4, 4, 0x4000000), (0x10248, 0xB2, 2, 0)]
                if sample & 1:
                    expected.append((0x10258, 0xD4, 4, 1))
                self.assertEqual(accesses, expected)
                self.assertEqual(word(guest, page + 0xD4), 1 if sample & 1 else 0x4000000)
                self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x1027C)
                # This branch test resumes at the logging return address.
                execute(guest, 0x1027C, 0x17464)
                self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x10280)

    def test_linked_doorbell_callbacks(self):
        # Isolated kernel data and board pages start at zero. No real interrupt source.
        cpu = make_service_machine(load_kernel(firmware), UC_CPU_ARM_926)
        for page in (0x200EF000, 0x20128000, 0x20129000, 0xC0000000):
            cpu.mem_map(page, 4096, 3)
        devices = initialize_linked_devices(cpu)
        driver, = [address for address, name in devices if name == "IODDOORBELL"]
        self.assertEqual(driver, DRIVER)
        read, write = struct.unpack("<2I", cpu.mem_read(driver + 20, 8))
        self.assertEqual((read, write), (0x2001BA8C, 0x2001B9AC))
        self.assertEqual((word(cpu, driver + 0x14C), word(cpu, driver + 0x150)), (1, 50))
        changes = []
        cpu.hook_add(UC_HOOK_MEM_WRITE,
                     lambda m, a, x, w, v, d: changes.append((m.reg_read(UC_ARM_REG_PC), w, v)),
                     begin=0x201294FA, end=0x201294FA)
        for entry, argument in ((write, 0), (read, 0x10000)):
            cpu.mem_write(0x10000, b"\xa5" * 4)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.reg_write(UC_ARM_REG_R0, driver)
            cpu.reg_write(UC_ARM_REG_R1, 0xFFFFFFFF)
            cpu.reg_write(UC_ARM_REG_R2, argument)
            execute(cpu, entry, 0x11000, 2000)
            self.assertEqual(cpu.reg_read(UC_ARM_REG_R0), 0)
        self.assertEqual(word(cpu, driver + 0x14C), 0)
        self.assertEqual(word(cpu, 0x10000), 0)
        self.assertEqual(changes, [(0x20015F50, 1, 0), (0x20015EF0, 1, 1)])


if __name__ == "__main__":
    firmware = Path(sys.argv.pop())
    if "--populated" in sys.argv:
        sys.argv.remove("--populated")
        HandlerTest.initial_slots = 300
    unittest.main()
