"""Check the platform task and service call operands in the stock svcsHost partition."""

import hashlib
import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

from health_lifecycle import map_partition
from stock_tail import IMAGE_HASH


def check_platform_provider(image: bytes) -> None:
    """Execute argument preparation at both calls, stopping before each callee executes."""
    assert __debug__ and hashlib.sha256(image).hexdigest() == IMAGE_HASH
    offset = 0x16596fc
    translate = offset - 0x3d85000
    partitions, = struct.unpack_from("<I", image, offset + 4)
    count, table = struct.unpack_from("<II", image, offset + 8)
    record, = [translate + table + i * 64 for i in range(count)
               if struct.unpack_from("<I", image, translate + table + i * 64)[0] == 17]
    pathname, = struct.unpack_from("<I", image, record + 36)
    assert image[translate + pathname:image.index(0, translate + pathname)].endswith(b"\\svcsHost.elf")
    stack = 0x4000000

    def new_partition() -> Uc:
        """Load partition 17 with fresh data and a synthetic stack for a staged call."""
        machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        map_partition(machine, image, translate, partitions, 17)
        machine.mem_map(stack, 8192, 3)
        machine.reg_write(UC_ARM_REG_SP, stack + 8192)
        return machine

    initial = new_partition()
    initial.emu_start(0x10070, 0x1780a6c, count=120000)
    assert initial.reg_read(UC_ARM_REG_PC) == 0x1780a6c
    assert initial.mem_read(0x1780a6c, 4) == struct.pack("<I", 0xef000000)
    assert (initial.reg_read(UC_ARM_REG_R0), initial.reg_read(UC_ARM_REG_R1)) == (1, 93)

    cpu = new_partition()
    registers = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
    cpu.emu_start(0x100a4, 0x15754, count=256)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x15754
    assert tuple(cpu.reg_read(register) for register in registers) == (127, 0x1125c, 0, 1024)
    frame = cpu.reg_read(UC_ARM_REG_SP)
    assert stack <= frame < stack + 8192
    name, output = struct.unpack("<II", cpu.mem_read(frame, 8))
    assert bytes(cpu.mem_read(name, 15)) == b"xeplat_service\0" and output == frame + 8
    cpu.emu_start(0x15440, 0x15450, count=8)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x15450
    name, handler, request_size, response_size = (cpu.reg_read(register) for register in registers)
    assert bytes(cpu.mem_read(name, 15)) == b"xeplat_service\0"
    assert (handler, request_size, response_size) == (0x155f8, 12, 40)


if __name__ == "__main__":
    check_platform_provider(Path(sys.argv[1]).read_bytes())
    print("Matched stock svcsHost task construction and service registration operands")
