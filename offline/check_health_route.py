"""Check the stock HEALTH branch destinations in isolated application mappings."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP)

from check_provider_i2c import execute, mapping
from firmware_integrity import APPLICATION_RECORD, ELF_SHA256, decode_payload, digest


def application(path):
    packed = path.read_bytes()
    size, stored = struct.unpack_from("<II", packed, APPLICATION_RECORD + 0x2c)
    image = decode_payload(packed[APPLICATION_RECORD + 0x444:APPLICATION_RECORD + stored], size)
    assert digest(image) == ELF_SHA256
    return image


def check_table(cpu):
    execute(cpu, 0x7c654, 0x7c67c)
    base = cpu.reg_read(UC_ARM_REG_R5)
    assert base == 0xd8784 and cpu.reg_read(UC_ARM_REG_R6) == 0x14dd8c
    assert cpu.reg_read(UC_ARM_REG_R1) == 107
    # Run just the label assignments, excluding the earlier and later calls.
    execute(cpu, 0x7c680, 0x7da78, 600)
    label, = struct.unpack("<I", cpu.mem_read(base + 4 * 96, 4))
    assert label == 0x7d85c and cpu.mem_read(label, 8) == b"Moonshot"
    print("HEALTH_FEATURE", 96, hex(label), bytes(cpu.mem_read(label, 64)).split(b"\0")[0])


def check_gate(image):
    for byte in (0, 1, 0xfe, 0xff):
        cpu = mapping(image, 8)
        # Synthetic completed feature initialization and one byte of the bitmap.
        cpu.mem_write(0x14dd8c, struct.pack("<I", 1))
        cpu.mem_write(0xd893c, bytes([byte]))
        reduced = bool(byte & 1)
        execute(cpu, 0x1547c, 0x1548c if reduced else 0x15574)
        assert cpu.reg_read(UC_ARM_REG_R0) == int(reduced)
        if reduced:
            # Inspect the separate exit site without executing the intervening services.
            execute(cpu, 0x1556c, 0x17a2c88)
            assert cpu.reg_read(UC_ARM_REG_R0) == 0
        execute(cpu, 0x155e8, 0x155f8 if reduced else 0x15798)
        if reduced:
            execute(cpu, 0x155f8, 0x155fc)
            assert b"no DRVTEMP" in cpu.mem_read(cpu.reg_read(UC_ARM_REG_R0), 52)
            execute(cpu, 0x15600, 0x1579c)
        print("HEALTH_GATE", hex(byte), hex(0x1548c if reduced else 0x15574),
              hex(0x1579c if reduced else 0x15798))


def check_service(image):
    cpu = mapping(image, 8)
    execute(cpu, 0x15578, 0x6ec88, 1)
    assert cpu.reg_read(UC_ARM_REG_LR) == 0x1557c
    # Start after the device readings initializer. Continue without stubs to the RPC.
    for start, dest, link in ((0x1557c, 0x6bea8, 0x15580), (0x6bea8, 0x6be00, 0x6bec4),
                              (0x6be00, 0x7fa68, 0x6be18), (0x7fa68, 0x188223c, 0x7faa8)):
        execute(cpu, start, dest, 600)
        assert cpu.reg_read(UC_ARM_REG_LR) == link
    name, payload, length, reply = (cpu.reg_read(reg) for reg in (
        UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
    sp = cpu.reg_read(UC_ARM_REG_SP)
    assert name == 0x7f930 and cpu.mem_read(name, 11) == b"iLOService\0"
    assert (length, payload, reply) == (268, sp + 272, sp + 4)
    assert cpu.mem_read(sp, 4) == struct.pack("<I", 268)
    assert cpu.mem_read(payload, 8) == struct.pack("<II", 7, 32)
    # The first caller's next instruction is the separate synchronization call.
    execute(cpu, 0x15580, 0x64408, 1)
    assert cpu.reg_read(UC_ARM_REG_LR) == 0x15584
    print("HEALTH_SERVICE", hex(name), 7, 32, length, hex(0x15580))


def check_fan_calls(image):
    for selector, destination in ((0, 0x17a54d8), (1, 0x17a5c90)):
        cpu = mapping(image, 8)
        # Check each call site independently. No assumed return from any callee.
        for site, target in ((0x15798, 0x4aec8), (0x1579c, 0x70434), (0x157a0, 0x56954),
                             (0x157a4, 0x438e4), (0x157a8, 0x3efac)):
            execute(cpu, site, target, 1)
            assert cpu.reg_read(UC_ARM_REG_LR) == site + 4
        cpu.mem_write(0x17d81dc, struct.pack("<I", selector))
        execute(cpu, 0x3efe4, destination)
        assert [cpu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                           UC_ARM_REG_R3)] == [127, 0x390d0, 0, 8192]
        name, slot = struct.unpack("<II", cpu.mem_read(cpu.reg_read(UC_ARM_REG_SP), 8))
        assert cpu.mem_read(name, 4) == b"fan\0" and slot == 0xc8ac4
        print("HEALTH_FAN_CALL", selector, hex(destination), hex(slot))


def check_platform_record(image):
    """Identify the signature and adjacent byte read without answering a service call."""
    cpu = mapping(image, 8)
    for start, offset in ((0x6be10, 32), (0x6be1c, 33), (0x6be28, 34)):
        execute(cpu, start, 0x7fa68)
        assert cpu.reg_read(UC_ARM_REG_R0) == offset
    for marker in (b"APM", b"XPM", b"AXM", b"APX"):
        for register, byte in zip((UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R0), marker, strict=True):
            cpu.reg_write(register, byte)
        if marker == b"APM":
            execute(cpu, 0x6be30, 0x7fa68)
            assert cpu.reg_read(UC_ARM_REG_R0) == 35
        else:
            execute(cpu, 0x6be30, 0x7fab8)
            assert (cpu.reg_read(UC_ARM_REG_R0), cpu.reg_read(UC_ARM_REG_R1)) == (32, ord("A"))
    for site, label in ((0x6bee0, b"Platdef change NVRAM ON flag to ONCE"),
                        (0x6bf18, b"Platdef set NVRAM ONCE used flag")):
        execute(cpu, site, site + 4, 1)
        assert cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), len(label)) == label
    execute(cpu, 0x64460, 0x64464, 1)
    slot = cpu.reg_read(UC_ARM_REG_R0)
    assert slot == 0xc8a6c
    execute(cpu, 0x64468, 0x6446c, 1)
    label = b"CreateBinarySemaphore(&fan_sem)"
    assert cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), len(label)) == label
    print("HEALTH_PLATFORM_RECORD", 32, 33, 34, "APM", 35, hex(slot))


if __name__ == "__main__":
    image = application(Path(sys.argv[1]))
    check_table(mapping(image, 8))
    check_gate(image)
    check_service(image)
    check_platform_record(image)
    check_fan_calls(image)
