"""Exercise the two sides of the SMIF startup dependency in isolated stock mappings."""

import ctypes
from pathlib import Path
import struct
import sys
import unittest

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
    UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_SP,
)

from check_health_route import application
from check_provider_i2c import execute, mapping
from runtime_lookup import launch_filenames
from smif_memory import ALIAS, CLEAR, SHARED, check_device_binding, clear_observer
from smif_start import observe


class SmifStartup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = application(firmware)

    def test_constructor_and_worker_agree_on_service_entry(self):
        self.assertEqual(launch_filenames(self.image)[11], "chif.elf")
        for selector, target, call in ((0, 0x17A54D8, 0x18454), (1, 0x17A5C90, 0x185FC)):
            with self.subTest(selector=selector):
                events = []
                initial = mapping(self.image, 11)
                observe(None, initial, 0, 9, 11, events)
                initial.mem_write(0x17D81DC, struct.pack("<I", selector))
                execute(initial, 0x17790, target)
                daemon, = events
                self.assertEqual(daemon["name"], "smif_daemon")
                self.assertEqual(daemon["entry"], 0x183C8)
                self.assertEqual((daemon["priority"], daemon["stack_bytes"]), (127, 20480))
                parent = mapping(self.image, 11)
                observe(None, parent, 0, 10, 11, events)
                parent.mem_write(0x17D81DC, struct.pack("<I", selector))
                execute(parent, daemon["entry"], 0x1781B70)
                self.assertEqual(parent.reg_read(UC_ARM_REG_LR), 0x1841C)
                parent.reg_write(UC_ARM_REG_R0, 0)  # Synthetic prerequisite success.
                execute(parent, 0x1841C, target)
                self.assertEqual(parent.reg_read(UC_ARM_REG_LR), call + 4)
                constructor = events[-1]
                self.assertEqual(constructor["name"], "smif_service_TASK")
                self.assertEqual(constructor["pc"], call)
                self.assertEqual(constructor["priority"], 127)
                self.assertEqual(constructor["stack_bytes"], 8192)
                self.assertEqual(constructor["entry"], 0x17DB8)
                child = mapping(self.image, 11)
                observe(None, child, 0, 11, 11, events)
                execute(child, constructor["entry"], 0x1881164)
                self.assertEqual(child.reg_read(UC_ARM_REG_LR), 0x2A5E8)
                self.assertEqual(child.mem_read(child.reg_read(UC_ARM_REG_R0), 13), b"smif_service\0")
                self.assertEqual((child.reg_read(UC_ARM_REG_R1), child.reg_read(UC_ARM_REG_R2),
                                  child.reg_read(UC_ARM_REG_R3)), (0x2A244, 3148, 392))
                # Execute the first instruction only, so the entry observer runs.
                execute(child, 0x1881164, 0x1881168)
                self.assertEqual(events[-1]["event"], "SMIF service entry")
                self.assertEqual(events[-1]["handler"], 0x2A244)

    def test_prerequisite_and_task_failure_skip_activation(self):
        for returned in (0x1841C, 0x18600):
            with self.subTest(returned=returned):
                guest = mapping(self.image, 11)
                guest.reg_write(UC_ARM_REG_R0, 12)
                execute(guest, returned, 0x18768)
                self.assertEqual(guest.reg_read(UC_ARM_REG_R0), 12)

    def test_activation_uses_constructor_output(self):
        guest = mapping(self.image, 11)
        # Only the isolated test supplies a synthetic return status and handle.
        guest.reg_write(UC_ARM_REG_R0, 0)
        guest.mem_write(guest.reg_read(UC_ARM_REG_SP) + 32, struct.pack("<I", 123))
        execute(guest, 0x18600, 0x17821A4)
        self.assertEqual(guest.reg_read(UC_ARM_REG_R0), 123)
        self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x18614)

    def test_health_message_sizes_match_chif(self):
        for entry, command, returned in ((0x83FC8, 5, 0x84018), (0x841C4, 6, 0x84214),
                                         (0x84428, 15, 0x84494), (0x844D8, 16, 0x84544)):
            with self.subTest(command=command):
                guest = mapping(self.image, 8)
                guest.reg_write(UC_ARM_REG_R0, 27)
                guest.reg_write(UC_ARM_REG_R1, 0x1000080)
                guest.reg_write(UC_ARM_REG_R2, 24)
                execute(guest, entry, 0x188223C, 5000)
                self.assertEqual(guest.reg_read(UC_ARM_REG_LR), returned)
                self.assertEqual(guest.mem_read(guest.reg_read(UC_ARM_REG_R0), 13), b"smif_service\0")
                request, reply = guest.reg_read(UC_ARM_REG_R1), guest.reg_read(UC_ARM_REG_R3)
                self.assertEqual(request - reply, 392)
                self.assertEqual(guest.mem_read(request, 4), struct.pack("<I", command))
                self.assertEqual(guest.reg_read(UC_ARM_REG_R2), 3148)
                self.assertEqual(guest.mem_read(guest.reg_read(UC_ARM_REG_SP), 4), struct.pack("<I", 392))

    def test_health_eh_interface_request(self):
        guest = mapping(self.image, 8)
        execute(guest, 0x2A970, 0x9B1D0, 10000)
        self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x83BC0)
        # Skip the isolated logging call. The cold replay executes the full caller.
        execute(guest, 0x83BC0, 0x188223C, 5000)
        self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x83BE8)
        self.assertEqual(guest.reg_read(UC_ARM_REG_R0), 0x83CCC)
        self.assertEqual(guest.reg_read(UC_ARM_REG_R2), 3148)
        self.assertEqual(guest.mem_read(guest.reg_read(UC_ARM_REG_SP), 4), struct.pack("<I", 392))
        request = guest.reg_read(UC_ARM_REG_R1)
        self.assertEqual(guest.mem_read(request, 4), struct.pack("<I", 2))
        self.assertEqual(guest.mem_read(request + 16, 15), b"eh_intf_daemon\0")
        self.assertEqual(guest.mem_read(request + 48, 2), struct.pack("<H", 16))
        self.assertEqual(guest.mem_read(request + 84, 13), b"eh_intf_init\0")

    def test_lookup_retries_and_periodic_reporting(self):
        guest = mapping(self.image, 8)
        guest.reg_write(UC_ARM_REG_R0, 0x83CCC)
        guest.reg_write(UC_ARM_REG_R1, 0x1000100)
        execute(guest, 0x1881828, 0x17A3948)
        for count in range(81):
            self.assertEqual(guest.reg_read(UC_ARM_REG_R1), 0x83CCC)
            self.assertEqual(guest.reg_read(UC_ARM_REG_R6), count)
            self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x18818BC)
            guest.reg_write(UC_ARM_REG_R0, 138)
            execute(guest, 0x18818BC, 0x17A52CC)
            timer = guest.reg_read(UC_ARM_REG_R0)
            self.assertEqual(guest.mem_read(timer, 8), struct.pack("<II", 0, 1 << 29))
            self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x1881864)
            execute(guest, 0x1881864, 0x17A3948 if count < 80 else 0x17B2800)
        # Synthetic helper returns. The reporting branch resets the counter and retries.
        guest.reg_write(UC_ARM_REG_R0, 0)
        execute(guest, 0x188187C, 0x1886694)
        execute(guest, 0x18818A8, 0x17A3948)
        self.assertEqual(guest.reg_read(UC_ARM_REG_R6), 0)
        self.assertEqual(guest.reg_read(UC_ARM_REG_R1), 0x83CCC)

    def test_register_bit_controls_a_local_flag(self):
        for sample in (0, 1, 0xFFFE, 0xFFFF):
            with self.subTest(sample=sample):
                guest = mapping(self.image, 11)
                guest.mem_map(0x1F01000, 4096)
                guest.mem_write(0x1F01F12, struct.pack("<H", sample))
                # A sentinel distinguishes a skipped assignment from writing zero.
                guest.mem_write(0x9B7AC, struct.pack("<I", 42))
                execute(guest, 0x2D090, 0x2D0A0)
                self.assertEqual(guest.mem_read(0x9B7AC, 4), struct.pack("<I", 1 if sample & 1 else 42))

    def test_clear_changes_only_the_first_7296_bytes(self):
        guest = mapping(self.image, 11)
        kernel = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        kernel.mem_map(0xA0004000, 4096)
        kernel.mem_map(0x10000, 32 * 1024)
        for i in range(32):
            kernel.mem_write(0xA0004000 + 4 * i, struct.pack("<I", (0x10000 + 1024 * i) | 1))

        def translations(local, physical, count):
            entries = [physical + i * 4096 | 0xFF2 for i in range(count)]
            kernel.mem_write(0x10000 + 4 * (local >> 12), struct.pack(f"<{count}I", *entries))

        translations(0x1000, SHARED, 8)
        translations(0x600000, 0x82000000, 4095)
        with self.assertRaises(AssertionError):
            check_device_binding(kernel, 0)
        translations(0x15FF000, 0x82FFF000, 1)
        translations(0x1F02000, 0x80200000, 1)
        ram = ctypes.create_string_buffer(32768)
        for cpu, address in ((kernel, SHARED), (kernel, ALIAS), (guest, 0x1000)):
            cpu.mem_map_ptr(address, 32768, 3, ctypes.addressof(ram))
        pattern = bytes(range(256)) * 128
        kernel.mem_write(SHARED, pattern)
        sp = guest.reg_read(UC_ARM_REG_SP)
        guest.mem_write(sp + 24, struct.pack("<II", SHARED, SHARED + len(pattern) - 1))
        guest.mem_write(0x93960, struct.pack("<I", 0x1000))
        events = []
        clear_observer(kernel, guest, 123, 0, events)
        guest.emu_start(0x10144, 0, count=20000)
        self.assertEqual(guest.reg_read(UC_ARM_REG_PC), 0x1018C)
        self.assertEqual(bytes(ram), bytes(CLEAR) + pattern[CLEAR:])
        clear, pending = events
        self.assertNotEqual(clear["before"], clear["after"])
        self.assertEqual(clear["stores"], 1824)
        self.assertEqual((pending["physical"], pending["value"]), (0x80200050, 0x27FE0004))


if __name__ == "__main__":
    firmware = Path(sys.argv.pop())
    unittest.main()
