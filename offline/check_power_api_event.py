"""Exercise the power API event exchange around the stock supervisor boundaries."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R5,
    UC_ARM_REG_R7, UC_ARM_REG_R10, UC_ARM_REG_SP,
)

from check_health_route import application
from check_power_service import arguments
from check_provider_i2c import execute, mapping

CREATE = 0x1780A6C
SEND = 0x1780A24
LOG = 0x7CCBC
CLEANUP = 0x17808FC
EVENT_SLOT = 0xB95E4
FIRST, SECOND = 226, 0x321  # The second handle is a synthetic sentinel.


def probe(image, reply_word, transport):
    cpu = mapping(image, 20)
    reg = cpu.reg_read
    frame = reg(UC_ARM_REG_SP)
    cpu.mem_write(EVENT_SLOT, struct.pack("<I", 58))
    cpu.reg_write(UC_ARM_REG_R7, EVENT_SLOT)
    cpu.reg_write(UC_ARM_REG_R10, 1)
    execute(cpu, 0x5E08C, CREATE)
    assert arguments(cpu)[:2] == (1, 58)
    # Model a pair of handles returned in the saved supervisor registers.
    cpu.reg_write(UC_ARM_REG_R0, 0)
    cpu.reg_write(UC_ARM_REG_R3, FIRST)
    cpu.reg_write(UC_ARM_REG_R5, SECOND)
    execute(cpu, CREATE + 4, LOG)
    assert struct.unpack("<II", cpu.mem_read(frame + 16, 8)) == (FIRST, SECOND)
    assert reg(UC_ARM_REG_LR) == 0x5E0C4
    execute(cpu, reg(UC_ARM_REG_LR), SEND, 2000)
    handle, operation, _, descriptor = arguments(cpu)
    assert (handle, operation) == (58, 152)
    words = struct.unpack("<12I", cpu.mem_read(descriptor, 48))
    assert words == (1, frame + 104, 40, 0, 66, SECOND, 0, 0, 128, 0, 0, 0)
    assert struct.unpack("<10I", cpu.mem_read(frame + 104, 40)) == (1, 0, 0, 0, 0, 0, 0, 1, 0, 0)
    # Vary the transport result independently of word one of descriptor three.
    cpu.mem_write(descriptor + 36, struct.pack("<I", reply_word))
    cpu.reg_write(UC_ARM_REG_R0, transport)
    execute(cpu, SEND + 4, LOG)
    assert reg(UC_ARM_REG_LR) == 0x5F030
    execute(cpu, reg(UC_ARM_REG_LR), LOG)
    assert reg(UC_ARM_REG_LR) == 0x5E220
    assert struct.unpack("<I", cpu.mem_read(frame + 24, 4))[0] == reply_word
    if reply_word:
        execute(cpu, reg(UC_ARM_REG_LR), SEND)
        assert (reg(UC_ARM_REG_R0), reg(UC_ARM_REG_R1), reg(UC_ARM_REG_R3), reg(UC_ARM_REG_R5)) == (FIRST, 153, 0, 0)
    else:
        execute(cpu, reg(UC_ARM_REG_LR), CLEANUP)
        assert (reg(UC_ARM_REG_R0), reg(UC_ARM_REG_LR)) == (FIRST, 0x5E234)


def check(image):
    for word in (0, 1, 2, 0x80000000, 0xFFFFFFFF):
        for status in (0, 58):
            probe(image, word, status)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    check(application(Path(sys.argv[1])))
    print("Checked ten isolated power event reply and transport combinations.")
