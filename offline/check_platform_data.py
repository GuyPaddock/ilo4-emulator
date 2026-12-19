"""Exercise the stock UEFI client's read length and reply handling on synthetic input."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R6, UC_ARM_REG_SP,
)

from check_health_route import application
from check_provider_i2c import execute, mapping
from platform_data import ReloadRpc
from platform_rpc import ARGUMENTS, word


def check_read_scope(image):
    """Reject unknown layouts and out-of-order reads without advancing the scan."""
    rpc = ReloadRpc(image, 1, "asm", 0)
    rpc.configure("retry")
    events = []
    request = bytearray(276)
    struct.pack_into("<II", request, 0, 0x800000, 64)
    request[9:12] = b"\x01\x0b\x01"
    request[272] = 0xee
    for index in (2, 4, 9, 10, 11, 272, 273):
        altered = request.copy()
        altered[index] ^= 1
        try:
            rpc.read_header(altered, events)
        except AssertionError:
            assert not events and rpc.index == 0 and not rpc.retried
        else:
            raise AssertionError(f"Unexpected request accepted at byte {index}")
    assert rpc.read_header(request, events)[0] == 1 and rpc.index == 0
    assert rpc.read_header(request, events) == b"\0" + b"\xff" * 64 and rpc.index == 1


def check_client(image, status):
    """Verify status propagation and ensure that errors leave the destination untouched."""
    guest = mapping(image, 46)
    target = 0x1000000
    guest.mem_write(target, b"\xa5" * 68)
    end = 0x1004000
    guest.reg_write(UC_ARM_REG_LR, end)
    for r, value in zip(ARGUMENTS, (1, 0x800000, target, 64), strict=True):
        guest.reg_write(r, value)
    execute(guest, 0x21f80, 0x188223c, 500)
    name, source, length, reply = (guest.reg_read(r) for r in ARGUMENTS)
    assert guest.mem_read(name, 11) == b"SpiService\0"
    assert guest.reg_read(UC_ARM_REG_LR) == 0x21f04
    assert length == 276 and word(guest, guest.reg_read(UC_ARM_REG_SP)) == 1032
    assert (word(guest, source), word(guest, source + 4)) == (0x800000, 64)
    payload = bytes(range(64))
    guest.mem_write(reply + 4, bytes([status]) + payload + b"\x5a" * 4)
    guest.reg_write(UC_ARM_REG_R0, 0)
    execute(guest, 0x21f04, end, 500)
    assert guest.reg_read(UC_ARM_REG_R0) == status
    assert guest.mem_read(target, 68) == (b"\xa5" * 64 if status else payload) + b"\xa5" * 4


def check_scan_progress(image):
    """At the read return site, simulate three errors followed by an empty header."""
    guest = mapping(image, 46)
    sp = guest.reg_read(UC_ARM_REG_SP)
    guest.mem_write(sp + 24, struct.pack("<II", 0x800000, 0x1000000))
    guest.mem_write(sp + 64, b"\xff" * 64)
    for status in (1, 1, 1, 0):
        guest.reg_write(UC_ARM_REG_R0, status)
        execute(guest, 0x10938, 0x10924, 50)
        assert word(guest, sp + 24) == (0x800000 if status else 0x810000)


def check_event_retry(image):
    """Exercise the real retry branches with an unbound endpoint and a failed lookup."""
    guest = mapping(image, 8)
    guest.reg_write(UC_ARM_REG_R6, 0x1000100)
    execute(guest, 0x7e388, 0x7f3a8)
    assert guest.mem_read(guest.reg_read(UC_ARM_REG_R1), 10) == b"iLOEvents\0"
    guest.reg_write(UC_ARM_REG_R0, 138)
    execute(guest, 0x7f3ac, 0x17a52f4)
    assert guest.reg_read(UC_ARM_REG_R0) == 5 and guest.reg_read(UC_ARM_REG_LR) == 0x7f390
    # Inspect the post-delay branch without claiming that this staged probe advanced time.
    execute(guest, 0x7f390, 0x7f3a8)
    assert guest.mem_read(guest.reg_read(UC_ARM_REG_R1), 10) == b"iLOEvents\0"


if __name__ == "__main__":
    image = application(Path(sys.argv[1]))
    check_read_scope(image)
    for status in (0, 1, 255):
        check_client(image, status)
    check_scan_progress(image)
    check_event_retry(image)
    print("Verified the UEFI read contract, same-address retries and the five-second event lookup branch.")
