"""Exercise the fan worker's two platform record ranges on isolated HEALTH mappings."""

from pathlib import Path
import struct
import sys

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R5, UC_ARM_REG_R6

from check_health_route import application
from check_provider_i2c import execute, mapping
from runtime_lookup import launch_filenames

# Synthetic storage in the isolated runner. These addresses never enter the startup replay.
TABLE = 0x1000000
RECORDS = TABLE + 0x2000
RETURN = 0x40538


def check_ranges(image: bytes, first: int, second: int) -> None:
    """Check the loop's actual index order, base-offset translation and stop condition.

    Args:
        image: Stock application ELF.
        first: Number of synthetic records in the first range.
        second: Number of synthetic records in the second range.
    """
    guest = mapping(image, 8)
    guest.mem_write(0xD63F4, struct.pack("<I", TABLE))
    guest.mem_write(0xC305C, struct.pack("<I", RECORDS))
    # Make the index ranges disjoint and place the second one earlier in memory.
    guest.mem_write(TABLE + 0x1F46, struct.pack("<6H", 12, first, 4, second, 20, 0))
    indices = [*range(12, 12 + first), *range(4, 4 + second)]
    for index in indices:
        guest.mem_write(TABLE + 4 * index, struct.pack("<I", index * 256))
        guest.mem_write(RECORDS + index * 256, b"\xA5" * 192)
    observed: list[tuple[int, int]] = []

    def returned(machine: Uc, pc: int, width: int, data: object) -> None:
        """Observe the index and returned address before the native null test."""
        assert pc == 0x33174 and width == 4
        observed.append((machine.reg_read(UC_ARM_REG_R5), machine.reg_read(UC_ARM_REG_R0)))

    guest.hook_add(UC_HOOK_CODE, returned, begin=0x33174, end=0x33174)
    # Enter the worker helper with R0 zero. Stop before the next record family.
    guest.reg_write(UC_ARM_REG_R0, 0)
    execute(guest, 0x330C4, 0x331E8, 30000)
    assert guest.reg_read(UC_ARM_REG_R6) == len(indices)
    assert observed == [(i, RECORDS + index * 256) for i, index in enumerate(indices)]
    for index in indices:
        expected = bytearray(b"\xA5" * 192)
        expected[126:132] = bytes([1, 0, 0, 0, 0, 0])
        expected[169] = 0
        assert guest.mem_read(RECORDS + index * 256, 192) == expected
    guest.reg_write(UC_ARM_REG_R0, len(indices))
    guest.reg_write(UC_ARM_REG_LR, RETURN)
    execute(guest, 0x9DD0C, RETURN)
    assert guest.reg_read(UC_ARM_REG_R0) == 0


if __name__ == "__main__":
    assert __debug__
    image = application(Path(sys.argv[1]))
    assert launch_filenames(image)[20] == "pwrmgr.elf"
    for counts in ((0, 0), (1, 0), (0, 1), (2, 1), (1, 2)):
        check_ranges(image, *counts)
    print("Verified five isolated HEALTH record-range loops and out-of-range returns.")
