"""Isolate partition 47's next input sequence in a scratch Unicorn address space."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0

from check_health_route import application
from check_provider_i2c import execute, mapping


def check_register_sequence(image, reload_word, cached, first, second):
    machine = mapping(image, 47)
    base = 0x2ceac
    machine.mem_write(base + 2972, struct.pack("<I", reload_word))
    machine.mem_write(base + 4, struct.pack("<I", cached))
    accesses = []

    def read(cpu, offset, size, data):
        accesses.append((cpu.reg_read(UC_ARM_REG_PC), offset, size, None))
        return {0x11c: first, 0xfc: second}[offset]

    def write(cpu, offset, size, value, data):
        accesses.append((cpu.reg_read(UC_ARM_REG_PC), offset, size, value))

    machine.mmio_map(0x1f00000, 4096, read, None, write, None)
    execute(machine, 0x134fc, 0x13550)
    original = first if reload_word else cached
    reads = [(0x1350c, 0x11c, 4, None)] if reload_word else []
    assert accesses == reads + [
        (0x13528, 0x11c, 4, original | 0x100),
        (0x1352c, 0xfc, 4, None),
        (0x13540, 0xfc, 4, second & ~0x100),
        (0x13548, 0x11c, 4, original),
    ]
    assert machine.mem_read(base, 8) == struct.pack("<II", second, original)
    assert machine.reg_read(UC_ARM_REG_R0) == 5
    assert machine.mem_read(0x13678, 20) == b"nvdimm_adr_mon_task\0"


if __name__ == "__main__":
    image = application(Path(sys.argv[1]))
    for reload_word in (0, 1):
        for first in (0xa040, 0xffffffff):
            for second in (0, 0x1ff):
                check_register_sequence(image, reload_word, 0x42, first, second)
    print("Checked eight isolated partition 47 sequences through the last observed store.")
