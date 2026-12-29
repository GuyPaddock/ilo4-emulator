"""Exercise the three observed GPIO byte accesses independently of the startup model."""

from pathlib import Path
import struct
import sys

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ, UC_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R5, UC_ARM_REG_R6

from check_health_route import application
from check_provider_i2c import execute, mapping

BOARD = 0x1F14000
REQUEST, REPLY = 0x1000100, 0x1000800


def check(image: bytes) -> None:
    cpu = mapping(image, 14)
    cpu.mem_map(BOARD, 4096)
    accesses = []

    def observe(machine, access, address, size, value, data):
        accesses.append((machine.reg_read(UC_ARM_REG_PC), access, address - BOARD, size))

    cpu.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, observe, begin=BOARD, end=BOARD+4095)
    for offset, mask in ((6, 32), (16, 1), (25, 0)):
        cpu.mem_write(REQUEST, struct.pack("<3I", 0xDE1 if mask else 0xCE1, mask << 8, offset))
        for sample in range(256):
            accesses.clear()
            cpu.reg_write(UC_ARM_REG_R6, REQUEST)
            cpu.reg_write(UC_ARM_REG_R5, REPLY)
            cpu.mem_write(BOARD + offset, bytes([sample]))
            cpu.mem_write(REPLY + 259, bytes([sample ^ 255]))
            if mask:
                execute(cpu, 0x10B28, 0x10B48)
                assert accesses == [(0x10B30, UC_MEM_READ, offset, 1), (0x10B44, UC_MEM_WRITE, offset, 1)]
                assert cpu.mem_read(BOARD + offset, 1) == bytes([sample | mask])
                assert cpu.mem_read(REPLY + 259, 1) == bytes([sample ^ 255])
            else:
                execute(cpu, 0x10AF4, 0x10B04)
                assert accesses == [(0x10AFC, UC_MEM_READ, offset, 1)]
                assert cpu.mem_read(REPLY + 259, 1) == bytes([sample])


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    check(application(Path(sys.argv[1])))
    print("Checked three stock GPIO instruction paths with 256 initial bytes each.")
