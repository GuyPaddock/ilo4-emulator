"""Observe PECI startup under the existing zero board input and local register readback."""

from unicorn import Uc, UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R7

from initial_task_services import page_descriptor
from retry_lookup import word
from smif_transfer import Events


def bind_board(cpu: Uc, guest: Uc, page: int, task: int, events: Events) -> None:
    """Read only the board word already supplied to earlier boot tasks."""
    assert page_descriptor(cpu, page) == 0xC0000FF2

    def read(machine: Uc, offset: int, width: int, data: object) -> int:
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert (pc, offset, width) == (0x2E6E0, 0xA0, 4)
        value = word(cpu, 0xC00000A0)
        assert value == 0
        events.append(dict(event="PECI board sample", task=task, pc=pc, physical=0xC00000A0, value=value))
        return value

    def reject(machine: Uc, offset: int, width: int, value: int, data: object) -> None:
        raise AssertionError((offset, width, value))

    guest.mmio_map(page, 4096, read, None, reject, None)


def bind_registers(cpu: Uc, guest: Uc, page: int, task: int, events: Events) -> None:
    """Record the two stores and return the first value on the observed load."""
    assert page_descriptor(cpu, page) == 0x80000FF2
    registers: dict[int, int] = {}

    def store(machine: Uc, offset: int, width: int, value: int, data: object) -> None:
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert width == 4 and offset not in registers
        expected = (0x2E6F8, 0x408) if not registers else (0x2E704, 0x40C)
        assert (pc, offset) == expected
        registers[offset] = value
        events.append(dict(event="PECI simulated store", task=task, pc=pc, physical=0x80000000 + offset,
                           width=width, value=value))

    def load(machine: Uc, offset: int, width: int, data: object) -> int:
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert (pc, offset, width) == (0x2E8F4, 0x408, 4) and len(registers) == 2
        events.append(dict(event="PECI modeled readback", task=task, pc=pc, physical=0x80000000 + offset,
                           width=width, value=registers[offset]))
        return registers[offset]

    guest.mmio_map(page, 4096, load, None, store, None)


def observe_lookup(cpu: Uc, guest: Uc, prefix: int, task: int, events: Events) -> None:
    """Identify the monitor's service string at the shared lookup return site."""
    def returned(machine: Uc, pc: int, width: int, data: object) -> None:
        local = machine.reg_read(UC_ARM_REG_R7)
        assert local == 0x864C8 and width == 4
        descriptor = page_descriptor(cpu, prefix + (local & ~4095))
        assert descriptor & 4095 == 0xAAE
        label = b"romchf_service\0"
        assert cpu.mem_read((descriptor & ~4095) + local % 4096, len(label)) == label
        events.append(dict(event="PECI ROM lookup returned", task=task, pc=pc, name=local,
                           result=machine.reg_read(UC_ARM_REG_R0)))

    guest.hook_add(UC_HOOK_CODE, returned, begin=0x18818BC, end=0x18818BC)
