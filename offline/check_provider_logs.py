"""Exercise all three native log initializers with explicitly synthetic open returns."""

from pathlib import Path
import struct
import sys
import unittest

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R5, UC_ARM_REG_SP

from check_health_route import application
from check_provider_i2c import execute, mapping
from pjfs_receive import ClientSend, ServiceReceive, ServiceReply
from provider_logs import LOGS, observe_log_opens


class LogStartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = application(firmware)

    def test_stackvas_poll_decision(self):
        # Start just after the native query. Stop before entering the sleep routine.
        for result, attempts, seconds in ((0, 2, 1), (0, 1, None), (1, 2, 5), (1, 1, 5),
                                           (0xffffffff, 2, None)):
            with self.subTest(result=result, attempts=attempts):
                guest = mapping(self.image, 2)
                count = guest.reg_read(UC_ARM_REG_SP) + 80
                guest.mem_write(count, struct.pack("<I", attempts))
                guest.reg_write(UC_ARM_REG_R0, result)
                execute(guest, 0x13CC0, 0x17A52F4 if seconds else 0x13FC0)
                self.assertEqual(guest.reg_read(UC_ARM_REG_R5), result)
                self.assertEqual(guest.mem_read(count, 4), struct.pack("<I", attempts - 1))
                if seconds:
                    self.assertEqual(guest.reg_read(UC_ARM_REG_R0), seconds)
                    self.assertEqual(guest.reg_read(UC_ARM_REG_LR), 0x13CF4 if seconds == 5 else 0x13CB4)

    def test_empty_read_does_not_count_an_unaligned_destination_page(self):
        # Exercise the completion checker with a separate, untouched, nonzero destination page.
        machine = mapping(self.image, 25)
        base = 0x1000000
        page = b"\xa5" * 4096
        client = ClientSend(base, base + 512, 0x1000, base + 4096, bytes(4096), bytes(72),
                            0x1780A28, 18, 0x2045, {0x2000: (base + 8192, page)}, b"")
        receive = ServiceReceive(client, base + 1024, base + 1536, 0x3000, base + 12288, bytes(4096))
        machine.mem_write(base + 8192, page)
        for address, value in ((base + 0x118, client.request), (base + 28, client.resume),
                               (client.request + 36, client.descriptor + 96),
                               (receive.request + 36, receive.descriptor + 96)):
            machine.mem_write(address, struct.pack("<I", value))
        expected = {base + 4096: bytearray(4096), base + 8192: bytearray(page)}
        transfer = ServiceReply(receive, bytes(4096), expected, 0, {}, 0x1080, mapped=2)
        self.assertEqual(transfer.completed(machine)["second_bytes"], 0)
        transfer.mapped = 3
        with self.assertRaises(AssertionError):
            transfer.completed(machine)
        transfer.mapped = 2
        machine.mem_write(base + 8192 + 0x45, b"\x00")
        with self.assertRaises(AssertionError):
            transfer.completed(machine)

    def test_call_and_return(self):
        # The open routine is skipped only in this isolated control.
        for index, name in enumerate(("iml", "gel", "ers")):
            for result in (0, 7, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF):
                with self.subTest(name=name, result=result):
                    guest = mapping(self.image, 25)
                    rows = []
                    observe_log_opens(guest, 0, 1, rows)
                    start = (0x16644, 0x1665C, 0x16674)[index]
                    base = 0x5E578
                    original = bytes(guest.mem_read(base, 84))
                    execute(guest, start, 0x17AE89C)
                    self.assertEqual(guest.reg_read(UC_ARM_REG_LR), LOGS[index].call + 4)
                    args, = rows
                    self.assertEqual(args["path"], f"i:/vol0/logs/{name}.log")
                    self.assertEqual((args["flags"], args["mode"]), (514, 511))
                    guest.reg_write(UC_ARM_REG_R0, result)
                    failed = result >= 0x80000000
                    execute(guest, guest.reg_read(UC_ARM_REG_LR), 0x17A25A0 if failed else 0x17AED24)
                    _, returned, branch = rows
                    self.assertEqual(returned["result"], result)
                    self.assertEqual(returned["sp"], args["sp"])
                    self.assertEqual(branch["sp"], guest.reg_read(UC_ARM_REG_SP))
                    self.assertEqual(branch["branch"], "error" if failed else "seek")
                    expected = bytearray(original)
                    offset = index * 28
                    extent = 4096 if index == 2 else 16384
                    struct.pack_into("<IIH", expected, offset, index, result, extent)
                    if index == 1:
                        struct.pack_into("<I", expected, offset + 12, 0x5E5E8)
                    struct.pack_into("<II", expected, offset + 16, extent * 4 // 5, 0)
                    expected[offset + 25:offset + 28] = b"\x01\0\0"
                    self.assertEqual(guest.mem_read(base, 84), expected)


if __name__ == "__main__":
    firmware = Path(sys.argv.pop())
    unittest.main()
