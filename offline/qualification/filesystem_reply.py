"""Pass a stock broker reply into the active HEALTH object's address space."""

import struct
from dataclasses import dataclass

from unicorn import Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R7, UC_ARM_REG_SP)

from child_association import ChildAssociation


def initialize_indexed_space(cpu: Uc, space: int, free_handles: tuple[int, ...],
                             uses_indices: bool = True) -> tuple[int, ...]:
    """Create a bounded local table with the specified free list for the IPC experiment."""
    table = space + 0x400
    limit = max(free_handles)
    assert 0 < min(free_handles) and table + 64 * limit <= space + 0x8000
    cpu.mem_map(space, 0x8000, 3)
    records = tuple(table + (handle - 1) * 64 for handle in free_handles)
    cpu.mem_write(space + 8, struct.pack("<I", int(uses_indices)))
    cpu.mem_write(space + 0x34, struct.pack("<4I", records[0], limit, table, limit))
    for index, record in enumerate(records):
        cpu.mem_write(record, struct.pack("<I", free_handles[index] << 6))
        cpu.mem_write(record + 16, struct.pack("<II", records[(index + 1) % len(records)], records[index - 1]))
    return records


def transfer_endpoint(cpu: Uc, handler: int, sender: int, source: int, receiver: int, destination: int) -> None:
    """Execute one native object descriptor handler with modeled matched requests."""
    saved = cpu.context_save()
    try:
        cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
        cpu.mem_write(0x11f00, struct.pack("<II", 0x5a080, destination))
        cpu.reg_write(UC_ARM_REG_R0, sender)
        cpu.reg_write(UC_ARM_REG_R1, 0x5a040)
        cpu.reg_write(UC_ARM_REG_R2, source)
        cpu.reg_write(UC_ARM_REG_R3, receiver)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(handler, 0x11000, count=8192)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 49
    finally:
        cpu.context_restore(saved)


@dataclass(frozen=True)
class FilesystemReply:
    """Quiescent provider and broker tables captured before the first outgoing reference."""

    query: bytes
    tables: bytes
    descriptor: tuple[int, int, int, int]
    endpoint: int
    peer: int

    def deliver(self, association: ChildAssociation, guest: Uc, destination: int, query: bytes) -> int:
        """Allocate a reference in the running HEALTH namespace and publish the native receive row."""
        assert self.query == query and len(self.tables) == 0x10000
        cpu = association.cpu
        cpu.mem_map(0x40000, len(self.tables), 3)
        cpu.mem_write(0x40000, self.tables)
        cpu.mem_map(0x5a000, 4096, 3)
        source = 0x5a100
        cpu.mem_write(source, struct.pack("<4I", *self.descriptor))
        initial = bytes(guest.mem_read(destination, 16))
        assert initial == struct.pack("<4I", 130, 0, 0, 0)
        cpu.mem_write(destination, initial)
        transfer_endpoint(cpu, 0x200a3284, 0x48000, source, association.space, destination)
        row = bytes(cpu.mem_read(destination, 16))
        kind, handle, flags, count = struct.unpack("<4I", row)
        assert (kind, flags, count) == (130, 0, 1) and handle > association.direct_count
        record = association.page + (handle - 1 - association.direct_count) * 64
        assert cpu.mem_read(record, 4) == struct.pack("<I", handle << 6 | 1)
        assert cpu.mem_read(record + 32, 4) == struct.pack("<I", self.endpoint)
        assert cpu.mem_read(self.endpoint + 16, 4) == struct.pack("<I", self.peer)
        assert cpu.mem_read(self.peer + 16, 4) == struct.pack("<I", self.endpoint)
        guest.mem_write(destination, row)
        return handle

    def trace_send(self, association: ChildAssociation, guest: Uc) -> dict[str, object]:
        """Follow HEALTH's send through peer queuing and the switch to the ready child."""
        cpu = association.cpu
        task, pc, _, _, _ = association.enter_supervisor(guest)
        packet = guest.reg_read(UC_ARM_REG_R3)
        rows = list(struct.iter_unpack("<4I", guest.mem_read(packet, 96)))
        assert [row[0] for row in rows] == [1, 1, 1, 65, 1, 129]
        assert [row[2] for row in rows] == [72, 0, 0, 0, 16, 64]
        header = struct.unpack("<18I", guest.mem_read(rows[0][1], 72))
        cpu.mem_protect(0x200be000, 4096, 3)
        try:
            cpu.emu_start(0x20001008, association.submit_message, count=2048)
            assert cpu.reg_read(UC_ARM_REG_PC) == association.submit_message
            assert cpu.reg_read(UC_ARM_REG_R0) == self.endpoint
            continuation = struct.unpack("<I", cpu.mem_read(association.child + 28, 4))[0]
            cpu.emu_start(association.submit_message, 0x200a4d14, count=2048)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x200a4d14 and cpu.reg_read(UC_ARM_REG_R7) == self.peer
            request = struct.unpack("<I", cpu.mem_read(task + 0x124, 4))[0]
            assert cpu.mem_read(request + 0x24, 4) == struct.pack("<I", packet)
            assert cpu.mem_read(self.peer + 12, 4) == bytes(4) and guest.reg_read(UC_ARM_REG_R5) == 0
            cpu.emu_start(0x200a4d14, continuation, count=4096)
            assert cpu.reg_read(UC_ARM_REG_PC) == continuation
            assert cpu.mem_read(self.peer + 12, 4) == struct.pack("<I", request)
            assert cpu.mem_read(task + 0x158, 4) == struct.pack("<I", 21)
            assert cpu.mem_read(task, 4) == struct.pack("<I", 58)
            assert cpu.mem_read(0x203b5b4c, 4) == struct.pack("<I", association.child)
            assert cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 16
        finally:
            cpu.mem_protect(0x200c2000, 4096, 5)
            cpu.mem_protect(0x200be000, 4096, 5)
        return dict(parent_pc=pc, packet=packet, option=guest.reg_read(UC_ARM_REG_R5), request=request,
                    rows=rows, header=header, peer=self.peer, parent_state=21, saved_r0=58, selected=association.child, stop=continuation)
