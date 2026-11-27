"""Replay board memory enumeration and preparation of the PJFS SRAM registration."""

import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R10, UC_ARM_REG_SP)

from filesystem_reply import initialize_indexed_space, transfer_endpoint
from verify_processor_query import initialize_service_directory


def initialize_cache_geometry(cpu: Uc) -> tuple[int, int]:
    """Execute the stock boot clear and CP15 probe on the selected CPU fixture."""
    cpu.mem_map(0xa0008000, 4096, 3)
    cpu.mem_write(0xa0008000, bytes([0xa5]) * 4096)
    saved = cpu.context_save()
    try:
        cpu.reg_write(UC_ARM_REG_CPSR, 0x13)
        cpu.reg_write(UC_ARM_REG_SP, 0x11e00)
        cpu.emu_start(0x200b0f34, 0x200b0f4c, count=10000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b0f4c
        assert cpu.mem_read(0xa00083ff, 1) == cpu.mem_read(0xa0008890, 1) == bytes([0xa5])
        return struct.unpack("<II", cpu.mem_read(0xa0008414, 8))
    finally:
        cpu.context_restore(saved)


def check_sram_registration(kernel: bytes, selector: int, query: bytes) -> tuple[dict[str, object], bytes]:
    """Compare the stock board publisher's message with the continuous PJFS request."""
    cpu = initialize_service_directory(kernel)
    cpu.mem_protect(0x200be000, 0x5000, 3)
    cpu.mem_map(0x20127000, 8192, 3)
    cpu.mem_map(0xc0000000, 4096, 1)
    cpu.mem_write(0xc0000024, struct.pack("<I", selector))
    board_reads: list[int] = []

    def observe(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Record the exact board inputs consumed during enumeration."""
        assert size == 4
        board_reads.append(address)

    cpu.hook_add(UC_HOOK_MEM_READ, observe, begin=0xc0000000, end=0xc0000fff)
    cpu.reg_write(UC_ARM_REG_R0, 0x10100)
    cpu.reg_write(UC_ARM_REG_R1, 0x10104)
    cpu.emu_start(0x20013888, 0x11000, count=400000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
    assert board_reads == [0xc00000a0, 0xc0000024]
    count, selected = struct.unpack("<II", cpu.mem_read(0x10100, 8))
    table = cpu.reg_read(UC_ARM_REG_R0)
    assert (count, selected, table) == (126, 3, 0x20127f74)
    records = list(struct.iter_unpack("<5I", cpu.mem_read(table, count * 20)))
    matches = [(index, row) for index, row in enumerate(records)
               if row[4] and bytes(cpu.mem_read(row[4], 11)) == b"MRSRAM_CFG\0"]
    (index, (flags, group, lower, upper, _)), = matches
    assert (flags, group, lower, upper) == (0x507, 0, 0xd000a000, 0xd003ffff)
    dram_start, dram_end = struct.unpack("<II", cpu.mem_read(0x200bf880, 8))
    size_mib = (dram_end + 1 - dram_start) >> 20
    assert size_mib == {3: 64, 6: 128, 7: 256}[selector]

    # Enter the stock boot loop at the SRAM row with its preceding slots accounted for.
    space = 0x60000
    source_index = 2 + sum((row[0] & 0x10000) == 0 for row in records[:index])
    source, reference, next_slot = initialize_indexed_space(cpu, space, (source_index, 279, 280), uses_indices=False)
    self_object = space + 0x400
    cpu.mem_write(self_object, struct.pack("<I", 1 << 6 | 3))
    cpu.mem_write(self_object + 16, struct.pack("<I", space))
    root_slot = struct.unpack_from("<I", kernel, 0xaf510)[0] + 8
    cpu.mem_write(root_slot, struct.pack("<I", space))
    cpu.reg_write(UC_ARM_REG_SP, 0x11e00)
    cpu.reg_write(UC_ARM_REG_R6, table + index * 20)
    cpu.reg_write(UC_ARM_REG_R7, index)
    cpu.reg_write(UC_ARM_REG_R10, self_object)
    cpu.mem_write(0x11e18, struct.pack("<I", root_slot))
    cpu.mem_write(0x11e2c, struct.pack("<I", selected))
    cpu.emu_start(0x2009e36c, 0x2009e3b0, count=2048)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009e3b0 and cpu.reg_read(UC_ARM_REG_R0) == source
    assert cpu.mem_read(source, 4) == struct.pack("<I", source_index << 6 | 4)
    assert cpu.mem_read(source + 16, 16) == struct.pack("<4I", flags << 12 | 0x17, space, lower, upper)
    cpu.mem_write(0x10478, struct.pack("<I", space))
    cpu.mem_write(0x203b5b50, struct.pack("<I", space))
    cpu.reg_write(UC_ARM_REG_SP, 0x11e00)
    cpu.reg_write(UC_ARM_REG_R6, table + index * 20)
    cpu.reg_write(UC_ARM_REG_R7, 0x10108)  # No prior publication in this modeled pass.
    cpu.reg_write(UC_ARM_REG_R8, source_index)
    cpu.emu_start(0x2009cad4, 0x2008955c, count=8192)
    assert cpu.mem_read(0x11e04, 8) == struct.pack("<II", lower, upper)
    assert cpu.mem_read(0x11e0c, 4) == struct.pack("<I", reference)
    assert cpu.mem_read(reference, 4) == struct.pack("<I", 279 << 6 | 1)
    assert cpu.mem_read(reference + 32, 4) == struct.pack("<I", source)
    assert cpu.mem_read(space + 0x34, 4) == struct.pack("<I", next_slot)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2008955c
    assert (cpu.reg_read(UC_ARM_REG_R0), cpu.reg_read(UC_ARM_REG_R1)) == (12, 16)
    # The normal allocator would supply 12 zeroed message rows.
    packet = 0x10800
    cpu.mem_write(packet, bytes(192))
    cpu.reg_write(UC_ARM_REG_R0, packet)
    cpu.emu_start(cpu.reg_read(UC_ARM_REG_LR), 0x20095c5c, count=4096)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x20095c5c
    assert (cpu.reg_read(UC_ARM_REG_R0), cpu.reg_read(UC_ARM_REG_R1)) == (packet, 2)
    command, offered, end = struct.iter_unpack("<4I", cpu.mem_read(packet, 48))
    assert command[0] == 1 and command[3] == 0 and 0 < command[2] <= 128
    assert offered == (66, reference, 0, 0) and end == (128, 0, 0, 0)
    publication = bytes(cpu.mem_read(command[1], command[2]))
    publish_verb, publish_args = publication.split(b" ", 1)
    lookup_verb, lookup_args = query.split(b" ", 1)
    assert (publish_verb, lookup_verb) == (b"reglink", b"procure")
    assert publish_args == lookup_args and publish_args.startswith(b"name=MRSRAM_CFG ")
    # Deliver the offered object to one modeled broker receive slot.
    broker_space = 0x68000
    broker_reference, = initialize_indexed_space(cpu, broker_space, (20,))
    cpu.mem_map(0x5a000, 4096, 3)
    destination = 0x5a200
    cpu.mem_write(destination, struct.pack("<4I", 4, 0x5a300, 128, 0))
    cpu.reg_write(UC_ARM_REG_R0, packet + 16)
    cpu.reg_write(UC_ARM_REG_R1, destination)
    cpu.reg_write(UC_ARM_REG_R2, destination + 16)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.emu_start(0x200a3174, 0x11000, count=128)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
    assert cpu.mem_read(destination, 16) == struct.pack("<4I", 2, 0, 0, 0)
    transfer_endpoint(cpu, 0x200a31ec, space, packet + 16, broker_space, destination)
    received = struct.unpack("<4I", cpu.mem_read(destination, 16))
    assert received == (2, 20, 0, 1)
    assert cpu.mem_read(reference, 4) == struct.pack("<I", 279 << 6)
    assert cpu.mem_read(broker_reference, 4) == struct.pack("<I", 20 << 6 | 1)
    assert cpu.mem_read(broker_reference + 32, 4) == struct.pack("<I", source)
    cpu.mem_map(0x20124000, 4096, 3)
    cpu.reg_write(UC_ARM_REG_SP, 0x11000)
    cpu.emu_start(0x200098b0, 0x200098e0, count=1024)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200098e0
    frame = cpu.reg_read(UC_ARM_REG_SP)
    envelope = frame + 44
    allocations: list[int] = []

    def allocate(machine: Uc, address: int, size: int, data: object) -> None:
        """Supply the single empty registration record requested by the broker."""
        allocations.append(machine.reg_read(UC_ARM_REG_R0))
        assert allocations == [20]
        machine.reg_write(UC_ARM_REG_R0, 0x5a500)
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    cpu.hook_add(UC_HOOK_CODE, allocate, begin=0x20089530, end=0x20089530)
    for message in (publication, query):
        cpu.reg_write(UC_ARM_REG_SP, frame)
        cpu.emu_start(0x20009990, 0x200099c8, count=2048)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200099c8
        cpu.mem_write(0x20124870, message)
        cpu.mem_write(envelope + 12, struct.pack("<I", len(message)))
        if message == publication:
            cpu.mem_write(envelope + 32, bytes(cpu.mem_read(envelope + 16, 16)))
            cpu.mem_write(envelope + 16, bytes(cpu.mem_read(destination, 16)))
        cpu.emu_start(0x200099fc, 0x20009a58, count=8192)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x20009a58 and cpu.reg_read(UC_ARM_REG_R0) == 0
    reply = struct.unpack("<4I", cpu.mem_read(envelope + 32, 16))
    assert allocations == [20] and reply == (131, 20, 0, 0)
    evidence = dict(modeled_board_selector=selector, board_reads=board_reads, dram_mib=size_mib, rows=count,
                region_index=index, start=lower, inclusive_end=upper, bytes=upper - lower + 1,
                flags=flags, source_slot=source_index, source_record=source, reference_record=reference,
                offered_row=offered, send_entry=0x20095c5c, broker_receive_row=received, broker_reply=reply)
    return evidence, bytes(cpu.mem_read(space, 0x10000))


def supply_experimental_pages(cpu: Uc, space: int, count: int, backing_pointer: int) -> int:
    """Insert fixture-owned RAM using the kernel's page-list routine in reverse order."""
    assert count in (1, 2, 3)
    first = 0x800000
    cpu.mem_map_ptr(first, count * 4096, 3, backing_pointer)
    assert cpu.mem_read(space + 0x14, 8) == bytes(8)
    saved = cpu.context_save()
    try:
        for index in reversed(range(count)):
            cpu.reg_write(UC_ARM_REG_R0, space)
            cpu.reg_write(UC_ARM_REG_R1, first + index * 4096)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(0x200a993c, 0x11000, count=128)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
        assert cpu.mem_read(space + 0x14, 8) == struct.pack("<II", first, count)
        for index in range(count):
            address = first + 4096 * index
            next_page = address + 4096 if index + 1 < count else 0
            assert cpu.mem_read(address, 4) == struct.pack("<I", next_page)
    finally:
        cpu.context_restore(saved)
    return first
