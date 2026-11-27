"""Follow native partition dispatch through the HEALTH parent's first endpoint wait."""

import ctypes
import hashlib
import struct

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_SP, UC_ARM_REG_SPSR, UC_CPU_ARM_926)

from initial_task_services import page_descriptor


def check_dispatched_startup(cpu: Uc, image: bytes, partitions: int, tasks: int, dram_base: int,
                             dram: ctypes.Array[ctypes.c_char]) -> list[dict[str, int | str]]:
    """Verify the initial-task owner at each scheduler-selected entry through HEALTH."""
    events: list[dict[str, int | str]] = []
    cpu.mem_map(0xa0003000, 4096, 3)
    for partition in range(1, 9):
        task = int.from_bytes(cpu.mem_read(0x203b5b4c, 4), "little")
        record = tasks + (partition - 1) * 64
        owner, = struct.unpack("<I", cpu.mem_read(record + 40, 4))
        assert cpu.mem_read(record, 4) == struct.pack("<I", partition)
        assert cpu.mem_read(owner + 16, 4) == struct.pack("<I", task)
        events.extend(check_initial_partition(cpu, image, partitions, partition, dram_base, dram))
    return events


def check_initial_partition(cpu: Uc, image: bytes, partitions: int, partition: int, dram_base: int,
                            dram: ctypes.Array[ctypes.c_char]) -> list[dict[str, int | str]]:
    """Execute a dispatched task on its translated pages and follow synchronous supervisor calls."""
    def word(address: int) -> int:
        return int.from_bytes(cpu.mem_read(address, 4), "little")

    guest = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    guest.ctl_set_cpu_model(UC_CPU_ARM_926)
    guest.context_restore(cpu.context_save())
    task = word(0x203b5b4c)
    prefix = cpu.cpr_read(15, 0, 13, 0, 0, 0, False)
    assert prefix == word(0x200c2ec0) and prefix and prefix & 0x1ffffff == 0
    entry = guest.reg_read(UC_ARM_REG_PC)
    regions = word(partitions + partition * 64 + 8)
    region_count = word(partitions + partition * 64 + 4)
    segment, = [word(regions + index * 32 + 16) for index in range(region_count)
                if word(regions + index * 32) == 1 and word(regions + index * 32 + 8) == entry]
    headers = struct.unpack_from("<I", image, 28)[0]
    stride = struct.unpack_from("<H", image, 42)[0]
    source = struct.unpack_from("<I", image, headers + stride * segment + 4)[0]
    descriptor = page_descriptor(cpu, prefix + entry)
    physical = descriptor & ~4095
    entry_page = bytes(cpu.mem_read(physical, 4096))
    assert descriptor & 4095 == 0xaae and entry_page == image[source:source + 4096]
    events: list[dict[str, int | str]] = [
        dict(event="dispatched entry mapping", partition=partition, task=task, prefix=prefix, entry=entry,
             physical=physical, sha256=hashlib.sha256(entry_page).hexdigest())
    ]
    pages: dict[int, int] = {}
    kernel_pages: list[int] = []

    def map_page(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> bool:
        """Expose an observed small-page translation using the constructor's physical DRAM."""
        page = address & ~4095
        assert page & ~0x1ffffff == prefix and word(0x203b5b4c) == task
        descriptor = page_descriptor(cpu, page)
        physical = descriptor & ~4095
        assert dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
        protection = {0xaae: 5, 0xffe: 3}[descriptor & 4095]
        machine.mem_map_ptr(page, 4096, protection, ctypes.addressof(dram) + physical - dram_base)
        if machine is cpu:
            kernel_pages.append(page)
        else:
            pages[page] = descriptor
        return True

    traps: list[int] = []

    def supervisor_call(machine: Uc, number: int, data: object) -> None:
        """Stop at the ARM software interrupt with the native user registers intact."""
        traps.append(number)
        machine.emu_stop()

    guest.hook_add(UC_HOOK_MEM_UNMAPPED, map_page)
    guest.hook_add(UC_HOOK_INTR, supervisor_call)
    hook = cpu.hook_add(UC_HOOK_MEM_UNMAPPED, map_page)
    switched = False

    def on_return(machine: Uc, pc: int, size: int, data: object) -> None:
        """Stop before the scheduler returns to a different user context."""
        nonlocal switched
        if word(0x203b5b4c) != task and machine.reg_read(UC_ARM_REG_SPSR) & 31 == 16:
            switched = True
            machine.emu_stop()

    dispatch_hook = cpu.hook_add(UC_HOOK_CODE, on_return, begin=0x200b0b0c, end=0x200b0b0c)
    try:
        for index in range(256):
            guest.emu_start(guest.reg_read(UC_ARM_REG_PC), 0, count=200000)
            assert traps == [2]
            traps.clear()
            handle = guest.reg_read(UC_ARM_REG_R0)
            operation = guest.reg_read(UC_ARM_REG_R1)
            resume = guest.reg_read(UC_ARM_REG_PC)
            status = guest.reg_read(UC_ARM_REG_CPSR)
            assert status & 0x3f == 0x10
            assert int.from_bytes(guest.mem_read(prefix + resume - 4, 4), "little") >> 24 == 0xef
            assert word(0x203b5b4c) == word(0x200c2eb4) == task
            cpu.context_restore(guest.context_save())
            cpu.reg_write(UC_ARM_REG_CPSR, (status & ~0x3f) | 0x93)
            cpu.reg_write(UC_ARM_REG_SPSR, status)
            cpu.reg_write(UC_ARM_REG_LR, resume)
            request = word(task + 0x118)
            # Exception vector entry is modeled. Stock code selects the reply or next task.
            cpu.emu_start(0x20001008, resume, count=200000)
            for page in kernel_pages:
                cpu.mem_unmap(page, 4096)
            kernel_pages.clear()
            if switched:
                stop = cpu.reg_read(UC_ARM_REG_PC)
                assert stop == 0x200b0b0c
                cpu.hook_del(dispatch_hook)
                dispatch_hook = None
                selected = word(0x203b5b4c)
                assert word(task + 28) == resume
                if partition == 8:
                    assert (handle, operation, word(task + 0x158)) == (46, 152, 21)
                    table = word(word(task + 0x78) + 0x3c)
                    endpoint = table + (handle - 1) * 64
                    peer = word(endpoint + 16)
                    assert word(peer + 16) == endpoint and word(peer + 12) == request
                    assert request and word(task + 0x118) == 0
                    child = word(table + (44 - 1) * 64 + 16)
                    assert word(child + 28) == 0xb2ee4 and word(child + 0x90) == 190
                    events.append(dict(event="HEALTH startup wait", child=child, child_entry=word(child + 28),
                                       child_priority=word(child + 0x90), endpoint=endpoint, peer=peer,
                                       queued_request=request))
                assert cpu.reg_read(UC_ARM_REG_LR) == entry
                cpu.emu_start(stop, entry, count=1)
                assert cpu.reg_read(UC_ARM_REG_PC) == entry and cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 16
                events.append(dict(event="native task switch", state=word(task + 0x158), priority=word(task + 0x90), partition=partition, task=task, handle=handle,
                                   operation=operation, resume=resume, next_task=selected,
                                   pc=entry, sp=cpu.reg_read(UC_ARM_REG_SP), pages=len(pages)))
                return events
            assert cpu.reg_read(UC_ARM_REG_PC) == resume
            assert word(0x203b5b4c) == task and cpu.reg_read(UC_ARM_REG_CPSR) == status
            result = cpu.reg_read(UC_ARM_REG_R0)
            output = cpu.reg_read(UC_ARM_REG_R3)
            if index == 0:
                assert (handle, operation, result, output) == (4, 30, 0, 0x180f)
            events.append(dict(event="initial task supervisor reply", partition=partition, handle=handle, operation=operation,
                               resume=resume, status=result, r3=output))
            for page, old in list(pages.items()):
                if page_descriptor(cpu, page) != old:
                    guest.mem_unmap(page, 4096)
                    del pages[page]
            guest.context_restore(cpu.context_save())
    finally:
        if dispatch_hook is not None:
            cpu.hook_del(dispatch_hook)
        cpu.hook_del(hook)
    raise AssertionError(f"Partition {partition} exceeded the initial-task service budget")
