"""Check the stock platform, network and logging service callers in their partitions."""

import hashlib
import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

from health_lifecycle import map_partition
from runtime_lookup import launch_filenames
from stock_tail import IMAGE_HASH


def check_blackbox_worker(cpu: Uc, stack: int, registration: int) -> None:
    """Run BLACKBOX's worker constructor and its entry through registration arguments.

    Args:
        cpu: Fresh stock blackbox partition machine.
        stack: Base of the staged 8 KiB stack mapping.
        registration: Process-local address of the shared service registrar.
    """
    registers = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
    flag, = struct.unpack("<I", cpu.mem_read(0x68120, 4))
    assert flag == 0x68750
    cpu.reg_write(UC_ARM_REG_SP, stack + 4096)
    cpu.emu_start(0x20904, 0x17a54d8, count=32)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x17a54d8
    priority, entry, argument, stack_size = (cpu.reg_read(register) for register in registers)
    assert (priority, entry, argument, stack_size) == (127, 0x207fc, 0, 12288)
    name, result = struct.unpack("<II", cpu.mem_read(cpu.reg_read(UC_ARM_REG_SP), 8))
    assert bytes(cpu.mem_read(name, 11)) == b"bb_service\0" and result == 0x83dc4
    assert cpu.mem_read(flag, 4) == struct.pack("<I", 1)

    cpu.mem_write(flag, bytes(4))
    cpu.reg_write(UC_ARM_REG_SP, stack + 8192 - 4)
    cpu.emu_start(entry, registration, count=32)
    assert cpu.reg_read(UC_ARM_REG_PC) == registration
    name, handler, request_size, response_size = (cpu.reg_read(register) for register in registers)
    assert bytes(cpu.mem_read(name, 9)) == b"BLACKBOX\0"
    assert (handler, request_size, response_size) == (0x20598, 4164, 4164)
    assert cpu.mem_read(flag, 4) == struct.pack("<I", 1)


def check_platform_provider(image: bytes) -> None:
    """Execute the service callers up to their shared registration routine."""
    assert __debug__ and hashlib.sha256(image).hexdigest() == IMAGE_HASH
    offset = 0x16596fc
    translate = offset - 0x3d85000
    partitions, = struct.unpack_from("<I", image, offset + 4)
    filenames = launch_filenames(image)
    assert (filenames[17], filenames[2], filenames[34]) == ("svcsHost.elf", "stackvas.elf", "blackbox.elf")
    stack = 0x4000000

    def new_partition(partition: int) -> Uc:
        """Load the selected partition with fresh data and a synthetic stack."""
        machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        map_partition(machine, image, translate, partitions, partition)
        machine.mem_map(stack, 8192, 3)
        machine.reg_write(UC_ARM_REG_SP, stack + 8192)
        return machine

    initial = new_partition(17)
    initial.emu_start(0x10070, 0x1780a6c, count=120000)
    assert initial.reg_read(UC_ARM_REG_PC) == 0x1780a6c
    assert initial.mem_read(0x1780a6c, 4) == struct.pack("<I", 0xef000000)
    assert (initial.reg_read(UC_ARM_REG_R0), initial.reg_read(UC_ARM_REG_R1)) == (1, 93)

    cpu = new_partition(17)
    registers = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
    cpu.emu_start(0x100a4, 0x15754, count=256)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x15754
    assert tuple(cpu.reg_read(register) for register in registers) == (127, 0x1125c, 0, 1024)
    frame = cpu.reg_read(UC_ARM_REG_SP)
    assert stack <= frame < stack + 8192
    name, output = struct.unpack("<II", cpu.mem_read(frame, 8))
    assert bytes(cpu.mem_read(name, 15)) == b"xeplat_service\0" and output == frame + 8
    cpu.emu_start(0x15440, 0x15450, count=8)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x15450
    name, handler, request_size, response_size = (cpu.reg_read(register) for register in registers)
    assert bytes(cpu.mem_read(name, 15)) == b"xeplat_service\0"
    assert (handler, request_size, response_size) == (0x155f8, 12, 40)
    registration = 0x1881164
    cpu.emu_start(0x15450, registration, count=1)
    assert cpu.reg_read(UC_ARM_REG_PC) == registration

    platform = new_partition(17)
    remaining_samples: list[tuple[int, int]] = []

    def read_platform_id(machine: Uc, offset: int, size: int, data: object) -> int:
        """Supply one byte of the platform selector in the order the worker reads it."""
        expected, sample = remaining_samples.pop(0)
        assert size == 1 and offset == expected
        return sample

    def reject_write(machine: Uc, offset: int, size: int, value: int, data: object) -> None:
        """A platform selector read must not write to the peripheral."""
        raise AssertionError(f"Unexpected platform register write at offset {offset:#x}")

    platform.mmio_map(0x1f14000, 4096, read_platform_id, None, reject_write, None)
    for high, low, expected in ((0x91, 0x5a, 0x15a), (0x21, 0x5a, 0x15a), (0x23, 0x96, 0x396)):
        remaining_samples.extend(((2, high), (1, low)))
        platform.emu_start(0x112a4, 0x112c4, count=16)
        assert platform.reg_read(UC_ARM_REG_PC) == 0x112c4 and not remaining_samples
        assert platform.mem_read(0x56c14, 2) == struct.pack("<H", expected)

    network = new_partition(2)
    network.reg_write(UC_ARM_REG_SP, stack + 4096)
    network.emu_start(0x125fc, 0x12620, count=16)
    assert network.reg_read(UC_ARM_REG_PC) == 0x12620
    priority, entry, argument, stack_size = (network.reg_read(register) for register in registers)
    assert (priority, entry, argument, stack_size) == (127, 0x12570, 0, 16384)
    task_name, output = struct.unpack("<II", network.mem_read(stack + 4096, 8))
    assert bytes(network.mem_read(task_name, 15)) == b"VascomMsgSvcNw\0"
    assert output == stack + 4104
    network.emu_start(entry + 0x2c, registration, count=5)
    assert network.reg_read(UC_ARM_REG_PC) == registration
    name, handler, request_size, response_size = (network.reg_read(register) for register in registers)
    assert bytes(network.mem_read(name, 15)) == b"NetworkService\0"
    assert (handler, request_size, response_size) == (0x12100, 860, 860)
    for status, destination in ((0, 0x125c0), (5, 0x17b5d70)):
        network.reg_write(UC_ARM_REG_R0, status)
        network.emu_start(0x125b0, destination, count=4)
        assert network.reg_read(UC_ARM_REG_PC) == destination

    check_blackbox_worker(new_partition(34), stack, registration)

    assert filenames[25] == "svcsILO.elf"
    service = new_partition(25)
    service.reg_write(UC_ARM_REG_SP, stack + 4096)
    create_service = 0x1880be4
    service.emu_start(0x13720, create_service, count=12)
    assert service.reg_read(UC_ARM_REG_PC) == create_service
    name, handler, priority, stack_size = (service.reg_read(register) for register in registers)
    assert bytes(service.mem_read(name, 11)) == b"iLOService\0"
    assert (handler, priority, stack_size) == (0x13178, 127, 16384)
    assert struct.unpack("<3I", service.mem_read(stack + 4096, 12)) == (2, 268, 268)


if __name__ == "__main__":
    check_platform_provider(Path(sys.argv[1]).read_bytes())
    print("Matched svcsHost, STACKVAS and BLACKBOX task operands, shared registration target, and svcsILO service operands")
