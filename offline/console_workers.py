"""Observe the shared console byte and the first two native log queue removals."""

import ctypes

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R12

from initial_task_services import page_descriptor
from retry_lookup import local_slot, word
from smif_memory import ALIAS, SHARED

CHANNELS = {
    0x24249000: (271, 272, 0x116000, 0x4C, "VSPCHANNEL_queue"),
    0x24247000: (279, 280, 0x117000, 0x8C, "CFGCHANNEL_queue"),
}


def shared_byte(cpu, guest, task, prefix, dram, dram_base, pages, events):
    namespace = word(cpu, task + 0x78)
    assert (namespace, prefix) == (0x2412D000, 0x1A000000)
    ref = local_slot(cpu, namespace, 208)
    view = local_slot(cpu, namespace, 213)
    assert word(cpu, ref) == 208 << 6 | 1 and word(cpu, ref + 16) == namespace
    source = word(cpu, ref + 32)
    assert source == 0x221BD5C0 and word(cpu, source) == 17 << 6 | 4
    assert word(cpu, source + 20) == 0x221BD000
    assert word(cpu, source + 24) == SHARED and word(cpu, source + 28) == SHARED + 32767
    assert word(cpu, view) == 213 << 6 | 4 and word(cpu, view + 20) == namespace
    assert word(cpu, view + 24) == 0x10A000 and word(cpu, view + 28) == 0x111FFF
    assert word(cpu, view + 48) == source and word(cpu, view + 60) == 8
    for offset in range(0, 32768, 4096):
        assert page_descriptor(cpu, prefix + 0x10A000 + offset) == (SHARED + offset) | 0xFF2
    assert 0 <= ALIAS - dram_base <= ctypes.sizeof(dram) - 32768
    assert cpu.mem_read(SHARED, 32768) == cpu.mem_read(ALIAS, 32768)
    page = prefix + 0x10C000
    regs = (UC_ARM_REG_R12, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_LR)
    assert tuple(map(guest.reg_read, regs)) == (0x10C000, 0x4509C, 3, 0x44E8C)
    before = cpu.mem_read(SHARED + 8192, 4096)
    guest.mem_map_ptr(page, 4096, 1, ctypes.addressof(dram) + ALIAS + 8192 - dram_base)
    pages[page] = SHARED + 8192 | 0xFF2
    reads = []

    def read(machine, access, address, size, value, data):
        assert not reads and (machine.reg_read(UC_ARM_REG_PC), address, size) == (0x17B2794, page, 1)
        reads.append(address)

    def compared(machine, pc, size, data):
        assert reads == [page] and machine.mem_read(page, 4096) == before
        delta = before[0] - machine.mem_read(prefix + 0x4509C, 1)[0]
        assert machine.reg_read(UC_ARM_REG_R0) == delta & 0xFFFFFFFF and delta != 0
        events.append(dict(event="console shared comparison", task=task, view=view, source=source,
                           pc=pc, alias=ALIAS + 8192, reads=len(reads)))

    guest.hook_add(UC_HOOK_MEM_READ, read, begin=page, end=page+4095)
    guest.hook_add(UC_HOOK_CODE, compared, begin=0x44E8C, end=0x44E8C)


def queue_stores(cpu, guest, task, page, physical, events):
    expected = bytearray(cpu.mem_read(physical, 4096))
    assert int.from_bytes(expected[32:36], "little") == 1
    stores = [(0x1782F44, 32, 2), (0x1C32F70, 4, 1), (0x1C33D10, 56, 0),
              (0x1C32F70, 4, 2), (0x1C33D10, 60, 0)]

    def store(machine, access, address, size, value, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        offset = address - page
        assert stores and size == 4 and (pc, offset, value) == stores.pop(0)
        expected[offset:offset+4] = value.to_bytes(4, "little")
        events.append(dict(event="console log queue store", task=task, pc=pc, offset=offset, value=value))

    guest.hook_add(UC_HOOK_MEM_WRITE, store, begin=page, end=page+4095)

    def verify():
        assert guest.mem_read(page, 4096) == expected == cpu.mem_read(physical, 4096)
        return not stores

    return verify


def wait(cpu, queue, slot, selected):
    task = queue.task
    assert word(cpu, slot) == 217 << 6 | 1 and word(cpu, slot + 16) == word(cpu, task + 0x78)
    target = word(cpu, slot + 32)
    node = word(cpu, task + 0x124)
    assert target == queue.refs[2] == 0x240B77C0 and word(cpu, target) & 63 == 9
    assert word(cpu, target + 12) == node == 0x24266380 and word(cpu, node + 60) & ~3 == target + 12
    assert word(cpu, target + 28) == 0xFFFFFFFF and not word(cpu, target + 32)
    assert word(cpu, task + 0x158) == 21 and selected == 0x22D3F000
    return dict(event="console log queue wait", task=task, target=target, node=node, selected=selected)
