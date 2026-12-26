"""Isolated HEALTH CPU domain loop controls. These never feed the cold boot."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_SP,
)

from check_provider_i2c import execute, mapping
from firmware_integrity import APPLICATION_RECORD, ELF_SHA256, decode_payload, digest

TABLE = 0xD8EE0
ARGUMENTS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)


def check_selection(image, records, expected, result):
    """Stop at each native package call and skip only that call and the log sinks."""
    cpu = mapping(image, 8)
    table = bytearray(16 * 16)
    for index, target, enabled in records:
        struct.pack_into("<HH", table, index * 16 + 2, target, enabled)
    cpu.mem_write(TABLE, bytes(table))
    initial = cpu.reg_read(UC_ARM_REG_SP)
    start = 0x4061C
    for index, target in expected:
        execute(cpu, start, 0x5C808, 300)
        assert cpu.reg_read(UC_ARM_REG_LR) == 0x40674
        assert cpu.reg_read(UC_ARM_REG_R5) == index and cpu.reg_read(UC_ARM_REG_R6) == TABLE + index * 16
        assert [cpu.reg_read(r) for r in ARGUMENTS] == [target, 5, 1, 4]
        sp = cpu.reg_read(UC_ARM_REG_SP)
        data, label, value = struct.unpack("<3I", cpu.mem_read(sp, 12))
        assert data == sp + 8 and value == 1
        assert cpu.mem_read(label, 28) == b"cpu_wake_on_peci_workaround\0"
        cpu.reg_write(UC_ARM_REG_R0, result)
        execute(cpu, 0x40674, 0x9B1D0)
        assert cpu.reg_read(UC_ARM_REG_LR) == 0x40698
        message = cpu.mem_read(cpu.reg_read(UC_ARM_REG_R3), 64).split(b"\0")[0]
        assert (b"failed" if result else b"succeeded") in message
        start = 0x40698
    execute(cpu, start, 0x9B234, 300)
    assert cpu.reg_read(UC_ARM_REG_R5) == 16 and cpu.reg_read(UC_ARM_REG_LR) == 0x406C4
    assert cpu.reg_read(UC_ARM_REG_SP) == initial - 40
    assert cpu.mem_read(TABLE, len(table)) == table


def check_builder(image):
    """Run through packet assembly, skipping the log and lock calls. Stop before MMIO."""
    cpu = mapping(image, 8)
    sp = cpu.reg_read(UC_ARM_REG_SP)
    for target, tail in enumerate((0x42, 0x1F, 0xF8, 0xA5), start=0x30):
        cpu.reg_write(UC_ARM_REG_SP, sp)
        cpu.mem_write(sp, struct.pack("<3I", sp + 8, 0x40770, 1))
        for reg, value in zip(ARGUMENTS, (target, 5, 1, 4), strict=True):
            cpu.reg_write(reg, value)
        execute(cpu, 0x5C808, 0x9B1D0)
        assert cpu.reg_read(UC_ARM_REG_LR) == 0x5C880
        execute(cpu, 0x5C880, 0x321C4)
        assert cpu.reg_read(UC_ARM_REG_LR) == 0x5C8CC
        execute(cpu, 0x5C8CC, 0x5AB9C, 50000)
        assert cpu.reg_read(UC_ARM_REG_R5) == 10 and cpu.reg_read(UC_ARM_REG_R6) == 1
        buffer = cpu.reg_read(UC_ARM_REG_R7)
        assert buffer == cpu.reg_read(UC_ARM_REG_SP) + 48
        assert cpu.mem_read(buffer, 10) == bytes.fromhex("a50005010001000000") + bytes([tail])


def check(image):
    check_builder(image)
    check_selection(image, [], [], 5)
    # Vary both halfwords separately, include a non-Boolean gate and a high target byte.
    records = [(0, 0, 1), (1, 0x31, 0), (2, 0x130, 2), (15, 0x33, 1)]
    for result in (0, 5):
        check_selection(image, records, [(2, 0x30), (15, 0x33)], result)
    check_selection(image, [(i, 0x30 + i, 1) for i in range(16)], [(i, 0x30 + i) for i in range(16)], 5)
    print("Checked four isolated HEALTH domain scans and four native packet builds before MMIO.")


if __name__ == "__main__":
    packed = Path(sys.argv[1]).read_bytes()
    size, stored = struct.unpack_from("<II", packed, APPLICATION_RECORD + 0x2C)
    image = decode_payload(packed[APPLICATION_RECORD + 0x444:APPLICATION_RECORD + stored], size)
    assert __debug__ and digest(image) == ELF_SHA256
    check(image)
