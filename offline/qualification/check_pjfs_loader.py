"""Check the namespace and page-budget inputs selected by the PJFS partition loader."""

import argparse
import hashlib
import struct
from pathlib import Path

from unicorn.arm_const import (UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8,
                               UC_ARM_REG_R9, UC_ARM_REG_R10)

from stock_tail import IMAGE_HASH
from verify_processor_query import load_kernel, make_service_machine


def check_loader_inputs(image: bytes, kernel: bytes) -> None:
    """Execute metadata selection and both sides of the page-budget termination condition."""
    assert __debug__ and hashlib.sha256(image).hexdigest() == IMAGE_HASH
    cpu = make_service_machine(kernel, None)
    metadata = 0x3d85000
    file_offset = 0x16596fc
    data = image[file_offset:file_offset + 0x86000]
    cpu.mem_map(metadata, 0x86000, 1)
    cpu.mem_write(metadata, data)
    table = int.from_bytes(cpu.mem_read(metadata + 4, 4), "little")
    partition = table + 12 * 64
    assert cpu.mem_read(partition, 4) == struct.pack("<I", 0x21)

    def run(start: int, stop: int) -> None:
        """Require the original instructions to reach the specified boundary."""
        cpu.emu_start(start, stop, count=256)
        assert cpu.reg_read(UC_ARM_REG_PC) == stop

    cpu.reg_write(UC_ARM_REG_R0, metadata)
    cpu.reg_write(UC_ARM_REG_R1, 12)
    cpu.reg_write(UC_ARM_REG_R2, 0)
    cpu.reg_write(UC_ARM_REG_R3, 1)
    run(0x2008b79c, 0x2009584c)
    assert cpu.reg_read(UC_ARM_REG_R5) == partition and cpu.reg_read(UC_ARM_REG_R10) == 64
    # Carry an opaque nonzero page-source token across the unexecuted acquisition.
    cpu.reg_write(UC_ARM_REG_R0, 0x10800)
    cpu.mem_write(0x203b5670, struct.pack("<I", 0x10100))
    run(0x2008b8d8, 0x2009a3ec)
    assert tuple(cpu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R6)) == (0x10800, 4096, 64)
    # Constructor admission and page acquisition are outside this calculation.
    run(0x2009a428, 0x2009a46c)
    assert cpu.reg_read(UC_ARM_REG_R8) == 704

    # Resume after the mapping loop, with the original partition and table as inputs.
    cpu.reg_write(UC_ARM_REG_R5, partition)
    cpu.reg_write(UC_ARM_REG_R9, table)
    cpu.reg_write(UC_ARM_REG_R10, 0)
    cpu.mem_write(0x203b564c, struct.pack("<I", 12))
    run(0x2008b998, 0x2009584c)
    region = cpu.reg_read(UC_ARM_REG_R8)
    assert region == int.from_bytes(cpu.mem_read(table + 8, 4), "little") + 11 * 32
    assert cpu.mem_read(region + 12, 4) == struct.pack("<I", 61440)
    assert cpu.reg_read(UC_ARM_REG_R10) == cpu.reg_read(UC_ARM_REG_R7) == 0
    # Probe the loop predicate at the two adjacent counts, without granting any pages.
    for completed, stop in ((14, 0x2009584c), (15, 0x2008ba40)):
        cpu.reg_write(UC_ARM_REG_R10, completed)
        run(0x2008ba18, stop)
        assert cpu.reg_read(UC_ARM_REG_R10) == completed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    parser.add_argument("firmware", type=Path)
    args = parser.parse_args()
    check_loader_inputs(args.elf.read_bytes(), load_kernel(args.firmware))
    print("Matched PJFS constructor selector 64, 704-byte prefix and 15-page budget")
