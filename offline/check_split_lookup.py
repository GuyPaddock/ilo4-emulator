"""Exercise the reconstructed runtime lookup witness on two nonadjacent synthetic pages."""

from contextlib import redirect_stdout
from io import StringIO
import struct
import unittest

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM

from runtime_lookup import RuntimeLookup


class SplitLookup(unittest.TestCase):
    def setUp(self):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.guest = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x10000, 0x10000)
        self.cpu.mem_map(0x203B5000, 4096)
        self.cpu.mem_map(0xA0004000, 4096)
        self.guest.mem_map(0x4000, 8192)
        self.task, self.request = 0x10000, 0x11000

    def put(self, address, *words):
        self.cpu.mem_write(address, struct.pack(f"<{len(words)}I", *words))

    def prepare(self, offset):
        self.offset = offset
        self.local = 0x4000 + offset
        self.nested = self.local + 248
        stack = bytearray(8192)
        packet = b"procure name=MRFYIRAM\0"
        stack[offset+92:offset+92+len(packet)] = packet
        struct.pack_into("<4I", stack, offset, 65, self.local+92, len(packet), 0)
        struct.pack_into("<4I", stack, offset+32, 5, self.nested, 0, 0)
        struct.pack_into("<4I", stack, offset+248, 130, 0, 0, 0)
        self.guest.mem_write(0x4000, bytes(stack))
        self.cpu.mem_write(0x14000, bytes(stack[:4096]))
        self.cpu.mem_write(0x19000, bytes(stack[4096:]))
        self.put(0xA0004000, 0x12001)
        self.put(0x12010, 0x14FFE, 0x19FFE)
        self.put(self.task + 0x1EC, 0x4000, 0x6000)
        self.put(self.task + 0x78, 0x13000)
        self.put(self.task + 0x118, self.request)
        self.put(0x13038, 1, 0x13100, 1, 0)
        self.put(0x13100, 64)

    def capture(self):
        return RuntimeLookup.capture(self.cpu, self.guest, self.task, 0, self.local, 0x14000,
                                     45, "test", observe_cold_absence=True)

    def respond(self):
        self.put(0x13100, 65)
        self.put(0x13110, 0x13000)
        self.put(0x13120, 0x16000)
        self.put(0x16000, 4)
        self.put(0x16018, 0x67FF0000, 0x67FF3FFF)
        self.put(0x203B5674, 0x17000, 20)
        self.put(0x17000 + 19*20, 0, 0, 0x67FF0000, 0x67FF3FFF, 0x18000)
        self.cpu.mem_write(0x18000, b"MRFYIRAM\0")
        for i, value in enumerate((0, 0, 1024, 1)):
            position = self.offset + 16 + 4*i
            self.put((0x14000 if position < 4096 else 0x19000) + position % 4096, value)
        self.put(0x19000 + self.nested % 4096, 130, 1, 0, 1)
        self.put(self.request + 36, self.nested + 16)

    def test_observed_offsets_on_noncontiguous_pages(self):
        for offset in (0xFE8, 0xFBC, 0xFE0):
            with self.subTest(offset=offset):
                self.prepare(offset)
                lookup = self.capture()
                self.respond()
                reply = lookup.complete(self.cpu, self.task, self.request, 45)
                self.assertEqual((reply["response_word"], reply["cursor"]), (0, self.nested + 16))

    def test_invalid_translation_or_stale_guest_page(self):
        for descriptor in (0x19AAE, 0x14FFE, 0x1AFFE):
            self.prepare(0xFE8)
            self.put(0x12014, descriptor)
            with self.subTest(descriptor=descriptor), self.assertRaises(AssertionError):
                self.capture()

    def test_unrelated_writes_and_stale_cursor(self):
        for address in (0x14008, 0x19FF0, self.request + 36, 0x19000):
            self.prepare(0xFE8)
            lookup = self.capture()
            self.respond()
            self.put(address, 1)
            with self.subTest(address=address), self.assertRaises(AssertionError), redirect_stdout(StringIO()):
                lookup.complete(self.cpu, self.task, self.request, 45)


if __name__ == "__main__":
    unittest.main()
