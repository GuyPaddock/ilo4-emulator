"""Exercise bounded ARM paths independently of the cold SNTP continuation."""

from pathlib import Path
import struct
import sys
import unittest

from unicorn import UC_ARCH_ARM, UC_MEM_READ_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_PC, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_SP,
)

from check_event_buffers import TransferPages
from check_health_route import application
from check_provider_i2c import execute, mapping
from runtime_lookup import launch_filenames
from sntp_message import SntpMessage
from sntp_start import observe


class SntpRequestTests(TransferPages):
    """Synthetic client and worker pages with independent completion data."""

    def setUp(self):
        super().setUp()
        self.put(0xA0004100, self.table | 1)
        self.put(0x203B5B4C, self.client)
        self.put(self.worker + 0xC4, 0x1A100, 10)
        self.cpu.mem_write(0x1A100, b"VascomSNTP")
        self.put(self.source + 0x180, 0, 256, 0, 0, 65, 0xB200, 8, 0, 145, 0xB400, 548, 0)
        self.put(self.first + 0x100, 4, 0x9200, 280, 0, 20, 0, 0, 0, 148, 0, 0, 0)
        self.cpu.mem_write(self.source + 0x200, b"abcdefgh")
        self.cpu.reg_write(UC_ARM_REG_R7, self.tx)
        self.cpu.reg_write(UC_ARM_REG_R6, self.rx)
        self.cpu.reg_write(UC_ARM_REG_R9, 0x400B180)
        self.cpu.reg_write(UC_ARM_REG_R10, 0x2009100)

    def capture(self):
        return SntpMessage.capture(self.cpu, self.client, {self.client: 8, self.worker: 31},
                                   0x10000, 0x20000, 152, {(self.client, 98): ("SNTPService", 123)})

    def test_request_capacity_and_pairing(self):
        self.put(self.source + 0x1A8, 148)
        with self.assertRaises(AssertionError):
            self.capture()
        self.put(self.source + 0x1A8, 548)
        self.put(self.rx + 40, 0)
        with self.assertRaises(AssertionError):
            self.capture()

    def test_completion_checks_both_pages_and_cursors(self):
        transfer = self.capture()
        self.cpu.reg_write(UC_ARM_REG_PC, 0x200A38A8)
        self.assertEqual(transfer.map_fault(self.cpu, 0x2009100, UC_MEM_READ_UNMAPPED, 4), self.first)
        self.put(self.first + 0x100, 0, 256, 0, 1, 17, 0x9200, 8, 8, 148, 0x9208, 272, 0)
        self.cpu.mem_write(self.first + 0x200, b"abcdefgh")
        self.put(self.tx + 36, 0xB1A0)
        self.put(self.rx + 36, 0x9120)
        self.put(self.client + 0x124, self.tx)
        self.put(self.client + 0x158, 21)
        self.assertEqual(transfer.complete(self.cpu)["event"], "SNTPService request delivered")
        for address in (self.first + 0x208, self.source + 0x200, self.tx + 36, self.rx + 36):
            with self.subTest(address=address):
                original = bytes(self.cpu.mem_read(address, 1))
                self.cpu.mem_write(address, bytes([original[0] ^ 1]))
                with self.assertRaises(AssertionError):
                    transfer.complete(self.cpu)
                self.cpu.mem_write(address, original)


def arguments(guest):
    return tuple(guest.reg_read(reg) for reg in
                 (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))


class SntpArmPaths(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = application(firmware)

    def test_candidate_smif_task_labels_in_chif_mapping(self):
        self.assertEqual(launch_filenames(self.image)[11], "chif.elf")
        guest = mapping(self.image, 11)
        for address, label in ((0x180DC, b"smif_service"), (0x18598, b"smif_service_TASK"),
                               (0x2A4A4, b"smif_service_dispatch")):
            self.assertEqual(guest.mem_read(address, len(label) + 1), label + b"\0")

    def test_constructor_inputs_on_both_sides_of_the_task_selector(self):
        self.assertEqual(launch_filenames(self.image)[31], "sntp.elf")
        for selector, target, link in ((0, 0x17A54D8, 0x11720), (1, 0x17A5C90, 0x11728)):
            with self.subTest(selector=selector):
                guest = mapping(self.image, 31)
                guest.mem_write(0x17D81DC, struct.pack("<I", selector))
                execute(guest, 0x116F0, target)
                self.assertEqual(arguments(guest), (127, 0x115C0, 0, 8192))
                self.assertEqual(guest.reg_read(UC_ARM_REG_LR), link)
                sp = guest.reg_read(UC_ARM_REG_SP)
                name, output = struct.unpack("<II", guest.mem_read(sp, 8))
                self.assertEqual(guest.mem_read(name, 11), b"VascomSNTP\0")
                self.assertEqual(output, 0x42BD8)

    def test_worker_arguments_at_service_entry(self):
        guest = mapping(self.image, 31)
        execute(guest, 0x115C0, 0x1881164)
        name, handler, request, reply = arguments(guest)
        self.assertEqual(guest.mem_read(name, 12), b"SNTPService\0")
        self.assertEqual((handler, request, reply), (0x11288, 280, 548))
        self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x115E8)

    def test_service_name_is_checked_in_the_current_address_space(self):
        guest = mapping(self.image, 8)
        kernel = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        kernel.mem_map(0xA0004000, 0x4000)
        kernel.mem_map(0x10000, 0x4000)
        name = 0x8A58C
        old, current = 0x18000000, 0x04000000
        for prefix, table, physical in ((old, 0x10000, 0x12000), (current, 0x11000, 0x13000)):
            address = prefix + name
            kernel.mem_write(0xA0004000 + (address >> 20) * 4, struct.pack("<I", table | 1))
            slot = table + ((address >> 12) & 255) * 4
            kernel.mem_write(slot, struct.pack("<I", physical | 0xAAE))
        kernel.mem_write(0x12000 + name % 4096, b"SNTPService\0")
        events = []
        observe(kernel, guest, current, 7, 8, events)
        guest.reg_write(UC_ARM_REG_R0, name)
        guest.reg_write(UC_ARM_REG_R1, 0x1000100)
        execute(guest, 0x1881828, 0x17A3948)
        guest.reg_write(UC_ARM_REG_R0, 138)
        with self.assertRaises(AssertionError):
            execute(guest, 0x18818BC, 0x18818C0)
        self.assertEqual(events, [])
        kernel.mem_write(0x13000 + name % 4096, b"SNTPService\0")
        execute(guest, 0x18818BC, 0x18818C0)
        self.assertEqual([(r["prefix"], r["name"], r["result"]) for r in events],
                         [(current, name, 138)])

    def test_health_lookup_branches(self):
        # The service name and lookup return values here are synthetic. Stop
        # at the next call boundary or the matching status branch.
        for result, target in ((138, 0x17A52CC), (0, 0x18818F8), (12, 0x18818D0)):
            with self.subTest(result=result):
                guest = mapping(self.image, 8)
                name = 0x8A58C
                self.assertEqual(guest.mem_read(name, 12), b"SNTPService\0")
                guest.reg_write(UC_ARM_REG_R0, name)
                guest.reg_write(UC_ARM_REG_R1, 0x1000100)
                execute(guest, 0x1881828, 0x17A3948)
                sp = guest.reg_read(UC_ARM_REG_SP)
                self.assertEqual(arguments(guest)[:3], (sp + 28, name, 0))
                self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x18818BC)
                guest.reg_write(UC_ARM_REG_R0, result)
                execute(guest, 0x18818BC, target)
                if result == 138:
                    timer = guest.reg_read(UC_ARM_REG_R0)
                    self.assertEqual(timer, sp + 36)
                    self.assertEqual(struct.unpack("<II", guest.mem_read(timer, 8)), (0, 1 << 29))
                    self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x1881864)
                    self.assertEqual(guest.reg_read(UC_ARM_REG_R6), 0)


if __name__ == "__main__":
    firmware = Path(sys.argv.pop())
    unittest.main()
