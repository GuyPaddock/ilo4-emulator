"""Exercise both console byte helpers on synthetic input without modeling hardware effects."""

from pathlib import Path
import sys

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ, UC_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC

from check_health_route import application
from check_provider_i2c import execute, mapping


def check(image: bytes) -> None:
    machine = mapping(image, 27)
    address = 0x1F100AF
    machine.mem_map(address & ~4095, 4096)
    accesses = []

    def observe(cpu, access, pointer, size, value, data):
        accesses.append((cpu.reg_read(UC_ARM_REG_PC), access, pointer, size))

    machine.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, observe, begin=address & ~4095, end=address | 4095)
    for entry, set_bit in ((0x121FC, True), (0x1221C, False)):
        for sample in range(256):
            accesses.clear()
            machine.mem_write(address, bytes([sample]))
            machine.reg_write(UC_ARM_REG_LR, 0x1000000)
            execute(machine, entry, 0x1000000, 16)
            assert accesses == [(entry + 16, UC_MEM_READ, address, 1), (entry + 24, UC_MEM_WRITE, address, 1)]
            expected = sample | 8 if set_bit else sample & 0xF7
            assert machine.mem_read(address, 1) == bytes([expected])


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    check(application(Path(sys.argv[1])))
    print("Checked both partition 27 bit-3 helpers on all 256 synthetic input bytes.")
