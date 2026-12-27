"""Check stock power, USB and host service arguments on isolated mappings."""

from pathlib import Path
import struct
import sys

from unicorn import Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R6, UC_ARM_REG_R8, UC_ARM_REG_SP,
)

from check_health_route import application
from check_provider_i2c import execute, mapping
from runtime_lookup import launch_filenames


def arguments(machine: Uc) -> tuple[int, ...]:
    """Read the four register arguments at a call boundary."""
    return tuple(machine.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))


def check_constructor(image: bytes, start: int) -> int:
    """Run one argument setup on the initial mapping and stop before task creation."""
    machine = mapping(image, 20)
    execute(machine, start, 0x17A54D8)
    priority, entry, arg, stack = arguments(machine)
    assert (priority, entry, arg, stack) == (127, 0x10070, 0, 8192)
    name, output = struct.unpack("<II", machine.mem_read(machine.reg_read(UC_ARM_REG_SP), 8))
    assert machine.mem_read(name, 11) == b"pwrmgr_api\0" and output == 0x8AD28
    assert machine.reg_read(UC_ARM_REG_LR) == start + 0x30
    return entry


def check_service(image: bytes, entry: int) -> None:
    """Check separate instruction spans without simulating successful service creation."""
    machine = mapping(image, 20)
    execute(machine, entry, 0x7CB48)
    # Resume at the instruction following the initial log call.
    execute(machine, machine.reg_read(UC_ARM_REG_LR), 0x10A9C)
    assert machine.reg_read(UC_ARM_REG_LR) == 0x1CD78
    name = arguments(machine)[0]
    assert machine.mem_read(name, 11) == b"pwrmgr_api\0"
    # Skip the task-name check, event wait and logging. The final span loads
    # the service name from preserved R7 and the other arguments from literals.
    execute(machine, 0x1CD9C, 0x1881164)
    assert arguments(machine) == (name, 0x1A2A0, 484, 1096)
    assert machine.reg_read(UC_ARM_REG_LR) == 0x1CDB0
    check_queue_size(machine)


def check_queue_size(machine: Uc) -> None:
    """Exercise the shared sizing loop without returning a synthetic allocation."""
    execute(machine, 0x1881164, 0x1881188)
    # Skip allocation and the move of its result into R5. Sizing uses R7.
    execute(machine, 0x1881190, 0x18811B8, 10000)
    assert machine.reg_read(UC_ARM_REG_R0) == 4200
    assert machine.reg_read(UC_ARM_REG_R6) == 8
    # Exercise the success-path halving instruction separately from the R5 test.
    execute(machine, 0x18811C0, 0x18811C4)
    assert machine.reg_read(UC_ARM_REG_R6) == 4 and machine.reg_read(UC_ARM_REG_R8) == 512


def check_usb(image: bytes) -> None:
    """Enter the scheduled USB service child independently on a fresh mapping."""
    machine = mapping(image, 15)
    execute(machine, 0x1D218, 0x1881164)
    name, handler, request, reply = arguments(machine)
    assert machine.mem_read(name, 12) == b"usb_service\0"
    assert (handler, request, reply) == (0x2055C, 460, 3084)
    check_queue_size(machine)


def check_host(image: bytes) -> None:
    """Follow the host constructor call and independently run its child to the service boundary."""
    parent = mapping(image, 17)
    execute(parent, 0x100C8, 0x17A54D8)
    priority, entry, arg, stack = arguments(parent)
    assert (priority, entry, arg, stack) == (127, 0x10C18, 0, 4096)
    sp = parent.reg_read(UC_ARM_REG_SP)
    label, output = struct.unpack("<II", parent.mem_read(sp, 8))
    assert output == sp + 8 and parent.mem_read(label, 17) == b"hostService_VCom\0"
    child = mapping(image, 17)
    execute(child, entry, 0x1881164)
    name, handler, request, reply = arguments(child)
    assert child.mem_read(name, 12) == b"hostService\0"
    assert (handler, request, reply) == (0x10660, 0x1108, 0x110C)
    assert child.reg_read(UC_ARM_REG_LR) == 0x10C54


if __name__ == "__main__":
    assert __debug__
    image = application(Path(sys.argv[1]))
    filenames = launch_filenames(image)
    assert (filenames[20], filenames[17]) == ("pwrmgr.elf", "svcsHost.elf")
    early = check_constructor(image, 0x104E0)
    assert check_constructor(image, 0x10660) == early
    check_service(image, early)
    assert filenames[15] == "usb.elf"
    check_usb(image)
    check_host(image)
    print("Verified isolated power and USB queue sizing and host service arguments.")
