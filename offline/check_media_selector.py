"""Run the embedded-media status branch in isolation, stopping before either call."""

import struct
import sys
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP

from check_health_route import application
from check_provider_i2c import execute, mapping
from runtime_lookup import PHYSICAL_RESOURCES, launch_filenames


def sampled_page(image: bytes, partition: int, sample: int) -> tuple[Uc, list[tuple[int, int, int]]]:
    """Model only the local page. Its physical identity must be established separately."""
    guest = mapping(image, partition)
    accesses: list[tuple[int, int, int]] = []

    def read(cpu: Uc, offset: int, width: int, data: object) -> int:
        accesses.append((cpu.reg_read(UC_ARM_REG_PC), offset, width))
        return sample

    def reject(cpu: Uc, offset: int, width: int, value: int, data: object) -> None:
        raise AssertionError((offset, width, value))

    guest.mmio_map(0x1F00000, 4096, read, None, reject, None)
    return guest, accesses


def check(image: bytes, sample: int) -> None:
    """Supply a single halfword and verify the branch and prepared arguments."""
    guest, accesses = sampled_page(image, 7, sample)
    execute(guest, 0x14E08, 0x14E24)
    assert accesses == [(0x14E20, 0x74, 2)]
    assert guest.reg_read(UC_ARM_REG_R1) == 0x1F00074
    assert guest.reg_read(UC_ARM_REG_R0) == sample
    guest.emu_start(0x14E24, 0, count=2)
    target = guest.reg_read(UC_ARM_REG_PC)
    if sample & 0x100:
        assert target == 0x14E2C
        guest.emu_start(target, 0, count=10)
        assert guest.reg_read(UC_ARM_REG_PC) == 0x14E54
        argument, = struct.unpack("<I", guest.mem_read(guest.reg_read(UC_ARM_REG_SP), 4))
        assert argument == 0x14FDC and b"AC power lost" in guest.mem_read(argument, 68)
        assert guest.mem_read(0x78CEC + 92, 1) == b"\x01"
    else:
        assert target == 0x14E64
        guest.emu_start(target, 0, count=1)
        assert guest.reg_read(UC_ARM_REG_PC) == 0x14E68
        assert guest.reg_read(UC_ARM_REG_R0) == 1
        # Inspect the later message address separately. Do not bypass either intervening call.
        guest.emu_start(0x14E7C, 0, count=1)
        assert guest.reg_read(UC_ARM_REG_PC) == 0x14E80
        argument = guest.reg_read(UC_ARM_REG_R1)
        assert argument == 0x15028 and b"minimal self test" in guest.mem_read(argument, 32)
    assert len(accesses) == 1


def check_second_reader(image: bytes, sample: int) -> None:
    """Observe the conditional flag store even if the destination already holds one."""
    guest, accesses = sampled_page(image, 7, sample)
    flag = 0x7BAC0 + 552
    before = bytes(guest.mem_read(flag, 4))
    stores: list[tuple[int, int, int]] = []

    def observe(cpu: Uc, access: int, address: int, width: int, value: int, data: object) -> None:
        stores.append((cpu.reg_read(UC_ARM_REG_PC), width, value))

    guest.hook_add(UC_HOOK_MEM_WRITE, observe, begin=flag, end=flag + 3)
    execute(guest, 0x234FC, 0x23534)
    assert accesses == [(0x23524, 0x74, 2)]
    assert guest.reg_read(UC_ARM_REG_R2) == 0x1F00074
    assert stores == ([(0x23530, 4, 1)] if sample & 0x100 else [])
    assert guest.mem_read(flag, 4) == (struct.pack("<I", 1) if stores else before)


def check_reporting_label(image: bytes) -> None:
    """Check only the reporting call arguments in a separate virtual address space."""
    sample = 0x12340100
    guest, accesses = sampled_page(image, 45, sample)
    execute(guest, 0x6BD34, 0x6BD44)
    assert accesses == [(0x6BD38, 0x74, 4)]
    assert guest.reg_read(UC_ARM_REG_R2) == sample
    label = guest.reg_read(UC_ARM_REG_R1)
    assert label == 0x6BF98 and guest.mem_read(label, 14) == b"SYSBOOT: %08X\0"


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    stock = application(Path(sys.argv[1]))
    assert launch_filenames(stock)[7] == "embmedia.elf"
    assert PHYSICAL_RESOURCES["MR80000"][1:] == (0x80000000, 0x80000FFF)
    for value in (0, 0x100, 0xFEFF, 0xFFFF):
        check(stock, value)
        check_second_reader(stock, value)
    assert launch_filenames(stock)[45] == "json_dsp.elf"
    check_reporting_label(stock)
    print("Checked two isolated media readers with four halfwords and a separate SYSBOOT reporting argument.")
