"""Check worker-created queues and deferred filesystem submissions in synthetic ARM memory."""

import struct
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc

from provider_syslog import QueueRegistration, ShortEvent, queue_region, referenced_queue_region, repost_label
from startup_region import StartupRegion


class WorkerQueueTests(unittest.TestCase):
    task, ns, slots = 0x10000, 0x11000, 0x12000
    table, storage, descriptor_page = 0x14000, 0x15000, 0x16000
    prefix, local = 0x2000000, 0x9100

    def put(self, address, *words):
        self.cpu.mem_write(address, struct.pack(f"<{len(words)}I", *words))

    def setUp(self):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.guest = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x10000, 0x10000)
        self.cpu.mem_map(0xA0004000, 4096)
        self.guest.mem_map(self.prefix + 0x9000, 8192)
        self.put(self.task + 0x78, self.ns)
        self.put(self.task + 0x1EC, 0xA000, 0xB000)
        self.put(self.ns + 0x38, 4, self.slots, 4, 0)
        self.put(0xA0004080, self.table | 1)
        self.put(self.table + 9 * 4, self.descriptor_page | 0xFFE)
        for handle, page in [(1, self.storage), (2, 0xB000)]:
            slot = self.slots + 64 * (handle - 1)
            self.put(slot, handle << 6 | 4)
            self.put(slot + 20, self.ns, page, page + 4095)
        self.put(self.slots + 128, 3 << 6 | 9)
        self.put(self.slots + 192, 4 << 6 | 9)
        self.events = [dict(event="initial task supervisor reply", operation=op, status=0, r3=h)
                       for op, h in [(19, 1), (93, 3), (85, 4)]]
        self.pages = {self.prefix + 0x9000: self.descriptor_page | 0xFFE}
        self.message = b"reglink name=observed_queue passwd=MessageQueue\0"
        self.guest.mem_write(self.prefix + 0xA100, self.message)
        self.put(self.descriptor_page + 256, 1, 0xA100, len(self.message), 0, 3, 1, 512, 0,
                 3, 3, 15680, 0, 67, 4, 247, 0, 128, 0, 0, 0)
        self.guest.mem_write(self.prefix + 0x9000, bytes(self.cpu.mem_read(self.descriptor_page, 4096)))

    def before(self):
        return queue_region(self.cpu, self.task, self.prefix, 1, 2, self.events, 0x10000, 0x20000)

    def test_reference_resolves_a_view_outside_the_local_handle_range(self) -> None:
        reference = self.slots + 4 * 64
        view = self.slots + 64
        self.put(self.ns + 0x38, 5, self.slots, 5, 0)
        self.put(reference, 5 << 6 | 1)
        self.put(reference + 16, self.ns)
        self.put(reference + 32, view, reference, reference)
        self.put(view, 9947 << 6 | 4, reference)

        def resolve() -> StartupRegion:
            return referenced_queue_region(self.cpu, self.task, self.prefix, 1, 5, self.events,
                                           0x10000, 0x20000)

        self.assertEqual(resolve().destination, view)
        duplicate = self.slots + 5 * 64
        self.cpu.mem_write(duplicate, bytes(self.cpu.mem_read(view, 64)))
        self.put(duplicate + 4, reference + 64)
        for address, value in (
            (reference, 5 << 6 | 4), (reference + 16, self.ns + 64),
            (reference + 32, duplicate), (reference + 32, view + 4),
            (reference + 32, 0x20000), (view + 20, self.ns + 64),
            (reference + 36, 0), (reference + 40, 0), (view + 4, 0),
            (view + 48, self.slots), (view + 60, 1), (self.slots + 52, view),
            (self.slots + 24, 0x20000),
        ):
            original = bytes(self.cpu.mem_read(address, 4))
            self.put(address, value)
            with self.subTest(address=address, value=value), self.assertRaises(AssertionError):
                resolve()
            self.cpu.mem_write(address, original)
        self.assertEqual(resolve().destination, view)

    def bind(self):
        self.region = self.before()
        self.put(self.table + 11 * 4, self.storage | 0xFF2)
        self.put(self.slots + 52, self.slots + 64)
        self.put(self.slots + 64 + 48, self.slots)
        self.put(self.slots + 64 + 60, 1)

    def capture(self):
        return QueueRegistration.capture(self.cpu, self.guest, self.task, self.prefix,
                                         self.local, self.region, self.pages, self.events)

    def test_worker_uses_allocated_region_and_synchronization_handles(self):
        self.bind()
        result = self.capture()
        self.assertEqual(result.name, "observed_queue")
        self.assertEqual(result.packet.payload, self.message)
        self.assertEqual((result.source, result.mutex, result.ready), (1, 3, 4))
        self.assertEqual(result.before, self.cpu.mem_read(self.descriptor_page, 4096))

    def test_unallocated_or_previously_bound(self):
        self.events[0]["status"] = 1
        with self.assertRaises(AssertionError):
            self.before()
        self.events[0]["status"] = 0
        self.bind()
        with self.assertRaises(AssertionError):
            self.before()

    def test_mismatched_pages_handles_and_return_status(self):
        self.bind()
        for address in (self.table + 8, self.slots + 52, self.slots + 128,
                        self.slots + 192, self.descriptor_page + 0xFF0):
            original = bytes(self.cpu.mem_read(address, 4))
            self.put(address, 123)
            with self.subTest(field=address), self.assertRaises(AssertionError):
                self.capture()
            self.cpu.mem_write(address, original)
        self.events[-1]["status"] = 1
        with self.assertRaises(AssertionError):
            self.capture()

    def test_registration_payload_must_describe_a_queue(self):
        self.bind()
        self.guest.mem_write(self.prefix + 0xA100, b"wrong")
        with self.assertRaises(AssertionError):
            self.capture()

    def test_reject_foreign_region_or_out_of_range_physical_page(self):
        self.put(self.slots + 20, self.ns + 0x100)
        with self.assertRaises(AssertionError):
            self.before()
        self.put(self.slots + 20, self.ns)
        with self.assertRaises(AssertionError):
            queue_region(self.cpu, self.task, self.prefix, 1, 2, self.events,
                         self.storage, self.storage + 4095)

    def test_reject_duplicate_semaphore_and_completed_descriptor(self):
        self.bind()
        for offset, value in [(52, 3), (76, 1)]:
            address = self.descriptor_page + 256 + offset
            original = bytes(self.cpu.mem_read(address, 4))
            self.put(address, value)
            self.guest.mem_write(self.prefix + self.local + offset, struct.pack("<I", value))
            with self.subTest(offset=offset), self.assertRaises(AssertionError):
                self.capture()
            self.cpu.mem_write(address, original)
            self.guest.mem_write(self.prefix + self.local + offset, original)


class RepostTests(unittest.TestCase):
    def test_request_identity_and_capacity(self):
        path = b"i:/vol0/cfg\0"
        words = [0] * 18
        words[0], words[15], words[17] = 18, len(path), 28
        client = SimpleNamespace(path=path, header=struct.pack("<18I", *words),
                                 capacity=28, request_data=b"")
        self.assertEqual(repost_label(client, path, 18, 24), "partition 24 command 18")
        for actual, command in [(b"i:/vol0/tmp\0", 18), (path, 20)]:
            with self.assertRaises(AssertionError):
                repost_label(client, actual, command, 24)
        client.capacity = 128
        with self.assertRaises(AssertionError):
            repost_label(client, path, 18, 24)


class ShortEventTests(unittest.TestCase):
    def setUp(self):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x10000, 0x6000)
        origin, before = bytearray(4096), bytearray(4096)
        struct.pack_into("<4I", origin, 128, 129, 0x3100, 40, 0)
        struct.pack_into("<4I", before, 64, 1, 0x5100, 40, 0)
        origin[256:296] = bytes(range(40))
        self.transfer = ShortEvent(0x30003080, 0x12005040, 0x10080, 0x11040, 0x12000, 0x13000,
                                   0x14000, 0x15000, bytes(origin), bytes(before))
        self.cpu.mem_write(0x10000, bytes(origin))
        self.cpu.mem_write(0x11000, bytes(before))
        self.cpu.mem_write(0x11100, bytes(range(40)))
        for address, value in ((0x1104c, 40), (0x12024, 0x3090), (0x13024, 0x5050),
                               (0x14118, 0x12000), (0x14000, 58)):
            self.cpu.mem_write(address, struct.pack("<I", value))

    def test_copy_and_client_release(self):
        row = self.transfer.complete(self.cpu)
        self.assertEqual((row["client"], row["count"], row["saved_r0"]), (0x14000, 40, 58))

    def test_reject_stale_links_wrong_cursor_and_unrelated_page_changes(self):
        for address in (0x12028, 0x13028, 0x13024, 0x14118, 0x14158,
                        0x10010, 0x1104c, 0x1110c, 0x11fff):
            original = bytes(self.cpu.mem_read(address, 1))
            self.cpu.mem_write(address, b"\xff")
            with self.subTest(address=address), self.assertRaises(AssertionError):
                self.transfer.complete(self.cpu)
            self.cpu.mem_write(address, original)


class ContinuationTests(unittest.TestCase):
    def test_reject_mismatched_senders_queue_snapshots_usb_waits_and_deadlines(self):
        from check_provider_syslog_trace import captured, check_syslog, select

        previous, rows = captured()
        for name, field in [
            ("service queue registration reply", "cursor"),
            ("PJFS awaiting worker repost", "client"),
            ("single descriptor event transfer", "request"),
            ("event backlog checked", "waiting"),
            ("native semaphore wait on unowned object", "task"),
            ("USB register store pending", "pte"),
            ("pending EEPROM clocks", "i2c_deadline"),
        ]:
            row = select(rows, name)[0]
            row[field] += 1
            with self.subTest(field=field), self.assertRaises(AssertionError):
                check_syslog(previous, rows)
            row[field] -= 1


def check_usb_slice(path):
    """Follow the two stores into a write-only observer. Stop before the next service."""
    from check_provider_i2c import execute, mapping
    from firmware_integrity import APPLICATION_RECORD, ELF_SHA256, decode_payload, digest
    from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3

    packed = path.read_bytes()
    size, stored = struct.unpack_from("<II", packed, APPLICATION_RECORD + 0x2c)
    image = decode_payload(packed[APPLICATION_RECORD + 0x444:APPLICATION_RECORD + stored], size)
    assert digest(image) == ELF_SHA256
    cpu = mapping(image, 15)
    writes = []

    def record(machine, offset, width, value, data):
        writes.append((machine.reg_read(UC_ARM_REG_PC), offset, width, value))

    def reject_read(*args):
        raise AssertionError("Unexpected device read")

    cpu.mmio_map(0x1f13000, 4096, reject_read, None, record, None)
    # A sentinel distinguishes a dynamic argument from a fixed immediate handle.
    cpu.mem_write(0x74c68, struct.pack("<I", 0x5a5a))
    execute(cpu, 0x1a5e0, 0x1781190, count=12)
    assert writes == [(0x1a5e8, 4, 4, 0x1ff), (0x1a5f4, 12, 4, 0xffff01ff)]
    assert [cpu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)] == [0x5a5a, 0, 0]
    execute(cpu, 0x1781190, 0x1780a24, count=16)
    assert [cpu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3)] == [0x5a5a, 153, 0]
    assert len(writes) == 2 and cpu.mem_read(0x1780a24, 4) == struct.pack("<I", 0xef000000)
    print("Isolated USB slice reached operation 153 after two recorded stores and no device reads.")


if __name__ == "__main__":
    if len(sys.argv) == 2:
        check_usb_slice(Path(sys.argv.pop()))
    unittest.main()
