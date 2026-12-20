"""Exercise the STACKVAS caller and stock svcsILO handlers using synthetic inputs."""

from pathlib import Path
import struct
import sys
import unittest

from unicorn import UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import (
    UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10,
)

from check_event_buffers import TransferPages
from check_health_route import application
from check_provider_i2c import execute, mapping
from network_message import NetworkMessage, SIZE
from platform_rpc import PlatformRpc
from stack_naming import NetworkNaming, check_request


class NamingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = application(firmware)

    def test_both_name_fields_follow_handler_bytes(self):
        for label, expected in ((b"", b"ILO"), (b"Ea.st Test", b"ILOEa-st-Test"),
                                (b"xyz---", b"ILOxyz"), (b"0123456789abcdef", b"ILO0123456789ab")):
            with self.subTest(label=label):
                guest = mapping(self.image, 2)
                # Model the reader's return and stack bounds in this isolated call.
                task = 0x1000000
                guest.mem_write(task + 0x1EC, struct.pack("<II", task, task + 0x4000))
                guest.mem_map(0x200F1000, 4096)
                bank = bytearray(32768)
                bank[32] = len(label)
                bank[33:33 + len(label)] = label
                rpc = PlatformRpc(self.image, 1, "asm", 0)
                rpc.bind_asm(bytes(bank))
                watcher = NetworkNaming(guest, task, rpc.server, 0)
                watcher.bind(guest, guest, 0, task)
                execute(guest, 0x126A4, 0x100F4)
                record = guest.reg_read(UC_ARM_REG_R0)
                guest.mem_write(record, bytes(608))
                guest.reg_write(UC_ARM_REG_R0, 0)
                execute(guest, 0x108EC, 0x102A0, 50000)
                self.assertEqual(watcher.calls, [29, 1])
                target = bytearray(608)
                for offset in (0, 296):
                    target[19 + offset] = 128
                    target[124 + offset:124 + offset + len(expected)] = expected
                self.assertEqual(guest.mem_read(record, 608), target)
                self.assertEqual(rpc.server.mem_read(0x1000, len(bank)), bank)

    def test_rejects_unexpected_service_inputs(self):
        for command, lr, pos, limit in ((29, 0x1EEFC, 11, 31), (1, 0x1ED48, 264, 122)):
            packet = bytearray(268)
            packet[0], packet[pos] = command, limit
            self.assertEqual(check_request(packet, lr), command)
            for offset in (0, pos, 3 if command == 29 else 4):
                changed = packet.copy()
                changed[offset] ^= 1
                with self.subTest(command=command, offset=offset), self.assertRaises(AssertionError):
                    check_request(changed, lr)
            with self.assertRaises(AssertionError):
                check_request(packet, lr + 4)
            with self.assertRaises(AssertionError):
                check_request(packet[:-1], lr)


class NetworkTransferTests(TransferPages):
    """Use separate client/worker prefixes and noncontiguous simulated pages."""

    client_prefix = 0x4000000
    extra = 0x1A000

    def setUp(self):
        super().setUp()
        self.put(0xA0004100, self.table | 1)
        self.put(self.table + 12 * 4, self.extra | 0xFFE)
        self.payload = bytes(i % 251 for i in range(SIZE))
        self.references = {(self.client, 97): 123}

    def capture(self, operation):
        task = self.client if operation == 152 else self.worker
        self.put(0x203B5B4C, task)
        pair = self.tx, self.rx, self.client_prefix + 0xB180, self.prefix + 0x9100
        if operation == 66:
            pair = pair[1], pair[0], pair[3], pair[2]
        for reg, value in zip((UC_ARM_REG_R7, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_R10), pair):
            self.cpu.reg_write(reg, value)
        return NetworkMessage.capture(self.cpu, task, {self.client: 8, self.worker: 2},
                                      0x10000, 0x20000, operation, self.references)

    def fault(self, witness, pc, addr, physical, access=UC_MEM_READ_UNMAPPED):
        self.cpu.reg_write(UC_ARM_REG_PC, pc)
        self.assertEqual(witness.map_fault(self.cpu, addr, access, 4), physical)

    def test_direct_and_queued_receive_and_rejections(self):
        self.put(self.source + 0x180, 0, 256, 0, 0, 65, 0xB800, SIZE, 0, 145, 0xB800 - SIZE, SIZE, 0)
        self.put(self.first + 0x100, 4, 0x9EC4, SIZE, 0, 20, 0, 0, 0, 148, 0, 0, 0)
        self.cpu.mem_write(self.source + 0x800, self.payload)
        direct = self.capture(152)
        queued = self.capture(59)
        self.fault(queued, 0x200A38A0, self.client_prefix + 0xB180, self.source)
        for witness in (direct, queued):
            self.fault(witness, 0x200A38A8, self.prefix + 0x9100, self.first)
            self.fault(witness, 0x200B2FEC, self.prefix + 0xA000, self.second, UC_MEM_WRITE_UNMAPPED)
            self.assertEqual((witness.payload, witness.split), (self.payload, 316))
        self.put(self.source + 0x198, SIZE - 1)
        with self.assertRaises(AssertionError):
            self.capture(59)
        self.put(self.source + 0x198, SIZE)
        self.references.clear()
        with self.assertRaises(AssertionError):
            self.capture(152)

    def test_split_reply_preserves_surrounding_bytes_and_releases_client(self):
        self.put(self.first + 0x100, 145, 0xA100, SIZE, 0)
        self.put(self.source + 0x180, 145, 0xBF00, SIZE, 0)
        self.cpu.mem_write(self.second + 0x100, self.payload)
        witness = self.capture(66)
        self.fault(witness, 0x200A38A8, self.client_prefix + 0xB180, self.source)
        self.fault(witness, 0x200B2FE8, self.prefix + 0xA100, self.second)
        self.fault(witness, 0x200B2FEC, self.client_prefix + 0xC000, self.extra, UC_MEM_WRITE_UNMAPPED)
        self.put(self.rx + 36, 0x9110, 0)
        self.put(self.tx + 36, 0xB190, 0)
        self.put(self.client + 0x118, self.tx)
        self.put(self.source + 0x18C, SIZE)
        self.cpu.mem_write(self.source + 0xF00, self.payload[:256])
        self.cpu.mem_write(self.extra, self.payload[256:])
        self.assertEqual(witness.complete(self.cpu)["pages"], 4)
        self.put(self.client + 0x158, 21)
        with self.assertRaises(AssertionError):
            witness.complete(self.cpu)
        self.put(self.client + 0x158, 0)
        self.cpu.mem_write(self.extra + SIZE - 256, b"x")
        with self.assertRaises(AssertionError):
            witness.complete(self.cpu)


if __name__ == "__main__":
    firmware = Path(sys.argv.pop())
    unittest.main()
