"""Distinguish the modeled early register latch from later synthetic I2C line samples."""

from pathlib import Path
import struct
import sys
from unittest.mock import patch

import check_kernel_network_boot as boot
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_SP,
)
from check_provider_i2c import execute, mapping


def check_boot_latch(kernel, firmware):
    original = boot.map_boot_board
    stores = []

    def record(cpu, access, address, size, value, data):
        assert address == 0xC0000128 and size == 1
        stores.append((cpu.reg_read(boot.UC_ARM_REG_PC), value))

    def observe(cpu, *args, **kwargs):
        original(cpu, *args, **kwargs)
        cpu.hook_add(boot.UC_HOOK_MEM_WRITE, record, begin=0xC0000128, end=0xC0000128)

    with patch.object(boot, "map_boot_board", observe):
        boot.run_kernel_network_boot(kernel, boot.produce_board_page(firmware, 0x1B1C, 0), "eeprom")
    assert stores == [(0x2002680C, 0x30), (0x20026824, 0xB0), (0x20026830, 0x30)]
    print("Verified early kernel register stores at 0xc0000128 ending in 0x30.")


def check_engine(image):
    cpu = mapping(image, 9)
    engine = 0x1000100
    cpu.mem_write(engine, struct.pack("<I", 2))
    cpu.reg_write(UC_ARM_REG_R6, engine)
    cpu.reg_write(UC_ARM_REG_R7, 2)
    reads = []
    values = {0x1E8: 0, 0x120: 8}

    def read(machine, offset, size, data):
        assert size == 1
        reads.append((machine.reg_read(boot.UC_ARM_REG_PC), offset))
        return values[offset]

    def reject(*args):
        raise AssertionError("Unexpected store before engine decision")

    cpu.mmio_map(0x1F10000, 4096, read, None, reject, None)
    triplet = [(0x100F0, 0x1E8), (0x100F4, 0x120), (0x10094, 0x128)]
    for samples in ((0x30,), (0x31,), (0x32,), (0x33, 0x30), (0x33, 0x33)):
        reads.clear()
        # The stop PC changes between scenarios, so discard earlier translated blocks.
        cpu.ctl_flush_tb()
        values[0x128] = samples[0]
        if len(samples) == 2:
            execute(cpu, 0x13730, 0x13788)
            values[0x128] = samples[1]
            start = 0x13788
        else:
            start = 0x13730
        target = 0x13B70 if samples[-1] == 0x33 else 0x137A8
        execute(cpu, start, target)
        assert reads == triplet * len(samples)
    print("Verified both stock engine checks with four steady inputs and a falling line sample.")


def check_cache_loop(image):
    """Exercise loop edges separately. Do not complete an EEPROM or sleep operation."""
    cpu = mapping(image, 25)
    offsets = []
    for offset in range(0, 256, 8):
        if offset == 0:
            execute(cpu, 0x174F0, 0x24C54)
        else:
            # This is the offset-advance block. No service return is synthesized.
            execute(cpu, 0x1758C, 0x24C54)
        assert cpu.reg_read(UC_ARM_REG_R10) == 3
        assert cpu.reg_read(UC_ARM_REG_R7) == offset
        assert cpu.reg_read(UC_ARM_REG_LR) == 0x17530
        pointer = cpu.reg_read(UC_ARM_REG_R3)
        offsets.append(cpu.mem_read(pointer, 1)[0])
        sp = cpu.reg_read(UC_ARM_REG_SP)
        assert struct.unpack("<II", cpu.mem_read(sp, 8)) == (8, 0x625F8 + offset)
    assert offsets == list(range(0, 256, 8))
    cpu.ctl_flush_tb()
    execute(cpu, 0x1758C, 0x17598)
    assert cpu.reg_read(UC_ARM_REG_R7) == 256

    # Test a nonzero result at the comparison itself, then the separate delay-return block.
    cpu.reg_write(UC_ARM_REG_R0, 1)
    execute(cpu, 0x17530, 0x17A532C)
    assert cpu.reg_read(UC_ARM_REG_R0) == 50000 and cpu.reg_read(UC_ARM_REG_LR) == 0x17540
    assert cpu.reg_read(UC_ARM_REG_R9) == 1
    for remaining in (3, 2, 1):
        assert cpu.reg_read(UC_ARM_REG_R10) == remaining
        execute(cpu, 0x17540, 0x17500 if remaining > 1 else 0x17554)
        assert cpu.reg_read(UC_ARM_REG_R8) == 4 - remaining
    print("Verified 32 isolated EEPROM cache offsets and the three-attempt countdown.")


if __name__ == "__main__":
    from verify_processor_query import load_kernel

    path = Path(sys.argv[1])
    check_boot_latch(load_kernel(path), path)
    from firmware_integrity import APPLICATION_RECORD, ELF_SHA256, decode_payload, digest

    packed = path.read_bytes()
    size, stored = struct.unpack_from("<II", packed, APPLICATION_RECORD + 0x2C)
    elf = decode_payload(packed[APPLICATION_RECORD + 0x444:APPLICATION_RECORD + stored], size)
    assert digest(elf) == ELF_SHA256
    check_engine(elf)
    check_cache_loop(elf)
