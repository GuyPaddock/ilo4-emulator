"""Exercise stock UEFI catalog matching independently from the scheduled HEALTH replay."""

import ctypes
from pathlib import Path
import struct
import sys

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_SP

from check_health_event_send import LOOKUP, SEND
from check_health_route import application
from check_provider_i2c import execute, mapping
from fan_records import records_for_index
from fan_volume import FILE, ORIGIN, SECOND, VOLUME, FanVolume, lookup_samples, read_position
from platform_rpc import ARGUMENTS, word


def scan(image: bytes, volume: bytes, file: bytes) -> tuple[int, int, int, int, list[int]]:
    """Exercise the scanner in slices, omitting the board feature checks at entry and exit."""
    guest = mapping(image, 46)
    sp = guest.reg_read(UC_ARM_REG_SP)
    guest.mem_write(0x1000000, volume + file)
    guest.mem_write(sp, struct.pack("<II", 0x1000040, 0x1000048))
    guest.mem_write(0x1000030, b"\xA5" * 25)
    for reg, value in zip(ARGUMENTS, (0, 0x1000000, 0x1000010, 0x1000030), strict=True):
        guest.reg_write(reg, value)
    guest.reg_write(UC_ARM_REG_LR, 0x1004000)
    samples = lookup_samples(records_for_index())
    samples[0x800460] = bytes([255]) * 28
    reads = []

    def service(cpu: Uc, pc: int, size: int, data: object) -> None:
        name, src, length, dst = (cpu.reg_read(reg) for reg in ARGUMENTS)
        assert cpu.mem_read(name, 11) == b"SpiService\0" and cpu.reg_read(UC_ARM_REG_LR) == 0x21F04
        assert word(cpu, cpu.reg_read(UC_ARM_REG_SP)) == 1032
        pos, amount = read_position(bytes(cpu.mem_read(src, length)))
        reads.append(pos)
        block = samples.get(pos, bytes([255]) * 64)
        assert len(block) == amount
        cpu.mem_write(dst + 4, b"\0" + block)
        cpu.reg_write(UC_ARM_REG_R0, 0)
        cpu.reg_write(UC_ARM_REG_PC, 0x21F04)

    guest.hook_add(UC_HOOK_CODE, service, begin=0x188223C, end=0x188223C)
    execute(guest, 0x10854, 0x108A8)
    execute(guest, 0x10D0C, 0x10D20, 100000)
    execute(guest, 0x10D40, 0x1004000)
    return (guest.reg_read(UC_ARM_REG_R0), word(guest, 0x1000030), word(guest, 0x1000040),
            guest.mem_read(0x1000048, 1)[0], reads)


def check_scope(image: bytes) -> None:
    """Reject read address, length and command mutations without consuming records."""
    client = FanVolume(image, 1, ctypes.create_string_buffer(32768), 0)
    client.queries = 2
    client.response = bytes(152)
    packet = bytearray(276)
    packet[9:12] = b"\x01\x0b\x01"
    packet[272] = 0xEE
    for pos, n, catalog in ((0x800000, 64, True), (ORIGIN, 64, False)):
        struct.pack_into("<II", packet, 0, pos, n)
        for index in (0, 4, 9, 10, 11, 272, 273):
            altered = packet.copy()
            altered[index] ^= 1
            try:
                if catalog:
                    client.read_header(bytes(altered), [])
                else:
                    client.next_chunk(bytes(altered))
            except AssertionError:
                assert client.index == client.consumed == 0
                continue
            raise AssertionError((pos, index))
    assert client.next_chunk(bytes(packet)) == records_for_index()[:64]
    assert client.consumed == 64


def check_notification(image: bytes, status: int) -> None:
    """Isolate the locked call from the later event 126 sender and model one retry."""
    guest = mapping(image, 8)
    start = guest.reg_read(UC_ARM_REG_SP)
    execute(guest, 0x64A20, 0x7E3E4)
    assert guest.reg_read(UC_ARM_REG_LR) == 0x64A28
    cache = guest.reg_read(UC_ARM_REG_R6)
    assert cache == 0x14DD98 and word(guest, cache) == 0
    # Skip name lookup and logging only in this fixture.
    execute(guest, 0x7E408, 0x7E430)
    execute(guest, 0x7E434, LOOKUP, 500)
    payload = start - 156 + 84
    message = struct.pack("<10I", 4, 0, 0, 0, 0, 0, 0, 127, 0, 0)
    assert guest.mem_read(payload, 40) == message
    assert guest.mem_read(guest.reg_read(UC_ARM_REG_R1), 10) == b"iLOEvents\0"
    guest.reg_write(UC_ARM_REG_R0, 138)
    execute(guest, LOOKUP + 4, 0x17A52F4)
    assert guest.reg_read(UC_ARM_REG_R0) == 5 and word(guest, cache) == 0
    execute(guest, guest.reg_read(UC_ARM_REG_LR), LOOKUP)
    guest.mem_write(guest.reg_read(UC_ARM_REG_R0), struct.pack("<I", 91))
    guest.reg_write(UC_ARM_REG_R0, 0)
    execute(guest, LOOKUP + 4, SEND, 500)
    assert word(guest, cache) == guest.reg_read(UC_ARM_REG_R0) == 91
    assert guest.reg_read(UC_ARM_REG_R1) == 152
    descriptor = guest.reg_read(UC_ARM_REG_R3)
    assert struct.unpack("<4I", guest.mem_read(descriptor, 16)) == (129, payload, 40, 0)
    assert guest.mem_read(payload, 40) == message
    guest.reg_write(UC_ARM_REG_R0, status)
    execute(guest, SEND + 4, 0x9B3A8)
    assert guest.reg_read(UC_ARM_REG_R0) == status
    if status == 0:
        execute(guest, 0x9B3A8, 0x64A28)
        assert guest.reg_read(UC_ARM_REG_SP) == start and guest.reg_read(UC_ARM_REG_R0) == 0
    else:
        execute(guest, 0x9B3A8, 0x1780A6C, 500)
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (1, 93)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    image = application(Path(sys.argv[1]))
    assert scan(image, VOLUME, FILE) == (0, ORIGIN, 1008, 82, [0x800000, 0x800040, 0x800058])
    later = list(range(0x810000, 0x1000000, 65536))
    assert scan(image, SECOND[:16], FILE) == (3, 0, 0, 0, [0x800000, 0x800040, *later])
    assert scan(image, VOLUME, SECOND[16:]) == (3, 0, 0, 0, [0x800000, 0x800040, 0x800058, 0x800460, *later])
    check_scope(image)
    for status in (0, 58):
        check_notification(image, status)
    print("Checked the type-4 event 127 retry descriptor and two isolated send outcomes.")
    print("Verified UEFI scanner match, separate volume and file misses and fourteen rejected read mutations.")
