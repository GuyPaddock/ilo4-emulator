"""Compare the HEALTH processor-class service model with the pinned normal kernel."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_MEM_WRITE, UC_MODE_ARM, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_SP, UC_CPU_ARM_926, UC_CPU_ARM_1176)

from health_objects import processor_class

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "recovery"))
from firmware_integrity import IMAGE_SHA256, decode_payload


def verify_query(kernel: bytes, model: int | None) -> tuple[int, int]:
    """Execute the stock operation body with only its kernel bookkeeping reads modeled."""
    base = 0x20001000
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0x200BDFB4 - base + 8 * 30)
    assert (target, adapter, kind) == (0x200AB3AC, 7, 6)
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    if model is not None:
        cpu.ctl_set_cpu_model(model)
    cpu.mem_map(base, len(kernel), 5)
    cpu.mem_write(base, kernel)
    cpu.mem_map(0x203B5000, 4096, 3)
    cpu.mem_map(0x10000, 8192, 3)
    cpu.mem_write(0x203B5B4C, struct.pack("<I", 0x10400))
    cpu.reg_write(UC_ARM_REG_SP, 0x12000)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.reg_write(UC_ARM_REG_R0, 0x10800)
    cpu.reg_write(UC_ARM_REG_R1, 0x10000)
    stores = []

    def observe(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Separate service output from the two native stack frames."""
        if address < 0x11000 or address >= 0x12000:
            stores.append((address, size, value))

    cpu.hook_add(UC_HOOK_MEM_WRITE, observe)
    midr = cpu.cpr_read(15, 0, 0, 0, 0, 0, False)
    cpu.emu_start(target, 0x11000, count=256)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
    assert stores == [(0x10000, 4, processor_class(midr))]
    return midr, stores[0][2]


def main() -> None:
    """Check the stock image and report native results on three emulated processors."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    image = parser.parse_args().image.read_bytes()
    if not __debug__ or hashlib.sha256(image).hexdigest() != IMAGE_SHA256:
        parser.error("requires assertions and the archived stock v2.77 image")
    size, stored = struct.unpack_from("<II", image, 0xEF1B1C + 44)
    kernel = decode_payload(image[0xEF1F60:0xEF1B1C + stored], size)
    assert hashlib.sha256(kernel).hexdigest() == "8a4e00f26408179d38e9f3c83572bc3953175c05e1e363af0f62053cccd8e17d"
    for model in (None, UC_CPU_ARM_926, UC_CPU_ARM_1176):
        midr, result = verify_query(kernel, model)
        print(f"MIDR {midr:#010x} returned {result:#x}")


if __name__ == "__main__":
    main()
