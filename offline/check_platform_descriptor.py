"""Isolate the zero platform-table branch and the first UEFI call in stock HEALTH."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP

from check_health_route import application
from check_provider_i2c import execute, mapping
from retry_lookup import word


def check_descriptor(image, index):
    cpu = mapping(image, 8)
    base = 0x1000000
    sp = cpu.reg_read(UC_ARM_REG_SP)
    cpu.mem_write(sp + 5, b"\xa5\xa5\xa5")
    cpu.mem_write(0xd63f4, struct.pack("<I", base))
    if index:
        # Synthetic, distinct bases. Populate one pointer and two sentinel fields.
        cpu.mem_write(0xc305c, struct.pack("<I", base + 0x2000))
        cpu.mem_write(base + 0x1f4e, struct.pack("<HH", 1, index))
        cpu.mem_write(base + 4 * (1 + index), struct.pack("<I", 0x100))
        cpu.mem_write(base + 0x2100 + 89, b"\x03")
        cpu.mem_write(base + 0x2100 + 99, b"\x5a")
    else:
        assert word(cpu, 0xc305c) == 0
    # Start at the actual reload call, after the lock acquisitions. Stop at the next callee.
    execute(cpu, 0x6962c, 0x69654)
    assert cpu.reg_read(UC_ARM_REG_R0) == (base + 0x2100 if index else 0)
    assert cpu.mem_read(sp + 5, 3) == (b"\x01\xa5\x5a" if index else b"\xa5" * 3)
    execute(cpu, 0x69654, 0x645b8)
    assert cpu.reg_read(UC_ARM_REG_SP) == sp


def check_uefi_gate(image, flags):
    cpu = mapping(image, 8)
    # Model only the return from the first platform flag read in the load routine.
    cpu.reg_write(UC_ARM_REG_R0, flags)
    if flags & 2:
        execute(cpu, 0x64610, 0x6463c)
        assert cpu.mem_read(cpu.reg_read(UC_ARM_REG_SP) + 23, 1) == b"\x01"
    else:
        execute(cpu, 0x64610, 0x188223c)
        assert cpu.mem_read(cpu.reg_read(UC_ARM_REG_R0), 9) == b"uefi_api\0"
        assert cpu.reg_read(UC_ARM_REG_R2) == 292
        assert word(cpu, cpu.reg_read(UC_ARM_REG_R1)) == 1
        assert word(cpu, cpu.reg_read(UC_ARM_REG_SP)) == 152
    assert cpu.mem_read(0x11051c, 1)[0] == int(bool(flags & 2))


if __name__ == "__main__":
    image = application(Path(sys.argv[1]))
    for index in (0, 2):
        check_descriptor(image, index)
    for flags in (0, 2, 0xfd, 0xff):
        check_uefi_gate(image, flags)
    print("Both descriptor paths enter the load routine. Bit 1 changes its first UEFI query.")
