"""Check both observed owners of a PJFS reply buffer on synthetic mappings."""

import struct
import unittest

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0

from pjfs_receive import ClientSend, ServiceReceive, ServiceReply


class ReplyOwnership(unittest.TestCase):
    def put(self, address, value):
        self.cpu.mem_write(address, struct.pack("<I", value))

    def setUp(self):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x10000, 0x10000)
        self.cpu.mem_map(0x203B5000, 4096)
        self.cpu.mem_map(0xA0004000, 4096)
        self.put(0xA0004000, 0x12001)
        self.put(0x12010, 0x14FFE)
        self.cpu.reg_write(UC_ARM_REG_PC, 0x200B2FEC)
        self.cpu.reg_write(UC_ARM_REG_R0, 0x4100)
        self.current = 0x203B5B4C
        self.client = 0x10000
        self.worker = 0x11000
        self.put(0x15000 + 40, 0x16000)
        self.put(0x16000 + 40, 0x15000)

    def copy(self, owner, *, resumed=False, size=68, command=12):
        self.put(self.current, owner)
        page = bytes(4096)
        send = ClientSend(task=self.client, request=0x15000, descriptor=0x3100,
                          physical=0x13000, page=page, header=struct.pack("<I", command) + bytes(68),
                          resume=0, capacity=size, destination=0x4100,
                          buffers={0x4000: (0x14000, page)}, request_data=b"")
        receive = ServiceReceive(send, self.worker, 0x16000, 0x5100, 0x17000, page)
        reply = ServiceReply(receive, page, {}, size, {0x14000: page}, 0x3200,
                             mapped=2, resumed=resumed)
        return reply.backing(self.cpu, 0x4100)

    def test_client_can_copy_before_or_after_resume(self):
        for resumed in (False, True):
            self.assertEqual(self.copy(self.client, resumed=resumed, size=6), 0x14000)

    def test_worker_requires_paired_requests_before_resume(self):
        self.assertEqual(self.copy(self.worker), 0x14000)
        for kwargs in (dict(resumed=True), dict(size=6), dict(command=8)):
            with self.subTest(**kwargs), self.assertRaises(AssertionError):
                self.copy(self.worker, **kwargs)
        for request, peer in ((0x15000, 0x16000), (0x16000, 0x15000)):
            self.put(request + 40, 0)
            with self.subTest(request=request), self.assertRaises(AssertionError):
                self.copy(self.worker)
            self.put(request + 40, peer)

    def test_unrelated_task_and_modified_destination_are_rejected(self):
        with self.assertRaises(AssertionError):
            self.copy(0x18000)
        self.cpu.mem_write(0x14001, b"x")
        with self.assertRaises(AssertionError):
            self.copy(self.worker)


if __name__ == "__main__":
    unittest.main()
