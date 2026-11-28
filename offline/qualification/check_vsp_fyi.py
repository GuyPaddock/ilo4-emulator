"""Replay VSP's FYI scan from the register frame observed on its first FYI load."""

import hashlib
import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn import arm_const

from health_lifecycle import map_partition
from stock_tail import IMAGE_HASH


def check_vsp_scan(image: bytes) -> None:
    """Execute the stock scan and compare all FYI accesses through its status store."""
    assert __debug__ and hashlib.sha256(image).hexdigest() == IMAGE_HASH
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    offset = 0x16596fc
    partitions, = struct.unpack_from("<I", image, offset + 4)
    map_partition(cpu, image, offset - 0x3d85000, partitions, 16)
    base = 0x81000
    table = bytearray(16384)
    for slot, label in enumerate((b"22d46000", b"svcsILO", b"exit", b"backup", b"zlib")):
        start = 16 * slot + 4
        table[start:start + len(label)] = label
    original = table.copy()
    reads: list[tuple[int, int, int]] = []
    writes: list[tuple[int, int, int]] = []

    def read(machine: Uc, offset: int, size: int, data: object) -> int:
        """Read the shared table and record the offset, width and value."""
        value = int.from_bytes(table[offset:offset + size], "little")
        reads.append((offset, size, value))
        return value

    def write(machine: Uc, offset: int, size: int, value: int, data: object) -> None:
        """Apply the store to the same shared backing and retain its operands."""
        writes.append((offset, size, value))
        table[offset:offset + size] = value.to_bytes(size, "little")

    cpu.mmio_map(base, len(table), read, None, write, None)
    # The earlier startup code populated this inclusive region bound.
    cpu.mem_write(0x188c054, struct.pack("<I", base + len(table) - 1))
    cpu.reg_write(arm_const.UC_ARM_REG_CPSR, 0x80000010)
    registers = (0x84fff, 0, base, 0, 25003520, base, 121228, 25739348, 30, 0, 311948, 310760, 0)
    for index, value in enumerate(registers):
        cpu.reg_write(getattr(arm_const, f"UC_ARM_REG_R{index}"), value)
    cpu.reg_write(arm_const.UC_ARM_REG_SP, 310712)
    cpu.reg_write(arm_const.UC_ARM_REG_LR, 148048)
    cpu.emu_start(0x242f0, 0x24394, count=512)
    assert cpu.reg_read(arm_const.UC_ARM_REG_PC) == 0x24394
    expected = [(4, 1, 50)] * 2 + [(20, 1, 115)] * 2
    expected += [(offset, 1, value) for offset, value in enumerate(b"vcsILO\0", start=21)]
    assert reads == expected + [(20, 1, 115)]
    assert writes == [(16, 4, 0)] and table == original


if __name__ == "__main__":
    check_vsp_scan(Path(sys.argv[1]).read_bytes())
    print("Matched all VSP FYI accesses through the status store")
