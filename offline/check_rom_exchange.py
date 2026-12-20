"""Isolated controls for the ROM reply and tasks scheduled through HEALTH wait 69."""

from dataclasses import replace
from pathlib import Path
import struct
import sys
import unittest

from unicorn import UC_ARCH_ARM, UC_MEM_READ_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
    UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9,
    UC_ARM_REG_R10, UC_ARM_REG_SP,
)

from check_event_buffers import TransferPages
from check_health_route import application
from check_provider_i2c import check_payload, execute, mapping
from log_queue_client import QueueClient
from rom_exchange import RomExchange, expected_page
from single_page_service import ServiceCopy


class RomReplyTests(TransferPages):
    resumed = 0x4000000
    payload = bytes((i * 7 + 19) % 256 for i in range(280))

    def setUp(self):
        super().setUp()
        self.put(self.client + 0x158, 21)
        self.put(self.client + 0x124, self.tx)
        self.put(0x203B5B4C, self.worker)
        self.put(self.first + 0x100, 145, 0x9200, 280, 0)
        self.cpu.mem_write(self.first + 0x200, self.payload)
        self.cpu.mem_write(self.source, b"\xA5" * 4096)
        self.put(self.source + 0x180, 145, 0xB200, 280, 0)
        self.watch = RomExchange(self.client, self.worker, self.tx, self.rx, 0xB180, 0x9100, self.first)
        self.watch.check_pair(self.cpu)
        for reg, value in ((UC_ARM_REG_PC, 0x200A38A8), (UC_ARM_REG_R6, self.tx), (UC_ARM_REG_R7, self.rx),
                           (UC_ARM_REG_R9, self.prefix + 0x9100), (UC_ARM_REG_R10, self.prefix + 0xB180)):
            self.cpu.reg_write(reg, value)
        self.copy = ServiceCopy.capture(self.cpu, UC_MEM_READ_UNMAPPED, self.prefix + 0xB180, 4,
                                        0x10000, 0x20000, {self.worker: 22, self.client: 47}, (22, 47, 280), True)

    def transfer(self):
        self.watch.capture(self.cpu, self.copy)
        self.put(self.rx + 36, 0x9110, 0)
        self.put(self.tx + 36, 0xB190, 0)
        self.put(self.client + 0x158, 0)
        self.put(self.client + 0x118, self.tx)
        self.put(self.source + 0x18C, len(self.payload))
        self.cpu.mem_write(self.source + 0x200, self.payload)
        self.copy.complete(self.cpu)

    def test_page_identity_survives_prefix_change(self):
        self.transfer()
        result = self.watch.complete(self.cpu, self.copy)
        self.assertEqual(result["prefix"], self.prefix)
        self.put(0xA0004100, self.table | 1)
        guest = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        guest.mem_map(0x1000, 4096)
        guest.mem_write(0x1000, struct.pack("<I", 0xE5901000))  # LDR r1, [r0]
        guest.mem_map(self.resumed + 0xB000, 4096)
        guest.mem_write(self.resumed + 0xB000, bytes(self.cpu.mem_read(self.source, 4096)))
        guest.reg_write(UC_ARM_REG_R0, self.resumed + 0xB204)
        events = []
        self.watch.observe_client(self.cpu, guest, self.resumed, events)
        self.assertFalse(self.watch.consumed)
        guest.emu_start(0x1000, 0x1004, count=1)
        self.assertTrue(self.watch.consumed)
        read, = events
        self.assertEqual((read["prefix"], read["offset"], read["size"]), (self.resumed, 4, 4))
        self.assertEqual(read["value"], int.from_bytes(self.payload[4:8], "little"))
        self.assertEqual(guest.reg_read(UC_ARM_REG_R1), read["value"])
        self.assertEqual(read["sha256"], result["sha256"])

    def test_reject_changed_page_and_unrelated_store(self):
        self.transfer()
        for offset in (0, 0x184, 0x1FF, 0x200, 0x317, 0x318, 0xFFF):
            addr = self.source + offset
            saved = bytes(self.cpu.mem_read(addr, 1))
            self.cpu.mem_write(addr, bytes([saved[0] ^ 1]))
            with self.subTest(offset=offset), self.assertRaises(AssertionError):
                self.watch.complete(self.cpu, self.copy)
            self.cpu.mem_write(addr, saved)
        self.watch.complete(self.cpu, self.copy)
        self.put(0xA0004100, self.table | 1)
        self.put(self.table + 11 * 4, self.second | 0xFFE)
        with self.assertRaises(AssertionError):
            self.watch.observe_client(self.cpu, self.cpu, self.resumed, [])

    def test_reject_cursor_mismatch_wrong_task_or_overlap(self):
        for field in ("sender", "receiver", "tx", "rx", "source", "destination"):
            with self.subTest(field=field), self.assertRaises(AssertionError):
                self.watch.capture(self.cpu, replace(self.copy, **{field: getattr(self.copy, field) + 4}))
        before = bytearray(self.cpu.mem_read(self.source, 4096))
        for offset in (0x170, 0x188, 0xF00):
            struct.pack_into("<I", before, 0x184, 0xB000 + offset)
            overlapping = replace(self.copy, output=self.source + offset,
                                  output_address=self.prefix + 0xB000 + offset)
            with self.subTest(offset=offset), self.assertRaises(AssertionError):
                expected_page(before, overlapping)


class StockWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = application(firmware)

    def test_stackvas_before_network_worker_creation(self):
        # Isolate the two callers of the 608-byte reader. Its return is synthetic.
        high = 1 << 31
        for status, left, right, lookup in (
            (0, 0, 0, True), (0, high, 0, True), (0, 0, high, True),
            (0, high - 1, high - 1, True), (0, high, high, False), (1, 0, 0, False),
        ):
            with self.subTest(status=status, left=left, right=right):
                guest = mapping(self.image, 2)
                execute(guest, 0x126A4, 0x100F4)
                record = guest.reg_read(UC_ARM_REG_R0)
                resume = guest.reg_read(UC_ARM_REG_LR)
                self.assertEqual(resume, 0x108EC)
                guest.mem_write(record, bytes(608))
                guest.mem_write(record + 16, struct.pack("<I", left))
                guest.mem_write(record + 312, struct.pack("<I", right))
                guest.reg_write(UC_ARM_REG_R0, status)
                execute(guest, resume, 0x188223C if lookup else 0x12628, 5000)
                stack = guest.reg_read(UC_ARM_REG_SP)
                first, = struct.unpack("<I", guest.mem_read(stack, 4))
                if lookup:
                    self.assertEqual(guest.mem_read(guest.reg_read(UC_ARM_REG_R0), 11), b"iLOService\0")
                    self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x1EEFC)
                    self.assertEqual((guest.reg_read(UC_ARM_REG_R2), first), (268, 268))
                    request = guest.reg_read(UC_ARM_REG_R1)
                    self.assertEqual(guest.mem_read(request, 4), struct.pack("<I", 29))
                    self.assertEqual(guest.mem_read(request + 11, 1), bytes([31]))
                else:
                    self.assertEqual(guest.mem_read(first, 15), b"VascomMsgSvcNw\0")
                    self.assertEqual(guest.reg_read(UC_ARM_REG_R1), 0x12570)
                    self.assertEqual(guest.reg_read(UC_ARM_REG_R3), 16384)

    def test_queue_conditional_store(self):
        for partition, name in ((36, "lcq_amail"), (37, "lcq_syslog")):
            for initial in (0, 1):
                with self.subTest(partition=partition, initial=initial):
                    guest = mapping(self.image, partition)
                    page = 0x1000000
                    guest.mem_write(page, b"\xa5" * 4096)
                    guest.mem_write(page + 32, struct.pack("<I", initial))
                    events = []
                    client = QueueClient(name, 1, 0, 0)
                    before = guest.mem_read(page, 4096)
                    if initial:
                        finish = client.observe_attach(guest, guest, page, page, events)
                    else:
                        with self.assertRaises(AssertionError):
                            client.observe_attach(guest, guest, page, page, events)
                    guest.reg_write(UC_ARM_REG_R0, page + 32)
                    guest.reg_write(UC_ARM_REG_R1, 1)
                    guest.reg_write(UC_ARM_REG_R2, 2)
                    execute(guest, 0x1782F3C, 0x1782F50)
                    if initial:
                        finish()
                        self.assertEqual(events[0]["name"], name)
                        self.assertEqual(guest.reg_read(UC_ARM_REG_R0), 0)
                    else:
                        self.assertEqual(guest.reg_read(UC_ARM_REG_R0), 1)
                        self.assertEqual(guest.mem_read(page, 4096), before)
                        self.assertFalse(events)

    def test_acknowledgement_builder(self):
        guest = mapping(self.image, 25)
        execute(guest, 0x175B8, 0x24C54)
        self.assertEqual(guest.reg_read(UC_ARM_REG_R5), 10)
        args = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
        self.assertEqual([guest.reg_read(reg) for reg in args], [2, 0xA0, 0, 0])
        execute(guest, 0x24C54, 0x188223C, 10000)
        endpoint, request, length, reply = (guest.reg_read(reg) for reg in args)
        self.assertEqual(guest.mem_read(endpoint, 11), b"I2CService\0")
        self.assertEqual(reply + 1032, request)
        packet = guest.mem_read(request, length)
        check_payload(packet)
        self.assertEqual(packet[1044:1067], b"eeprom/eeprom_ack_poll\0")
        for offset in (0, 4, 8, 12, 16, 1044, 1108):
            with self.subTest(offset=offset), self.assertRaises(AssertionError):
                changed = packet.copy()
                changed[offset] ^= 1
                check_payload(changed)


if __name__ == "__main__":
    firmware = Path(sys.argv.pop())
    unittest.main()
