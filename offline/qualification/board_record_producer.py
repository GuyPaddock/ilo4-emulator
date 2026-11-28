"""Replay stock board-record stores with a pinned footer and explicitly selected header."""

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_CPU_ARM_926

from verify_processor_query import IMAGE_SHA256


@dataclass(frozen=True)
class BoardHandoff:
    """RAM initialized by the two writer slices and the read-only source image."""

    page: bytes
    flash: bytes
    header_offset: int


def produce_board_page(path: Path, header_offset: int, auxiliary_word: int = 0x12345678) -> BoardHandoff:
    """Execute the two boot-record writers under declared board and reset inputs.

    Args:
        path: Pinned stock firmware package.
        header_offset: File offset of the selected boot header.
        auxiliary_word: Modeled value read from board register 0xa1001e74.

    Returns:
        The generated handoff page and its stock flash-bank input.
    """
    image = path.read_bytes()
    if hashlib.sha256(image).hexdigest() != IMAGE_SHA256:
        raise ValueError("board-record replay requires the archived stock image")
    raw_start = 0x1b1c
    flash_base = 0xf9000000
    boot_size = struct.unpack_from("<I", image, len(image) - 28)[0]
    assert boot_size == 65536 and len(image) - raw_start == 0x1000000
    boot = flash_base + len(image) - raw_start - boot_size
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.ctl_set_cpu_model(UC_CPU_ARM_926)
    cpu.mem_map(boot, boot_size, 5)
    cpu.mem_write(boot, image[-boot_size:])
    header = flash_base + header_offset - raw_start
    page_offset = (header & ~4095) - flash_base + raw_start
    cpu.mem_map(header & ~4095, 4096, 1)
    cpu.mem_write(header & ~4095, image[page_offset:page_offset + 4096])
    # Reuse the 128 MiB geometry. Revision, auxiliary register and boot counter are fixture inputs.
    cpu.mem_map(0xc0000000, 4096, 1)
    cpu.mem_write(0xc0000024, struct.pack("<I", 6))
    cpu.mem_write(0xc0000098, struct.pack("<II", 1234, 0))
    cpu.mem_map(0xa1001000, 4096, 1)
    cpu.mem_write(0xa1001e74, struct.pack("<I", auxiliary_word))
    ram = 0x20000000
    cpu.mem_map(ram, 4096, 3)
    cpu.mem_write(ram, bytes([0xa5]) * 4096)
    cpu.reg_write(UC_ARM_REG_R5, 0)
    cpu.reg_write(UC_ARM_REG_R6, 1)
    cpu.emu_start(boot + 0x19c, boot + 0x200, count=40000)
    assert cpu.reg_read(UC_ARM_REG_PC) == boot + 0x200
    assert struct.unpack("<7I", cpu.mem_read(ram, 28)) == (
        *struct.unpack_from("<II", image, len(image) - 16), 0, 0, 128 << 20, 1, auxiliary_word)
    assert bytes(cpu.mem_read(ram + 28, 4096 - 28)) == bytes(4096 - 28)
    cpu.reg_write(UC_ARM_REG_R5, header)
    cpu.emu_start(boot + 0x400, boot + 0x444, count=32)
    assert cpu.reg_read(UC_ARM_REG_PC) == boot + 0x444
    record = struct.unpack_from("<7I", image, header_offset + 32)
    assert struct.unpack("<9I", cpu.mem_read(ram + 32, 36)) == (
        record[1], record[2], record[6], header, record[0], record[4], 0, 1234, 0)
    return BoardHandoff(bytes(cpu.mem_read(ram, 4096)), image[raw_start:], header_offset)
