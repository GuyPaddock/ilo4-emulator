"""Exercise the stock DHCPv6 board-counter readers with explicit register samples."""

import hashlib
import struct
import sys
from collections.abc import Sequence
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP, UC_CPU_ARM_926

from health_lifecycle import map_partition
from runtime_lookup import launch_filenames
from stock_tail import IMAGE_HASH


def check_clock_readers(image: bytes) -> None:
    """Check word order, retry on a high-word change, and native scaling for sample 4."""
    assert __debug__ and hashlib.sha256(image).hexdigest() == IMAGE_HASH
    assert launch_filenames(image)[3] == "dhcp6c.elf"
    metadata = 0x16596fc
    partitions, = struct.unpack_from("<I", image, metadata + 4)
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.ctl_set_cpu_model(UC_CPU_ARM_926)
    map_partition(cpu, image, metadata - 0x3d85000, partitions, 3)
    stack = 0x4000000
    cpu.mem_map(stack, 8192, 3)
    samples: list[tuple[int, int, int]] = []

    def read(machine: Uc, offset: int, size: int, data: object) -> int:
        """Reject any access outside the sequence specified for this example."""
        expected_offset, expected_size, value = samples.pop(0)
        assert (offset, size) == (expected_offset, expected_size)
        return value

    def reject_write(machine: Uc, offset: int, size: int, value: int, data: object) -> None:
        """A reader that writes the peripheral fails this check."""
        raise AssertionError(f"Unexpected board write at {offset:#x}")

    cpu.mmio_map(0x1f10000, 4096, read, None, reject_write, None)

    def invoke(entry: int, inputs: Sequence[tuple[int, int, int]]) -> int:
        """Run the stock reader to the supplied return address and combine its result words."""
        assert not samples
        samples.extend(inputs)
        cpu.reg_write(UC_ARM_REG_LR, stack)
        cpu.reg_write(UC_ARM_REG_SP, stack + 8192)
        cpu.emu_start(entry, stack, count=8192)
        assert not samples and cpu.reg_read(UC_ARM_REG_PC) == stack
        return cpu.reg_read(UC_ARM_REG_R1) << 32 | cpu.reg_read(UC_ARM_REG_R0)

    # Start after the mapping call, with the same board halfword used by the cold trace.
    samples.append((12, 2, 4))
    cpu.reg_write(UC_ARM_REG_SP, stack + 8192)
    cpu.emu_start(0x30e18, 0x30e48, count=8192)
    assert not samples and cpu.reg_read(UC_ARM_REG_PC) == 0x30e48
    assert struct.unpack("<I", cpu.mem_read(0x3d008, 4)) == (1000,)
    low = (0x88, 4, 123456)
    high = (0x8c, 4, 3)
    stable = [low, high, low, high]
    value = (3 << 32) + 123456
    assert invoke(0x30f4c, [low, high]) == value
    assert invoke(0x30f68, [(0x88, 4, 0xfffffffe), (0x8c, 4, 2), (0x88, 4, 7), high, low, high]) == value
    assert invoke(0x30fa8, stable) == value // 1000
    assert invoke(0x30fcc, stable) == value // 1000000

    # The DHCPv6 caller passes the raw result straight to a libc initializer.
    for low_word, high_word in ((0x80000000, 0xffffffff), (0x71234567, 0), (0xf1234567, 19)):
        cpu.reg_write(UC_ARM_REG_SP, stack + 8192)
        samples.extend([(0x88, 4, low_word), (0x8c, 4, high_word)])
        cpu.emu_start(0x10178, 0x10180, count=128)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x10180 and not samples
        assert struct.unpack("<3I", cpu.mem_read(0x17d8ec8, 12)) == (1, low_word & 0xffff, (low_word >> 16) & 0x7fff)


if __name__ == "__main__":
    check_clock_readers(Path(sys.argv[1]).read_bytes())
    print("Matched DHCPv6 raw and stable board reads and both scaled results")
