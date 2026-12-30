"""Test notification ownership using archived identities in synthetic object tables."""

import struct
import unittest

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from check_volume_smif import EXPECTED, check_notification_route, load_rows
from peci_notification import NotificationRoute


class ReturnEndpoint(unittest.TestCase):
    """Model only the queue and object fields read by the observer."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.rows = load_rows(EXPECTED)[-1]["events"]
        cls.offer = check_notification_route(cls.rows)

    def put(self, address: int, value: int) -> None:
        """Store one synthetic kernel word.

        Args:
            address: Word address in the test machine.
            value: Unsigned field value.
        """
        self.cpu.mem_write(address, struct.pack("<I", value))

    def setUp(self) -> None:
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        offer = self.offer
        src, dst = offer["worker"], offer["task"]
        self.tasks = {src: 25, dst: 45}
        for row in self.rows:
            if row["event"] == "client bound to queued provider receive":
                self.tasks.setdefault(row["task"], 0)
        ref, peer, ep = offer["reference"], offer["record"], offer["object_link"]
        self.rx = offer["tx"]
        self.tx = 0x5000
        self.cpu.mem_map(0x1000, 0x5000)
        for page in {value & ~4095 for value in (src, dst, ref, peer, ep, self.rx)}:
            self.cpu.mem_map(page, 4096)
        self.put(src + 0x78, 0x1000)
        self.put(dst + 0x78, 0x2000)
        # A paged sender reference and an inline listener resolve independently.
        self.cpu.mem_write(0x1038, struct.pack("<4I", 192, 0, 128, 0x3000))
        self.put(0x3000, ref - 31 * 64)
        self.cpu.mem_write(0x2038, struct.pack("<4I", 96, ep - 84 * 64, 96, 0))
        self.put(ref, 160 << 6 | 1)
        self.put(ref + 16, 0x1000)
        self.put(ref + 32, peer)
        self.put(ep, 85 << 6 | 2)
        self.put(ep + 12, self.rx)
        self.put(ep + 16, peer)
        self.put(peer, 86 << 6 | 2)
        self.put(peer + 16, ep)
        self.put(dst + 0x158, 21)
        self.put(dst + 0x124, self.rx)
        self.put(dst + 0x90, 127)
        self.put(self.rx + 32, dst >> 9)
        self.put(self.rx + 40, 127)
        self.put(self.rx + 60, ep + 12)
        self.route = NotificationRoute.waiting(self.cpu, self.tasks, self.rows)
        self.put(ep + 12, 0)
        self.put(self.tx + 32, src >> 9)
        self.put(self.tx + 40, self.rx)
        self.put(self.rx + 40, self.tx)
        self.put(self.tx + 36, 0xED60)
        self.put(self.rx + 36, 0x5E18)
        for register, value in ((UC_ARM_REG_R7, self.tx), (UC_ARM_REG_R6, self.rx),
                                (UC_ARM_REG_R9, 0x1600ED60), (UC_ARM_REG_R10, 0x14005E18)):
            self.cpu.reg_write(register, value)

    def test_pair_retains_original_listener(self) -> None:
        pair = self.route.paired(self.cpu, self.offer["worker"], 160)
        self.assertEqual((pair["rx"], pair["receiver"]), (self.offer["tx"], self.offer["task"]))
        self.assertEqual((pair["endpoint"], pair["peer"]), (self.offer["object_link"], self.offer["record"]))

    def test_paired_request_is_no_longer_queued(self) -> None:
        with self.assertRaises(AssertionError):
            NotificationRoute.waiting(self.cpu, self.tasks, self.rows)

    def test_handle_from_other_schedule_is_rejected(self) -> None:
        with self.assertRaises(AssertionError):
            self.route.paired(self.cpu, self.offer["worker"], 236)

    def test_changed_ownership_or_cursor_is_rejected(self) -> None:
        for field in (self.route.reference + 16, self.route.reference + 32, self.route.peer + 16,
                      self.route.endpoint + 16, self.rx + 32, self.rx + 36, self.rx + 40,
                      self.tx + 32, self.tx + 36, self.tx + 40):
            with self.subTest(field=field):
                before = bytes(self.cpu.mem_read(field, 4))
                self.put(field, 0)
                with self.assertRaises(AssertionError):
                    self.route.paired(self.cpu, self.offer["worker"], 160)
                self.cpu.mem_write(field, before)


if __name__ == "__main__":
    unittest.main()
