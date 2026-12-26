"""Check stock HEALTH task entry and delay conversion without running a scheduler."""

from pathlib import Path
import struct
import sys

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP

from check_provider_i2c import execute, mapping
from firmware_integrity import APPLICATION_RECORD, ELF_SHA256, decode_payload, digest
from thermal_workers import SLEEP_ENTRY, STARTUP_CALLS, TIMER_CALL, check_tail, unused_tail


def check_growth() -> None:
    """Check observation rules with a synthetic namespace, never linked to cold startup."""
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0x1000, 0x4000)
    namespace, directory, leaf = 0x1000, 0x2000, 0x3000
    cpu.mem_write(namespace + 0x38, struct.pack("<6I", 40, 0x4000, 8, directory, 0, 32))
    cpu.mem_write(directory, struct.pack("<I", leaf))
    first = leaf + 32 * 64
    before = unused_tail(cpu, namespace, 4)
    assert before[-1] == first
    for index in range(4):
        slot = first + 64 * index
        cpu.mem_write(slot, struct.pack("<I", (41 + index) << 6 | 1))
        cpu.mem_write(slot + 16, struct.pack("<I", namespace))
    try:
        unused_tail(cpu, namespace, 4)
    except AssertionError:
        pass
    else:
        raise AssertionError("accepted records already in use")
    cpu.mem_write(namespace + 0x38, struct.pack("<I", 44))
    cpu.mem_write(namespace + 0x4C, struct.pack("<I", 36))
    handles = [41, 42, 43, 44]
    assert check_tail(cpu, namespace, before, handles)["handles"] == handles
    for address in (namespace + 0x38, namespace + 0x4C, directory, first + 64, first + 208):
        prior = bytes(cpu.mem_read(address, 4))
        cpu.mem_write(address, bytes(4))
        try:
            check_tail(cpu, namespace, before, handles)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"accepted changed namespace word at {address:#x}")
        cpu.mem_write(address, prior)


def check(image: bytes) -> None:
    """Run isolated entry and conversion controls against the stock application.

    Args:
        image: Digest-checked stock application ELF bytes.
    """
    # Each call is executed individually. No return or downstream execution is inferred.
    guest = mapping(image, 8)
    for caller, target in STARTUP_CALLS.items():
        execute(guest, caller, target, 1)
        assert guest.reg_read(UC_ARM_REG_LR) == caller + 4

    # Stop before each first callee. The stack belongs to the isolated mapping.
    for entry, callee, link, size in (
        (0x40538, 0x9B1D0, 0x40564, 68),
        (0x44AC8, 0x44A90, 0x44AE0, 36),
        (0x46434, 0x1782BFC, 0x46458, 64),
        (0x46570, 0x448E4, 0x465A0, 568),
        (0x50A00, 0x509BC, 0x50A14, 32),
        (0x4AC14, 0x7E490, 0x4AC3C, 64),
    ):
        guest = mapping(image, 8)
        initial = guest.reg_read(UC_ARM_REG_SP)
        execute(guest, entry, callee)
        assert guest.reg_read(UC_ARM_REG_LR) == link and guest.reg_read(UC_ARM_REG_SP) == initial - size
        saved, _, pc = struct.unpack("<III", guest.mem_read(initial - 12, 12))
        assert saved == initial and pc == entry + 12

    # Keep exact observations for fractional cases, including the half-second boundary.
    for delay, seconds, fraction in (
        (0, 0, 0), (1, 0, 4294), (500_000, 0, 2147483647), (999_999, 0, 4294963001),
        (1_000_000, 1, 0), (1_000_001, 1, 4294), (10_000_000, 10, 0), (0xFFFFFFFF, 4294, 4154500390),
    ):
        guest = mapping(image, 8)
        initial = guest.reg_read(UC_ARM_REG_SP)
        guest.reg_write(UC_ARM_REG_R0, delay)
        execute(guest, SLEEP_ENTRY, TIMER_CALL, 2000)
        assert guest.reg_read(UC_ARM_REG_R0) == initial - 28 and guest.reg_read(UC_ARM_REG_R1) == 0
        assert struct.unpack("<II", guest.mem_read(initial - 28, 8)) == (seconds, fraction)
    print("Checked six HEALTH worker prologues and eight native delay conversions.")


if __name__ == "__main__":
    packed = Path(sys.argv[1]).read_bytes()
    size, stored = struct.unpack_from("<II", packed, APPLICATION_RECORD + 0x2C)
    image = decode_payload(packed[APPLICATION_RECORD + 0x444:APPLICATION_RECORD + stored], size)
    assert __debug__ and digest(image) == ELF_SHA256
    check_growth()
    check(image)
