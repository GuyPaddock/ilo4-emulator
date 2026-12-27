"""Exercise PJFS dispatch and result propagation with a synthetic worker record."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

from check_health_route import application
from check_provider_i2c import execute, mapping

WORKER, CONTEXT = 0x1000100, 0x1000500
HEADER = WORKER + 132
OUTPUT = WORKER + 204


def check(image: bytes, enabled: int, field: int, error: int) -> None:
    guest = mapping(image, 12)
    guest.mem_write(WORKER, struct.pack("<I", CONTEXT))
    guest.mem_write(CONTEXT + 20, struct.pack("<I", enabled))
    guest.mem_write(HEADER, struct.pack("<18I", 10, *([0] * 14), 20, 0, field))
    guest.mem_write(OUTPUT, b"!" * 16)
    guest.reg_write(UC_ARM_REG_R0, WORKER)
    # The stock initial data word used by the signed bounds check is zero.
    assert guest.mem_read(0x3C4EC + 60, 4) == bytes(4)
    if not enabled or field:
        execute(guest, 0x138E4, 0x13FC4)
        expected = 5 if not enabled else 22
    else:
        execute(guest, 0x138E4, 0x13C50)
        stack = guest.reg_read(UC_ARM_REG_SP)
        assert guest.reg_read(UC_ARM_REG_R0) == CONTEXT
        assert guest.reg_read(UC_ARM_REG_R1) == stack + 36
        assert guest.reg_read(UC_ARM_REG_R2) == HEADER + 12
        execute(guest, 0x13C50, 0x1DB18)
        assert guest.reg_read(UC_ARM_REG_R3) == 0
        execute(guest, 0x1DB18, 0x1DB84, 300)
        inner = guest.reg_read(UC_ARM_REG_SP)
        assert guest.reg_read(UC_ARM_REG_R3) == HEADER + 12
        assert guest.mem_read(inner, 12) == struct.pack("<3I", 1, 1, 2)
        # Inject only the failure outcome. Do not call the filesystem helper.
        guest.reg_write(UC_ARM_REG_R0, 0)
        guest.mem_write(inner + 712, struct.pack("<I", error))
        execute(guest, 0x1DB88, 0x13FC4)
        assert guest.reg_read(UC_ARM_REG_SP) == stack
        expected = 1 if error == 21 else error
    assert guest.mem_read(OUTPUT, 16) == struct.pack("<iiI", -1, -1, expected) + b"!" * 4


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    stock = application(Path(sys.argv[1]))
    for gate, field in ((0, 0), (1, 1), (1, 0xFFFFFFFF)):
        check(stock, gate, field, 0)
    for error in (2, 5, 20, 21, 22):
        check(stock, 1, 0, error)
    print("Checked three PJFS command 10 gate cases and five synthetic failure returns.")
