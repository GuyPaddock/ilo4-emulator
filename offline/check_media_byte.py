"""Exercise the stock embedded-media byte update and first poll in isolation."""

from pathlib import Path
import sys

from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP

from check_health_route import application
from check_provider_i2c import execute, mapping


def check(image: bytes) -> None:
    guest = mapping(image, 7)
    message = b"Performing minimal self test.\n\0"
    assert guest.mem_read(0x15028, len(message)) == message
    # Supply the device pointer and the register state at the scheduled stop.
    # No command completion or device behavior is implied by the second sample.
    guest.mem_write(0x795A4, (0x1F10300).to_bytes(4, "little"))
    sp = guest.reg_read(UC_ARM_REG_SP)
    accesses = []

    def read(machine, offset, size, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        value = {0x1BE30: initial, 0x1B9A4: poll}[pc]
        accesses.append((pc, offset, size, value))
        return value

    def write(machine, offset, size, value, data):
        accesses.append((machine.reg_read(UC_ARM_REG_PC), offset, size, value))

    guest.mmio_map(0x1F10000, 4096, read, None, write, None)
    for initial in range(256):
        for poll in (initial & ~2, initial | 2):
            accesses.clear()
            guest.reg_write(UC_ARM_REG_SP, sp)
            guest.reg_write(UC_ARM_REG_R0, 0)
            guest.reg_write(UC_ARM_REG_R1, 0x1F10300)
            stop = 0x1B9C4 if poll & 2 else 0x1BE5C
            execute(guest, 0x1BE30, stop)
            assert accesses == [(0x1BE30, 0x304, 1, initial), (0x1BE40, 0x304, 1, initial & ~4),
                                (0x1B9A4, 0x304, 1, poll)]
            if not poll & 2:
                assert guest.reg_read(UC_ARM_REG_R0) == 0
                assert guest.reg_read(UC_ARM_REG_SP) == sp


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    check(application(Path(sys.argv[1])))
    print("Checked 512 isolated embedded-media updates through the first poll decision.")
