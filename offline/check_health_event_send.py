"""Isolate HEALTH's event client. Synthetic handles never enter the cold scheduler."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_SP,
)

from check_health_route import application
from check_provider_i2c import execute, mapping
from retry_lookup import word

CACHE = 0x1000100
GUARD = b"\xa5" * 4
LOOKUP = 0x7F3A8
SEND = 0x1780A24


def check_message(image: bytes, cached: bool, event: int) -> None:
    """A retry or a cached endpoint must submit exactly one 40-byte event descriptor."""
    guest = mapping(image, 8)
    sp = guest.reg_read(UC_ARM_REG_SP)
    payload = sp + 84
    endpoint = 97 if cached else 91
    guest.mem_write(payload - 4, GUARD * 12)
    guest.reg_write(UC_ARM_REG_R6, CACHE)
    guest.reg_write(UC_ARM_REG_R7, event)
    if cached:
        guest.mem_write(CACHE, struct.pack("<I", endpoint))
        execute(guest, 0x7E370, SEND, 500)
    else:
        execute(guest, 0x7E370, LOOKUP, 500)
        output = guest.reg_read(UC_ARM_REG_R0)
        assert output == guest.reg_read(UC_ARM_REG_SP) and word(guest, output) == 0
        assert guest.mem_read(guest.reg_read(UC_ARM_REG_R1), 10) == b"iLOEvents\0"
        guest.reg_write(UC_ARM_REG_R0, 138)
        execute(guest, LOOKUP + 4, 0x17A52F4)
        assert guest.reg_read(UC_ARM_REG_R0) == 5 and word(guest, CACHE) == 0
        # Resume at the delay return site. No timer or resource manager runs in this probe.
        execute(guest, guest.reg_read(UC_ARM_REG_LR), LOOKUP)
        assert guest.reg_read(UC_ARM_REG_R0) == output
        guest.mem_write(output, struct.pack("<I", endpoint))
        guest.reg_write(UC_ARM_REG_R0, 0)
        execute(guest, LOOKUP + 4, SEND, 500)
    assert word(guest, CACHE) == guest.reg_read(UC_ARM_REG_R0) == endpoint
    assert guest.reg_read(UC_ARM_REG_R1) == 152
    assert guest.reg_read(UC_ARM_REG_R2) == 0x178070C
    descriptor = guest.reg_read(UC_ARM_REG_R3)
    assert struct.unpack("<4I", guest.mem_read(descriptor, 16)) == (129, payload, 40, 0)
    message = struct.pack("<10I", 2, 0, 0, 0, 0, 0, 0, event, 0, 0)
    assert guest.mem_read(payload - 4, 48) == GUARD + message + GUARD


def check_reload_return(image: bytes, result: int) -> None:
    """Compare synthetic send results without assuming what a blocked task will resume with."""
    guest = mapping(image, 8)
    entry_sp = guest.reg_read(UC_ARM_REG_SP)
    execute(guest, 0x699C8, 0x7E320)
    assert guest.reg_read(UC_ARM_REG_LR) == 0x699D0
    assert guest.reg_read(UC_ARM_REG_R7) == 126
    cache = guest.reg_read(UC_ARM_REG_R6)
    assert cache == 0x14DD98
    # Omit the task-name lookup and log call. Keep the native caller frame and label operands.
    execute(guest, 0x7E344, 0x7E36C)
    guest.mem_write(cache, struct.pack("<I", 91))
    execute(guest, 0x7E370, SEND, 500)
    assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (91, 152)
    guest.reg_write(UC_ARM_REG_R0, result)
    execute(guest, SEND + 4, 0x9B3A8)
    assert guest.reg_read(UC_ARM_REG_R0) == result
    label = word(guest, guest.reg_read(UC_ARM_REG_SP))
    assert guest.mem_read(label, 15) == b"iLOServiceSend("
    if result == 0:
        execute(guest, 0x9B3A8, 0x699D0)
        assert guest.reg_read(UC_ARM_REG_SP) == entry_sp and guest.reg_read(UC_ARM_REG_R0) == 0
    else:
        assert result == 58
        execute(guest, 0x9B3A8, 0x1780A6C, 500)
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (1, 93)
    assert word(guest, cache) == 91


if __name__ == "__main__":
    application_image = application(Path(sys.argv[1]))
    for warm in (False, True):
        for code in (126, 127):
            check_message(application_image, warm, code)
    print("Verified isolated event payloads and operation 152 after a retry and with an existing handle.")
    for status in (0, 58):
        check_reload_return(application_image, status)
    print("Verified isolated HEALTH return paths for synthetic event send results 0 and 58.")
