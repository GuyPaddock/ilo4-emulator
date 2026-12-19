"""Check the two svcsILO constructor sites on an isolated copy of the stock mapping."""

import hashlib
from pathlib import Path
import struct
import sys

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP

from health_lifecycle import map_partition
from provider_tasks import CONSTRUCTORS, MONITOR, SERVICE, constructor
from stock_tail import IMAGE_HASH


def probe(image):
    assert hashlib.sha256(image).hexdigest() == IMAGE_HASH
    metadata = 0x16596FC
    partitions, = struct.unpack_from("<I", image, metadata + 4)
    for selector, target in enumerate(CONSTRUCTORS):
        machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        regions = map_partition(machine, image, metadata - 0x3D85000, partitions, 25)
        stack, = (r for r in regions if r["segment"] == 329 and r["mapped"] and r["permissions"] == 3)
        sp = stack["base"] + stack["length"] - 16
        stores = []

        def record(cpu, offset, size, value, data):
            stores.append((cpu.reg_read(UC_ARM_REG_PC), offset, size, value))

        def reject_read(*args):
            raise AssertionError("Unexpected monitor register read")

        machine.mmio_map(0x1F10000, 4096, reject_read, None, record, None)
        machine.mem_write(0x17D81DC, struct.pack("<I", selector))
        for start, launch in ((0x1F10C, MONITOR), (0x1F1AC, SERVICE)):
            # The second argument setup is independent of the first constructor's result.
            machine.reg_write(UC_ARM_REG_SP, sp if launch == MONITOR else sp - 40)
            machine.emu_start(start, target, count=32)
            assert machine.reg_read(UC_ARM_REG_PC) == target
            row = constructor(machine, 0, target, machine.reg_read(UC_ARM_REG_LR), 0)
            assert row["sp"] == sp - 40 and row["name"] == launch.name
            print("ISOLATED_MONITOR", selector, hex(target), row["name"], hex(row["entry"]),
                  row["priority"], row["stack"], hex(row["output"]))
        assert stores == [(0x1F124, 0x90, 2, 30000), (0x1F130, 0x96, 1, 1)]


if __name__ == "__main__":
    probe(Path(sys.argv[1]).read_bytes())
