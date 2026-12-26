"""Observe the native DHCPv6 client's local transfer to InetServer."""

import ctypes
import struct

from unicorn import Uc, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1

from retry_lookup import word
from single_page_service import backing


def expose_source(cpu: Uc, guest: Uc, dram, base: int, prefix: int, address: int,
                  sender: int, endpoint: int, events: list) -> None:
    """Expose one guest page read-only and witness all seven kernel stores."""
    receiver = word(cpu, sender + 40)
    assert (sender, receiver) == (0x225781C0, 0x2637ED00)
    assert word(cpu, receiver + 40) == sender
    assert word(cpu, endpoint) == (80 << 6 | 2)
    assert word(cpu, word(cpu, endpoint + 16) + 16) == endpoint
    cursor = word(cpu, sender + 36)
    assert cursor == 0x4D78
    assert struct.unpack("<4I", guest.mem_read(prefix + cursor, 16)) == (65, 0x437B8, 28, 0)
    assert address == prefix + 0x437B8 == cpu.reg_read(UC_ARM_REG_R1)
    assert cpu.reg_read(UC_ARM_REG_LR) == 0x200A7558
    destination = cpu.reg_read(UC_ARM_REG_R0)
    assert destination == 0x205879D8
    assert struct.unpack("<4I", cpu.mem_read(word(cpu, receiver + 36), 16)) == (17, destination, 9216, 0)
    physical = backing(cpu, address, 28, base, base + ctypes.sizeof(dram))
    assert physical == 0x225537B8
    data = bytes(guest.mem_read(address, 28))
    assert cpu.mem_read(physical, 28) == data
    stores = []

    def store(machine, access, pointer, size, value, context):
        stores.append([machine.reg_read(UC_ARM_REG_PC), pointer - destination, size])

    def returned(machine, pc, size, context):
        assert stores == [[0x200B301C, offset, 4] for offset in range(0, 24, 4)] + [[0x200B3038, 24, 4]]
        assert machine.mem_read(destination, 28) == machine.mem_read(physical, 28) == data
        events.append(dict(event="DHCPv6 buffer copied", request=sender, receiver=receiver,
                           address=address, physical=physical, destination=destination, stores=stores))
        machine.hook_del(writes)
        machine.hook_del(done)

    writes = cpu.hook_add(UC_HOOK_MEM_WRITE, store, begin=destination, end=destination + 27)
    done = cpu.hook_add(UC_HOOK_CODE, returned, begin=0x200A7558, end=0x200A7558)
    cpu.mem_map_ptr(address & ~4095, 4096, 1, ctypes.addressof(dram) + (physical & ~4095) - base)
