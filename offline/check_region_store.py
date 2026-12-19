"""Check stock partition 47's first queue store on nonzero synthetic pages."""

import ctypes
from pathlib import Path
import struct
import sys
import unittest

from unicorn import UC_ARCH_ARM, UC_HOOK_MEM_WRITE_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R8,
    UC_ARM_REG_SP, UC_CPU_ARM_926,
)

from check_health_route import application
from check_provider_i2c import execute, mapping
from region_store import REGISTERS, STORE_PC, RegionStore


class StoreTests(unittest.TestCase):
    prefix = 0x1E000000
    base = 0x5000
    physical = 0x21000000
    code = 0x1782000

    @classmethod
    def setUpClass(cls):
        cls.image = application(firmware)
        original = mapping(cls.image, 47)
        cls.instructions = bytes(original.mem_read(cls.code, 4096))

    def setUp(self):
        self.kernel = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.guest = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.guest.ctl_set_cpu_model(UC_CPU_ARM_926)
        self.guest.cpr_write(15, 0, 13, 0, 0, 0, False, self.prefix)
        self.guest.mem_map(self.prefix + self.code, 4096, 5)
        self.guest.mem_write(self.prefix + self.code, self.instructions)
        self.guest.mem_map(self.prefix + 0x8000, 4096, 3)
        self.guest.reg_write(UC_ARM_REG_SP, 0x9000)
        self.backing = ctypes.create_string_buffer(b"\xa5" * 4096, 4096)
        self.kernel.mem_map_ptr(self.physical, 4096, 3, ctypes.addressof(self.backing))
        self.stores = []

        def fault(cpu, access, address, size, value, data):
            page = self.prefix + self.base
            self.stores.append(RegionStore.capture(cpu, self.kernel, self.prefix, page,
                                                   self.physical, address, size, value))
            cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(self.backing))
            return True

        self.guest.hook_add(UC_HOOK_MEM_WRITE_UNMAPPED, fault)

    def test_nvdimm_service_sizing_and_fill_arguments(self):
        # Isolated slices. Skip allocation and synchronization calls, never fake their returns.
        guest = mapping(self.image, 47)
        execute(guest, 0x13EE0, 0x19824)
        name = guest.reg_read(UC_ARM_REG_R0)
        self.assertEqual(guest.mem_read(name, 15), b"nvdimm_service\0")
        self.assertEqual((guest.reg_read(UC_ARM_REG_R2), guest.reg_read(UC_ARM_REG_R3)), (136, 392))
        execute(guest, 0x19824, 0x19848)
        execute(guest, 0x19850, 0x19878, 10000)
        self.assertEqual(guest.reg_read(UC_ARM_REG_R0), 4264)
        execute(guest, 0x19880, 0x19884)
        count, width = guest.reg_read(UC_ARM_REG_R6), guest.reg_read(UC_ARM_REG_R8)
        self.assertEqual((count, width), (8, 256))
        # Supply a one-page test view and inspect the native layout for two queue depths.
        for entries, offset, length in ((count, 44, 2108), (4, 28, 1068)):
            machine = mapping(self.image, 47)
            args = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
            for reg, word in zip(args, (self.base, 4096, entries, width), strict=True):
                machine.reg_write(reg, word)
            machine.mem_write(machine.reg_read(UC_ARM_REG_SP), struct.pack("<II", 1, 0x1000040))
            execute(machine, 0x275A0, 0x27610)
            execute(machine, 0x276CC, STORE_PC)
            self.assertEqual([machine.reg_read(reg) for reg in args],
                             [self.base + offset, 0, length, self.base + offset])

    def test_health_network_retry_counter_is_not_an_exit_condition(self):
        # Probe the branch targets independently. The diagnostic calls are not executed.
        health = mapping(self.image, 8)
        for count, target in ((0, 0x18818AC), (79, 0x18818AC), (80, 0x1881870)):
            health.reg_write(UC_ARM_REG_R6, count)
            execute(health, 0x1881864, target)
            self.assertEqual(health.reg_read(UC_ARM_REG_R6), count + 1)
        execute(health, 0x18818A8, 0x18818B8)
        self.assertEqual(health.reg_read(UC_ARM_REG_R6), 0)
        for result, target in ((138, 0x188185C), (0, 0x18818C8), (12, 0x18818C8)):
            health.reg_write(UC_ARM_REG_R0, result)
            execute(health, 0x18818BC, target)

    def test_stock_fill_sets_four_words_and_leaves_neighbors_untouched(self):
        self.guest.reg_write(UC_ARM_REG_R0, self.base + 44)
        self.guest.reg_write(UC_ARM_REG_R1, 0)
        self.guest.reg_write(UC_ARM_REG_R2, 128)
        execute(self.guest, 0x1782B4C, STORE_PC + 4)
        witness, = self.stores
        witness.verify(self.guest, self.kernel)
        self.assertEqual(self.backing.raw, b"\xa5" * 44 + bytes(16) + b"\xa5" * (4096 - 60))
        self.assertEqual(self.guest.reg_read(UC_ARM_REG_R3), self.base + 60)

    def test_independent_source_words_and_writeback(self):
        self.guest.reg_write(UC_ARM_REG_R3, self.base + 44)
        for reg, value in zip(REGISTERS, (1, 2, 3, 4), strict=True):
            self.guest.reg_write(reg, value)
        execute(self.guest, STORE_PC, STORE_PC + 4)
        witness, = self.stores
        witness.verify(self.guest, self.kernel)
        self.assertEqual(struct.unpack_from("<4I", self.backing.raw, 44), (1, 2, 3, 4))
        for offset in (43, 44, 48, 52, 56, 60):
            previous = self.backing[offset]
            self.backing[offset] = b"\xee"
            with self.subTest(offset=offset), self.assertRaises(AssertionError):
                witness.verify(self.guest, self.kernel)
            self.backing[offset] = previous
        self.guest.reg_write(UC_ARM_REG_R3, self.base + 48)
        with self.assertRaises(AssertionError):
            witness.verify(self.guest, self.kernel)


if __name__ == "__main__":
    firmware = Path(sys.argv.pop())
    unittest.main()
