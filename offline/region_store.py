"""Check the complete ARM store-multiple at the first access to a private queue page."""

from dataclasses import dataclass
import struct

from unicorn import Uc
from unicorn.arm_const import (
    UC_ARM_REG_PC, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R12,
)

STORE_PC = 0x1782B98
STORE_WORD = 0xE8A310E0  # STMIA r3!, {r5, r6, r7, r12}
REGISTERS = (UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R12)


@dataclass(frozen=True)
class RegionStore:
    """Predicted page and register writeback for exactly one stock ARM instruction."""

    address: int
    page: int
    physical: int
    expected: bytes

    @classmethod
    def capture(cls, guest: Uc, kernel: Uc, prefix: int, page: int, physical: int,
                address: int, size: int, value: int) -> "RegionStore":
        assert guest.reg_read(UC_ARM_REG_PC) == STORE_PC
        assert guest.mem_read(prefix + STORE_PC, 4) == struct.pack("<I", STORE_WORD)
        base = guest.reg_read(UC_ARM_REG_R3)
        assert address == prefix + base and size == 4 and address % 4 == 0
        assert page % 4096 == physical % 4096 == 0
        offset = address - page
        assert 0 <= offset <= 4096 - 16
        words = [guest.reg_read(register) for register in REGISTERS]
        assert words[0] == value
        predicted = bytearray(kernel.mem_read(physical, 4096))
        struct.pack_into("<4I", predicted, offset, *words)
        return cls(base, page, physical, bytes(predicted))

    def verify(self, guest: Uc, kernel: Uc) -> None:
        assert guest.reg_read(UC_ARM_REG_PC) == STORE_PC + 4
        assert guest.reg_read(UC_ARM_REG_R3) == self.address + 16
        assert kernel.mem_read(self.physical, 4096) == self.expected
        assert guest.mem_read(self.page, 4096) == self.expected
