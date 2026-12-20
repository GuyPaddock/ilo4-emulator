"""Run the stock CHIF WHEA layout decision and record loop in isolated ARM fixtures."""

from pathlib import Path
import struct
import sys
import unittest

from unicorn import UC_ERR_READ_UNMAPPED, UcError
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R3, UC_ARM_REG_R7

from check_health_route import application
from check_provider_i2c import execute, mapping
from retry_lookup import word

ASM = 0x172000
STATE = 0x1000800
RECORDS = 0x95BEC


class LayoutTest(unittest.TestCase):
    image: bytes

    @classmethod
    def setUpClass(cls) -> None:
        cls.image = application(firmware)

    def setUp(self) -> None:
        self.guest = mapping(self.image, 11)
        self.guest.mem_map(ASM, 32768)
        self.guest.reg_write(UC_ARM_REG_R7, STATE)
        self.guest.mem_write(STATE + 36, struct.pack("<II", ASM, ASM + 32767))
        # Stage a populated feature cache. The real bit test at 0x54040 still runs.
        self.guest.mem_write(0xEC62C, struct.pack("<I", 1))

    def choose(self, offset: int, size: int, *, status: int = 0, feature: bool = False) -> None:
        self.guest.mem_write(ASM + 24, struct.pack("<II", offset, size))
        self.guest.mem_write(0x966E1, bytes([0x80 if feature else 0]))
        self.guest.reg_write(UC_ARM_REG_R0, status)
        execute(self.guest, 0x2CB3C, 0x2CE34, 300)

    def layout(self) -> tuple[int, int, int, int]:
        return tuple(word(self.guest, addr) for addr in (STATE + 16, STATE + 20, RECORDS, RECORDS + 4))

    def test_zero_fields_reproduce_unmapped_read(self) -> None:
        self.choose(0, 0)
        self.assertEqual(self.layout(), (0x50000, 4096, 0x1C2000, 4))
        with self.assertRaises(UcError) as error:
            execute(self.guest, 0x2CE58, 0x2CF54, 300)
        self.assertEqual(error.exception.errno, UC_ERR_READ_UNMAPPED)
        self.assertEqual(self.guest.reg_read(UC_ARM_REG_PC), 0x2CE74)
        self.assertEqual(self.guest.reg_read(UC_ARM_REG_R3), 0x1C2000)
        self.assertEqual(self.guest.mem_read(ASM, 32768), bytes(32768))

    def test_feature_15_changes_defaults_but_record_count_stays_four(self) -> None:
        self.choose(0, 0, feature=True)
        self.assertEqual(self.layout(), (0x2000, 0xE000, ASM + 0x2000, 4))

    def test_nonzero_uefi_result_uses_last_page(self) -> None:
        self.choose(0x1000, 2048, status=1)
        self.assertEqual(self.layout(), (0x7000, 4096, ASM + 0x7000, 4))

    def test_explicit_size_counts_full_kibibytes(self) -> None:
        self.choose(0x6000, 3071)
        self.assertEqual(self.layout(), (0x6000, 3071, ASM + 0x6000, 2))

    def test_header_range_check_uses_supplied_endpoint(self) -> None:
        self.guest.mem_write(ASM + 24, struct.pack("<II", 0x7000, 4096))
        self.guest.reg_write(UC_ARM_REG_R0, 0)
        execute(self.guest, 0x2CB3C, 0x2CBC4, 300)
        self.assertEqual(word(self.guest, RECORDS), 0)
        self.assertEqual(self.guest.reg_read(UC_ARM_REG_R3), 0x7000)

    def test_offset_only_preserves_header_and_repairs_record_metadata(self) -> None:
        self.choose(0x7000, 0)
        self.assertEqual(self.layout(), (0x7000, 4096, ASM + 0x7000, 4))
        for i, length in enumerate((1024, 1025)):
            record = ASM + 0x7000 + 1024 * i
            self.guest.mem_write(record, b"CPER")
            self.guest.mem_write(record + 20, struct.pack("<I", length))
            self.guest.mem_write(record + 115, b"\xff")
        expected = self.guest.mem_read(ASM, 32768)
        expected[0x7414:0x7418] = bytes(4)
        expected[0x7473] = 0xFC
        for pos in (0x7800, 0x7C00):
            expected[pos:pos + 4] = b"CPER"
        # Skip intervening service calls only here. The cold run executes them.
        execute(self.guest, 0x2CE58, 0x2CF54, 300)
        self.assertEqual(self.guest.mem_read(ASM, 32768), expected)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    firmware = Path(sys.argv.pop())
    unittest.main()
