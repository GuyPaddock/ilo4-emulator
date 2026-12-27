"""Observe the USB list walker and the subsequent power manager delay."""

import struct

from unicorn import UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R3

from chif_handler import device_wait
from initial_task_services import page_descriptor
from retry_lookup import word
from single_page_service import backing

WALKER = 0x2349D000
POWER = 0x23990000


def attach(cpu, guest, page, prefix, address, access, size, events):
    assert word(cpu, 0x203B5B4C) == WALKER
    board = page == prefix + 0x1F10000
    physical = 0xC0000000 if board else 0x80400000
    assert page_descriptor(cpu, page) == physical | 0xFF2
    if board:
        assert (address - page, access, size) == (0xA0, UC_MEM_READ_UNMAPPED, 4)
    else:
        assert page == prefix + 0x1F06000 and (address - page, access, size) == (0x28, UC_MEM_WRITE_UNMAPPED, 2)
    stores = []

    def read(machine, offset, width, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        if board:
            assert (pc, offset, width) == (0x17DEC, 0xA0, 4)
            value = word(cpu, physical + offset)
        else:
            assert stores == [0, 1, 128, 0] and (pc, offset, width) == (0x17E28, 0x28, 4)
            value = 0  # Synthetic full word. The halfword stores do not establish readback.
        events.append(dict(event="modeled walker read", task=WALKER, physical=physical + offset,
                           pc=pc, width=width, value=value))
        return value

    def write(machine, offset, width, value, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert not board and (offset, width) == (0x28, 2)
        assert (pc, value) == ((0x17DFC, 0), (0x17E08, 1), (0x17E14, 128), (0x17E20, 0))[len(stores)]
        stores.append(value)
        events.append(dict(event="discarded walker store", task=WALKER, physical=physical + offset,
                           pc=pc, width=width, value=value))

    guest.mmio_map(page, 4096, read, None, write, None)


def wait(cpu, selected, record):
    driver = 0x200F430C
    assert selected == word(cpu, 0x203B5B4C) == 0x234B9000
    assert word(cpu, driver + 68) == 13 and cpu.mem_read(word(cpu, driver + 64), 14) == b"IODUHCIWALKER\0"
    return device_wait(cpu, WALKER, selected, record, handle=205, driver=driver,
                       priority=202, event="UHC walker wait")


def arm(cpu, guest, prefix, low, high, record, now):
    assert word(cpu, 0x203B5B4C) == POWER and word(cpu, record) == 47 << 6 | 7
    packet = guest.reg_read(UC_ARM_REG_R3)
    assert packet == 0xBEE40
    source = backing(cpu, prefix + packet, 16, low, high)
    seconds, fraction, repeat, repeat_fraction = struct.unpack("<4I", cpu.mem_read(source, 16))
    assert (seconds, fraction, repeat, repeat_fraction) == (0, 0x7FFFFFFF, 0, 0)
    return dict(event="power delay argument", task=POWER, handle=47, record=record, packet=packet,
                now=now, duration=fraction)
