"""Exercise the stock EEPROM request builder and I2C line checks on isolated mappings."""

import hashlib
from pathlib import Path
import struct
import sys

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R10, UC_ARM_REG_SP,
)

from health_lifecycle import map_partition
from stock_tail import IMAGE_HASH


def mapping(image, partition):
    metadata = 0x16596FC
    partitions, = struct.unpack_from("<I", image, metadata + 4)
    machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    map_partition(machine, image, metadata - 0x3D85000, partitions, partition)
    machine.mem_map(0x1000000, 0x4000)
    machine.reg_write(UC_ARM_REG_SP, 0x1003000)
    return machine


def execute(machine, start, end, count=100):
    machine.emu_start(start, end, count=count)
    assert machine.reg_read(UC_ARM_REG_PC) == end, hex(machine.reg_read(UC_ARM_REG_PC))


def check_request(image):
    machine = mapping(image, 25)
    # Begin at the first cache-read argument setup, after semaphore acquisition.
    execute(machine, 0x174F0, 0x24C54)
    arguments = [machine.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)]
    assert arguments == [2, 0xA0, 1]
    assert machine.mem_read(machine.reg_read(UC_ARM_REG_R3), 1) == b"\0"
    sp = machine.reg_read(UC_ARM_REG_SP)
    size, destination, label, line = struct.unpack("<4I", machine.mem_read(sp, 16))
    assert (size, destination, line) == (8, 0x625F8, 168)
    assert machine.mem_read(label, 25) == b"eeprom/eeprom_cache_init\0"
    execute(machine, 0x24C54, 0x188223C, 10000)
    endpoint, request, length, reply = (machine.reg_read(reg) for reg in (
        UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
    assert machine.mem_read(endpoint, 11) == b"I2CService\0"
    assert length == 1116 and machine.reg_read(UC_ARM_REG_LR) == 0x24D1C
    assert struct.unpack("<I", machine.mem_read(machine.reg_read(UC_ARM_REG_SP), 4)) == (1032,)
    assert reply + 1032 == request
    check_payload(machine.mem_read(request, length))
    print("EEPROM_CALL", hex(request), length, hex(reply), 1032)


def check_payload(payload):
    assert len(payload) == 1116 and payload[:2] == bytes((0xE2, 4))
    if payload[1044:1067] == b"eeprom/eeprom_ack_poll\0":
        assert struct.unpack_from("<4I", payload, 4) == (2, 0xA0, 0, 0)
        assert struct.unpack_from("<I", payload, 1108) == (207,)
        return
    assert struct.unpack_from("<4I", payload, 4) == (2, 0xA0, 8, 1)
    assert payload[20] == 0 and payload[1044:1069] == b"eeprom/eeprom_cache_init\0"
    assert struct.unpack_from("<I", payload, 1108) == (168,)


def check_lines(image):
    machine = mapping(image, 9)
    assert machine.mem_read(0x54000, 4) == struct.pack("<I", 8)
    engine = 0x1000100
    machine.mem_write(engine, struct.pack("<I", 2))
    machine.reg_write(UC_ARM_REG_R5, engine)
    machine.reg_write(UC_ARM_REG_R6, 0x54000)
    machine.reg_write(UC_ARM_REG_R7, 0x1F1B001)
    machine.reg_write(UC_ARM_REG_R10, 0x1F10101)
    sample = 0

    def read(cpu, offset, width, _):
        assert offset == 0x128 and width == 1
        return sample

    writes = []

    def write(cpu, offset, width, value, _):
        writes.append((cpu.reg_read(UC_ARM_REG_PC), offset, width, value))

    machine.mmio_map(0x1F10000, 4096, read, None, write, None)
    for sample in range(256):
        # Execute the real predicate and branch. Stop before logging or later engine work.
        target = 0x10F0C if sample & 3 == 3 else 0x10E40
        execute(machine, 0x10E30, target)
        assert machine.reg_read(UC_ARM_REG_R0) == int(sample & 3 == 3)
    assert not writes
    for sample, target in ((0x30, 0x10E98), (0x31, 0x10EE4), (0x32, 0x10E98), (0x33, 0x10F0C)):
        execute(machine, 0x10E74, target)
        print("LINE_BRANCH", hex(sample), hex(target))
    # Independent call-site probe. Stop on entry to the delay routine.
    sample = 0x30
    execute(machine, 0x10EB8, 0x17A52F4)
    assert writes == [(0x101F4, 0x128, 1, 0)]
    assert machine.reg_read(UC_ARM_REG_R0) == 1 and machine.reg_read(UC_ARM_REG_LR) == 0x10200
    print("LINE_DELAY", hex(sample), "0x101f4", 0, "0x17a52f4", 1)


if __name__ == "__main__":
    image = Path(sys.argv[1]).read_bytes()
    assert hashlib.sha256(image).hexdigest() == IMAGE_HASH
    check_request(image)
    check_lines(image)
