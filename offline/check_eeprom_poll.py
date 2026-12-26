"""Exercise svcsILO ACK polling with isolated, synthetic reply and sleep outcomes."""

from pathlib import Path
import struct
import sys

from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R5, UC_ARM_REG_SP,
)

from check_health_route import application
from check_provider_i2c import check_payload, execute, mapping


def poll(image: bytes, failures: int, transport_error: bool = False) -> None:
    """Drive the native caller until ACK exhaustion or the next operation's setup.

    A zero transport result lets the client read a synthetic response word. A
    nonzero transport result exercises the client's independent error branch.
    The test also returns directly from log and sleep calls.
    """
    guest = mapping(image, 25)
    sp = guest.reg_read(UC_ARM_REG_SP)
    registers = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
    execute(guest, 0x179C4, 0x175CC, 10000)
    for attempt in range(min(10, failures + 1)):
        # A former stop PC becomes executable on the next span. Discard cached
        # translations so Unicorn honors the new stop before any subsequent transfer.
        guest.ctl_flush_tb()
        assert guest.reg_read(UC_ARM_REG_R5) == 10 - attempt
        execute(guest, 0x175CC, 0x188223C, 10000)
        name, source, length, reply = (guest.reg_read(r) for r in registers)
        assert guest.mem_read(name, 11) == b"I2CService\0"
        assert reply + 1032 == source and guest.reg_read(UC_ARM_REG_LR) == 0x24D1C
        packet = guest.mem_read(source, length)
        check_payload(packet)
        assert packet[1044:1067] == b"eeprom/eeprom_ack_poll\0"
        failed = attempt < failures
        transport = int(failed and transport_error)
        # Leave zero in the reply for a transport error to distinguish the two paths.
        status = 29 if failed and not transport else 0
        guest.mem_write(reply, struct.pack("<I", status) + bytes(1028))
        guest.reg_write(UC_ARM_REG_R0, transport)
        if status == 29:
            execute(guest, 0x24D1C, 0x45148, 10000)
            assert guest.reg_read(UC_ARM_REG_LR) == 0x24D94
            assert struct.unpack("<I", guest.mem_read(guest.reg_read(UC_ARM_REG_SP) + 8, 4)) == (29,)
            execute(guest, 0x24D94, 0x175F0)
        else:
            execute(guest, 0x24D1C, 0x175F0, 10000)
        assert guest.reg_read(UC_ARM_REG_R0) == (12 if transport else status)
        if not failed:
            execute(guest, 0x175F0, 0x177D8)
            assert guest.reg_read(UC_ARM_REG_SP) == sp - 56
            return
        execute(guest, 0x175F0, 0x17A532C)
        assert guest.reg_read(UC_ARM_REG_LR) == 0x17600
        assert guest.reg_read(UC_ARM_REG_R0) == 5000
        if attempt < 9:
            execute(guest, 0x17600, 0x175CC)
    execute(guest, 0x17600, 0x179C8)
    assert guest.reg_read(UC_ARM_REG_R0) == 1 and guest.reg_read(UC_ARM_REG_SP) == sp


if __name__ == "__main__":
    assert __debug__
    image = application(Path(sys.argv[1]))
    for failures in range(11):
        poll(image, failures)
    poll(image, 1, transport_error=True)
    poll(image, 10, transport_error=True)
    print("Verified ten possible ACK positions, exhaustion and two transport-error controls.")
