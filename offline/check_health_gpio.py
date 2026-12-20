"""Exercise partition 14's dispatcher with two separate observed requests and synthetic reads."""

from pathlib import Path
import struct
import sys
import unittest

from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
)

from check_health_route import application
from check_provider_i2c import execute, mapping
from check_health_interface_trace import EXPECTED, load_rows

REQUEST = 0x1000100
RESULT = 0x1001000
LENGTH = 0x1001800
RETURN = 0x1003100
INDEXED = struct.pack("<III", 2785, 0, 128)


class GpioCalls(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.image = application(firmware)

    def invoke(self, request: bytes, samples: list[int], end: int = RETURN) -> bytes:
        guest = self.guest = mapping(self.image, 14)
        self.reads = []
        self.writes = []
        for register, address in ((UC_ARM_REG_R0, REQUEST), (UC_ARM_REG_R1, RESULT),
                                  (UC_ARM_REG_R2, LENGTH), (UC_ARM_REG_LR, RETURN)):
            guest.reg_write(register, address)
        guest.mem_write(REQUEST, request)
        guest.mem_write(RESULT - 1, b"\xa5" * 517)

        def read(cpu, offset, width, data):
            self.reads.append((cpu.reg_read(UC_ARM_REG_PC), offset, width))
            return samples[len(self.reads) - 1]

        def write(cpu, offset, width, value, data):
            self.writes.append((cpu.reg_read(UC_ARM_REG_PC), offset, width, value))

        guest.mmio_map(0x1F00000, 4096, read, None, write, None)
        execute(guest, 0x104C4, end, 9000)
        self.assertEqual(guest.mem_read(REQUEST, len(request)), request)
        self.assertEqual(guest.mem_read(LENGTH, 4), struct.pack("<I", 515))
        self.assertEqual(guest.mem_read(RESULT - 1, 1), b"\xa5")
        self.assertEqual(guest.mem_read(RESULT + 515, 1), b"\xa5")
        return bytes(guest.mem_read(RESULT, 515))

    def test_only_index_bits_vary(self) -> None:
        reply = self.invoke(INDEXED, [index << 8 for index in range(128)])
        self.assertEqual(self.writes, [(0x10A68, 0xB8, 2, 0)])
        self.assertEqual(self.reads, [(0x10A78, 0xB8, 2)] * 128)
        self.assertEqual(reply, bytes(515))

    def test_low_bytes_reach_response(self) -> None:
        data = bytes((i * 3 + 7) % 256 for i in range(128))
        reply = self.invoke(INDEXED, [(i << 8) | b for i, b in enumerate(data)])
        self.assertEqual(reply, bytes(3) + data + bytes(515 - 131))

    def test_mismatch_reaches_delay_call(self) -> None:
        for first_wrong in (0, 1, 63, 127):
            with self.subTest(index=first_wrong):
                samples = [index << 8 for index in range(first_wrong)] + [0xFFFF if first_wrong == 0 else 0]
                self.invoke(INDEXED, samples, 0x10A90)
                self.assertEqual(len(self.reads), first_wrong + 1)
                self.assertEqual(self.guest.reg_read(UC_ARM_REG_R0), 50000)

    def test_retry_restarts_at_zero_and_replaces_partial_reply(self) -> None:
        """Resume at the caller after each delay. No elapsed time or kernel return is inferred."""
        failed = [0xAA, 0x1BB, 0]
        data = bytes(range(128))
        matched = [(index << 8) | value for index, value in enumerate(data)]
        partial = self.invoke(INDEXED, failed + [0, 0] + matched, 0x10A90)
        self.assertEqual(partial[3:5], b"\xaa\xbb")
        self.assertEqual(self.guest.reg_read(UC_ARM_REG_R0), 50000)
        execute(self.guest, 0x10A94, 0x10A90, 100)
        self.assertEqual(self.guest.reg_read(UC_ARM_REG_R0), 50000)
        self.assertEqual(self.guest.mem_read(RESULT + 3, 2), b"\x00\xbb")
        execute(self.guest, 0x10A94, RETURN, 9000)
        self.assertEqual(self.writes, [(0x10A68, 0xB8, 2, 0)] + [(0x10A9C, 0xB8, 2, 0)] * 2)
        self.assertEqual(self.reads, [(0x10A78, 0xB8, 2)] * (len(failed) + 2 + len(matched)))
        self.assertEqual(self.guest.mem_read(RESULT - 1, 517), b"\xa5" + bytes(3) + data + bytes(384) + b"\xa5")
        self.assertEqual(self.guest.mem_read(LENGTH, 4), struct.pack("<I", 515))
        self.assertEqual(self.guest.mem_read(REQUEST, len(INDEXED)), INDEXED)

    def test_health_request_uses_different_read(self) -> None:
        item = load_rows(EXPECTED)[-1]
        self.assertEqual(item["event"], "HEALTH GPIO request queued")
        for sample in (0, 0xA5, 0xFF):
            with self.subTest(sample=sample):
                reply = self.invoke(bytes.fromhex(item["payload"]), [sample])
                self.assertEqual(self.reads, [(0x100F4, 0x40, 1)])
                self.assertFalse(self.writes)
                self.assertEqual(reply, bytes([0, sample]) + bytes(513))


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    firmware = Path(sys.argv.pop())
    unittest.main()
