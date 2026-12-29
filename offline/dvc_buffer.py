"""Observe the partition 1 engine's first three MRDVCBUF fills."""

import ctypes
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE, UC_MEM_READ, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R3

from initial_task_services import page_descriptor
from region_store import STORE_PC, STORE_WORD
from retry_lookup import local_slot, word

ENGINE = 0x2247C000
LOCAL = 0x6D000
SOURCE = 0x67FC0000
LENGTH = 1460
FILLS = ((0, 7), (0, 6), (LENGTH, 3))
CLEAR_PCS = ((STORE_PC, STORE_PC + 4, STORE_PC + 8, STORE_PC + 12) * 22
             + (0x1782BB4, 0x1782BB8, 0x1782BC0, 0x1782BD4))
BOARD = (
    (0x10DF0, 0x480, 4, 0), (0x10DF4, 0x700, 4, 0), (0x1113C, 0x470, 4, 0),
    (0x12094, 0xC0, 4, None), (0x1209C, 0xC0, 4, 64), (0x120A4, 0xC0, 4, 0),
    (0x120B0, 0x418, 4, 0x27F00000), (0x120CC, 0x41C, 4, None),
    (0x120E4, 0x424, 2, LENGTH), (0x117A4, 0x41C, 4, None), (0x120F4, 0x468, 4, 0xFFFFFFFF),
    (0x2EB5C, 0x88, 4, None), (0x2EB60, 0x8C, 4, None),
    (0x2EB70, 0x88, 4, None), (0x2EB74, 0x8C, 4, None),
)


def binding(cpu: Uc, prefix: int) -> tuple[int, int]:
    """Resolve the view and its source through the scheduled engine's namespace."""
    assert word(cpu, 0x203B5B4C) == ENGINE and prefix == 0x12000000
    namespace = word(cpu, ENGINE + 0x78)
    ref, slot = (local_slot(cpu, namespace, h) for h in (62, 10))
    for record, handle in ((ref, 62), (slot, 10)):
        assert word(cpu, record) == handle << 6 | 1 and word(cpu, record + 16) == namespace
    source, view = word(cpu, ref + 32), word(cpu, slot + 32)
    assert word(cpu, source) == 15 << 6 | 4 and word(cpu, view) & 63 == 4
    assert word(cpu, view + 20) == namespace and word(cpu, view + 48) == source
    assert word(cpu, view + 60) == 16
    for record, base in ((source, SOURCE), (view, LOCAL)):
        assert (word(cpu, record + 24), word(cpu, record + 28)) == (base, base + 65535)
    for offset in range(0, 65536, 4096):
        assert page_descriptor(cpu, prefix + LOCAL + offset) == SOURCE + offset + 0xFF2
    return source, view


class BufferPage:
    """Keep one synthetic shared page across guest contexts and check every access."""

    def __init__(self, fill: int = 0xA5) -> None:
        self.expected = bytearray([fill]) * 4096
        self.backing = ctypes.create_string_buffer(bytes(self.expected), 4096)
        self.index = 0
        self.operations = 0
        self.board_index = 0
        self.page = 0
        self.mapped = False
        self.writeback = False

    def observe(self, guest: Uc, prefix: int) -> None:
        """Start observation before Unicorn attempts the first unmapped store."""
        assert self.operations == 0
        assert self.backing.raw == self.expected
        self.page = prefix + LOCAL
        self.mapped = self.writeback = False
        guest.hook_add(UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ, self.access,
                       begin=self.page, end=self.page + 4095)
        guest.hook_add(UC_HOOK_CODE, self.after_store, begin=STORE_PC + 4, end=STORE_PC + 4)

    def map(self, cpu: Uc, guest: Uc, prefix: int, address: int, size: int, value: int) -> None:
        """Expose only the page reached by the verified store instruction."""
        assert not self.mapped and self.page == prefix + LOCAL
        offset, _ = FILLS[self.index]
        assert (address, size, value) == (self.page + offset, 4, 0)
        assert guest.reg_read(UC_ARM_REG_PC) == STORE_PC and guest.reg_read(UC_ARM_REG_R3) == LOCAL + offset
        assert guest.mem_read(prefix + STORE_PC, 4) == struct.pack("<I", STORE_WORD)
        binding(cpu, prefix)
        guest.mem_map_ptr(self.page, 4096, 3, ctypes.addressof(self.backing))
        self.mapped = True

    def after_store(self, guest: Uc, pc: int, size: int, data: object) -> None:
        """Check writeback before the second store-multiple executes."""
        if self.mapped and not self.writeback:
            assert self.operations == 4 and guest.reg_read(UC_ARM_REG_R3) == LOCAL + FILLS[self.index][0] + 16
            assert self.expected == guest.mem_read(self.page, 4096)
            self.writeback = True

    def access(self, guest: Uc, kind: int, address: int, size: int, value: int, data: object) -> None:
        """Reject unexpected PCs, reads of uninitialized data and out-of-order stores."""
        base, count = FILLS[self.index]
        pc = guest.reg_read(UC_ARM_REG_PC)
        i = self.operations
        pos = address - self.page
        if i < LENGTH // 4:
            assert (kind, pc, pos, size, value) == (UC_MEM_WRITE, CLEAR_PCS[i // 4], base + 4*i, 4, 0)
        elif i < LENGTH // 4 + count:
            assert (kind, pc, pos, size) == (UC_MEM_WRITE, 0x10F80, base + i - LENGTH // 4, 1)
        else:
            reads = ([(0x1782CA0, base, 4)] if count >= 4 else [])
            reads.extend((0x1782CC0 + 8*i, base + count - count % 4 + i, 1) for i in range(count % 4))
            assert kind == UC_MEM_READ and (pc, pos, size) == reads[i - LENGTH // 4 - count]
            assert guest.mem_read(address, size) == self.expected[pos:pos+size]
        if kind == UC_MEM_WRITE:
            self.expected[pos:pos+size] = value.to_bytes(size, "little")
        self.operations += 1

    def finish(self, cpu: Uc, guest: Uc, prefix: int) -> dict[str, int | str]:
        """Verify all preserved bytes and return metadata only."""
        source, view = binding(cpu, prefix)
        offset, count = FILLS[self.index]
        assert self.mapped and self.writeback
        reads = count // 4 + count % 4
        assert self.operations == LENGTH // 4 + count + reads
        assert guest.mem_read(self.page, 4096) == self.expected == self.backing.raw
        self.operations = 0
        self.index += 1
        return dict(event="engine buffer fill", task=ENGINE, source=source, view=view,
                    local=LOCAL, physical=SOURCE, offset=offset, cleared=LENGTH, stores=count, reads=reads)

    def board(self, cpu: Uc, guest: Uc, page: int, events: list) -> None:
        """Record writes and use the existing synthetic board values for reads."""
        assert page == 0x13F10000 and page_descriptor(cpu, page) == 0xC0000FF2
        assert self.board_index == 0

        def check(machine: Uc, offset: int, width: int, value: int | None) -> None:
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert word(cpu, 0x203B5B4C) == ENGINE
            assert (pc, offset, width, value) == BOARD[self.board_index]
            self.board_index += 1
            events.append(dict(event="engine board access", task=ENGINE, pc=pc, offset=offset,
                               width=width, write=int(value is not None), sample=value or 0))

        def read(machine: Uc, offset: int, width: int, data: object) -> int:
            check(machine, offset, width, None)
            sample = word(cpu, 0xC0000000 + offset)
            assert sample == 0
            return sample

        def store(machine: Uc, offset: int, width: int, value: int, data: object) -> None:
            check(machine, offset, width, value)

        guest.mmio_map(page, 4096, read, None, store, None)
