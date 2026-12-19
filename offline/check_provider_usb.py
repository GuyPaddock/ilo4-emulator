"""Test the USB observer against small synthetic task, memory and namespace fixtures."""

from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_PC

from provider_usb import UsbControl, UsbStartup, endpoint_wait, inline_path, payload_fragments


class UsbTests(unittest.TestCase):
    task, namespace, slots = 0x10000, 0x11000, 0x12000
    prefix = 0xe000000
    device = prefix + 0x1f13000
    local = prefix + 0x74c68
    physical = 0x15c68

    def put(self, address, *words):
        self.cpu.mem_write(address, struct.pack(f"<{len(words)}I", *words))

    def setUp(self):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.guest = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x10000, 0x10000)
        self.cpu.mem_map(0x203b5000, 4096)
        self.cpu.mem_map(0xa0004000, 4096)
        self.guest.mem_map(self.local & ~4095, 4096)
        self.put(0x203b5b4c, self.task)
        self.put(self.task + 0x78, self.namespace)
        self.put(self.namespace + 0x38, 8, self.slots, 8, 0)
        self.put(0xa0004000 + (self.prefix >> 20) * 4, 0x13001)
        self.put(0xa0004000 + (self.device >> 20) * 4, 0x14001)
        self.put(0x13000 + 0x74 * 4, 0x15ffe)
        self.put(0x14000 + 0x13 * 4, 0xc0010ff2)
        self.put(self.physical, 2)
        self.put(self.slots + 64, 2 << 6 | 1)
        self.put(self.slots + 80, self.namespace)
        self.put(self.slots + 96, 0x16000)
        self.put(0x16000, 8)
        self.put(0x16010, 0x17000)
        self.put(0x203b5670, 0x17000)
        self.put(0x1601c, 0x18000)
        self.put(0x18040, 0x19000, 6)
        self.cpu.mem_write(0x19000, b"IODUSB\0")
        self.guest.mem_write(self.local, struct.pack("<I", 2))
        self.observer = UsbStartup(self.task, self.prefix, [])

    def store(self, pc, offset, value, size=4):
        self.guest.reg_write(UC_ARM_REG_PC, pc)
        self.observer.write(self.guest, offset, size, value, None)

    def stores(self):
        self.store(0x1a5e8, 4, 511)
        self.store(0x1a5f4, 12, 0xffff01ff)

    def test_device_binding_and_observed_stores(self):
        self.observer.bind(self.cpu, self.guest, self.device)
        self.stores()
        self.assertEqual([r["physical"] for r in self.observer.events], [0xc0010004, 0xc001000c])
        with self.assertRaises(AssertionError):
            self.store(0x1a5f4, 12, 0xffff01ff)

    def test_reject_unrelated_mapping_or_worker(self):
        self.put(0x203b5b4c, self.task + 0x400)
        with self.assertRaises(AssertionError):
            self.observer.bind(self.cpu, self.guest, self.device)
        self.put(0x203b5b4c, self.task)
        self.put(0x14000 + 0x13 * 4, 0xc0014ff2)
        with self.assertRaises(AssertionError):
            self.observer.bind(self.cpu, self.guest, self.device)

    def test_fail_on_unknown_operation_or_wrong_order(self):
        with self.assertRaises(AssertionError):
            self.observer.read(self.guest, 4, 4, None)
        for args in [(0x1a5f4, 12, 0xffff01ff), (0x1a5e8, 4, 511, 2),
                     (0x1a5e8, 4, 0), (0x1a5e8, 8, 511), (0x1a5e4, 4, 511)]:
            with self.subTest(args=args), self.assertRaises(AssertionError):
                self.store(*args)
        self.assertFalse(self.observer.events)

    def test_wait_needs_both_stores_and_matching_handle_views(self):
        with self.assertRaises(AssertionError):
            self.observer.before_wait(self.cpu, self.guest, 2)
        self.stores()
        self.put(self.physical, 3)
        for handle in (2, 3):
            with self.subTest(handle=handle), self.assertRaises(AssertionError):
                self.observer.before_wait(self.cpu, self.guest, handle)

    def test_handle_is_resolved_in_the_callers_namespace(self):
        self.stores()
        self.observer.before_wait(self.cpu, self.guest, 2)
        self.assertEqual(self.observer.slot, self.slots + 64)
        self.assertEqual(self.observer.events[-1]["driver"], 0x18000)
        with self.assertRaises(AssertionError):
            self.observer.before_wait(self.cpu, self.guest, 2)

    def test_reject_foreign_slot_driver_name_or_owner(self):
        self.stores()
        for address in (self.slots + 64, self.slots + 80, 0x16000, 0x16010, 0x18044, 0x19000):
            original = bytes(self.cpu.mem_read(address, 4))
            self.put(address, 0)
            with self.subTest(address=address), self.assertRaises(AssertionError):
                self.observer.before_wait(self.cpu, self.guest, 2)
            self.cpu.mem_write(address, original)

    def set_wait(self):
        self.stores()
        self.observer.before_wait(self.cpu, self.guest, 2)
        self.put(self.task + 0x90, 199)
        self.put(self.task + 0x124, 0x1a000)
        self.put(self.task + 0x158, 21)
        self.put(0x1600c, 0x1a000)
        self.put(0x1a020, self.task >> 9)
        self.put(0x1a028, 199)
        self.put(0x1a03c, 0x1600d)
        self.put(0x203b5b4c, 0x1b000)

    def test_link_survives_until_rechecked(self):
        self.set_wait()
        model = UsbControl()
        row = model.remember_wait(self.cpu, self.observer, 0x1b000)
        self.assertEqual(row["priority"], 199)
        self.assertEqual(model.verify_wait(self.cpu)["request"], row["request"])
        for address in (0x1600c, 0x1a03c, self.task + 0x124, self.task + 0x158, self.slots + 96):
            original = bytes(self.cpu.mem_read(address, 4))
            self.put(address, 0)
            with self.subTest(address=address), self.assertRaises(AssertionError):
                model.verify_wait(self.cpu)
            self.cpu.mem_write(address, original)

    def test_wrong_priority_or_current_task_cannot_prove_wait(self):
        self.set_wait()
        with self.assertRaises(AssertionError):
            self.observer.blocked(self.cpu, self.task)
        self.put(0x1a028, 127)
        with self.assertRaises(AssertionError):
            self.observer.blocked(self.cpu, 0x1b000)

    def test_control_register_preserves_other_bits(self):
        for initial in (0, 0x800, 0x13570001):
            model = UsbControl(value=initial)
            context = self.task, []
            self.guest.reg_write(UC_ARM_REG_PC, 0x1974c)
            self.assertEqual(model.read(self.guest, 20, 4, context), initial)
            self.guest.reg_write(UC_ARM_REG_PC, 0x19758)
            with self.assertRaises(AssertionError):
                model.write(self.guest, 20, 4, 0, context)
            model.write(self.guest, 20, 4, initial | 0x800, context)
            self.assertEqual(model.value, initial | 0x800)
            self.assertIsNone(model.sample)

    def test_two_distinct_endpoint_slots_and_backlinks(self):
        self.set_wait()
        self.put(0x16000, 59 << 6 | 2)
        self.put(0x16010, 0x17000)
        self.put(0x17000, 60 << 6 | 2)
        self.put(0x17010, 0x16000)
        row = endpoint_wait(self.cpu, self.task, 2, 0x1b000)
        self.assertEqual((row["slot"], row["endpoint"]), (self.slots + 64, 0x16000))
        self.put(0x17010, self.slots + 64)
        with self.assertRaises(AssertionError):
            endpoint_wait(self.cpu, self.task, 2, 0x1b000)

    def test_split_payload_requires_both_page_translations(self):
        self.put(0x13000 + 0x75 * 4, 0x1cffe)
        self.cpu.mem_write(0x16000 - 180, bytes([21]) * 180)
        self.cpu.mem_write(0x1c000, bytes([34]) * 256)
        args = (self.cpu, self.prefix, 0x75000 - 180, 436, 0x10000, 0x20000)
        fragments = list(payload_fragments(*args))
        self.assertEqual([f[1] for f in fragments], [0x15000, 0x1c000])
        self.assertEqual(b"".join(f[2] for f in fragments), bytes([21])*180 + bytes([34])*256)
        for descriptor in (0, 0x1cff2, 0x20ffe):
            self.put(0x13000 + 0x75 * 4, descriptor)
            with self.subTest(descriptor=descriptor), self.assertRaises(AssertionError):
                list(payload_fragments(*args))

    def test_inline_path_checks_the_original_bytes(self):
        page = bytearray(4096)
        path = b"i:/vol0/cfg/dvi.bin\0"
        page[128:128 + len(path)] = path
        struct.pack_into("<2I", page, 20, 0x4080, len(path))
        client = SimpleNamespace(page=page, descriptor=0x4000, path=path)
        self.assertEqual(inline_path(client), path)
        page[128] ^= 1
        with self.assertRaises(AssertionError):
            inline_path(client)
        struct.pack_into("<I", page, 20, 0x5080)
        self.assertEqual(inline_path(client), b"")


class TraceTests(unittest.TestCase):
    def test_reject_wrong_wait_identity_reply_switch_and_deadline(self):
        from check_provider_usb_trace import captured, check_usb_continuation, select

        previous, rows = captured()
        for name, field in [
            ("USB wait operand", "handle"),
            ("USB interrupt wait still linked", "request"),
            ("event reply in client context", "client"),
            ("PJFS payload verified on repost", "size"),
            ("provider endpoint queued at HEALTH deadline", "deadline"),
            ("RTC register read pending", "physical"),
        ]:
            row = select(rows, name)[0]
            row[field] += 1
            with self.subTest(field=field), self.assertRaises(AssertionError):
                check_usb_continuation(previous, rows)
            row[field] -= 1


def check_rtc_selector(path):
    """Probe the next cold input in isolation. Stop before each logging call."""
    from check_provider_i2c import execute, mapping
    from firmware_integrity import APPLICATION_RECORD, ELF_SHA256, decode_payload, digest
    from unicorn.arm_const import UC_ARM_REG_R0

    packed = path.read_bytes()
    size, stored = struct.unpack_from("<II", packed, APPLICATION_RECORD + 0x2c)
    image = decode_payload(packed[APPLICATION_RECORD + 0x444:APPLICATION_RECORD + stored], size)
    assert digest(image) == ELF_SHA256
    for sample in (0, 1 << 24, 0xfeffffff, 0xffffffff):
        cpu = mapping(image, 4)
        reads = []

        def read(machine, offset, width, data):
            reads.append((machine.reg_read(UC_ARM_REG_PC), offset, width))
            return data

        cpu.mmio_map(0x1f02000, 4096, read, sample, None, None)
        initial = 0xa5a50000
        cpu.mem_write(0x20a08, struct.pack("<I", initial))
        first, second = (1, 2) if sample & (1 << 24) else (2, 1)
        execute(cpu, 0x116f4, 0x116b0)
        assert cpu.mem_read(0x20a08, 4) == struct.pack("<I", initial | first)
        # Independent second call site. No logger return or scheduling is modeled.
        execute(cpu, 0x11718 if first == 1 else 0x11728, 0x116b8)
        assert cpu.reg_read(UC_ARM_REG_R0) == second
        cpu.mem_write(0x20a08, struct.pack("<I", initial | 3))
        execute(cpu, 0x116b8, 0x116ec)
        assert cpu.mem_read(0x20a08, 4) == struct.pack("<I", initial | first)
        assert reads == [(0x11704, 0x70, 4)]
    print("Isolated RTC selector checked both bit-24 branches and complementary masks.")


if __name__ == "__main__":
    if len(sys.argv) == 2 and not sys.argv[1].startswith("-"):
        check_rtc_selector(Path(sys.argv.pop()))
    unittest.main()
