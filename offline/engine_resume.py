"""Observe the scheduled partition 1 buffer reuse during the HEALTH fan sleep trial."""

import ctypes
import struct

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2

from dvc_buffer import BOARD, ENGINE, FILLS, LENGTH, LOCAL, SOURCE, BufferPage, binding
from initial_task_services import page_descriptor
from retry_lookup import local_slot, word
from root_timer import q32

SLOT = 2
DESCRIPTOR = 0x4881C + 16 * SLOT
DESTINATION = LOCAL + SLOT * LENGTH
PAIR = ((0x1201C, 0x408), (0x12024, 0x40C))
BOARD_READS = PAIR + tuple((pc, offset) for pc, offset, _, _ in BOARD[-4:])


def fan_snapshot(cpu: Uc) -> dict:
    """Sample the timer owner and the physical page from the earlier HEALTH reload."""
    fan = 0x229EE000
    timer = local_slot(cpu, word(cpu, fan + 0x78), 407)
    assert timer == 0x229F2840 and word(cpu, timer) == 407 << 6 | 7
    assert word(cpu, fan + 0x158) == 21 and word(cpu, timer + 12) == word(cpu, fan + 0x124) != 0
    now, deadline = q32(cpu, 0x200EF3DC), q32(cpu, timer + 32)
    assert now < deadline == 566217951086
    physical = 0x2295C000
    page = cpu.mem_read(physical, 4096)
    assert page == bytes(0xF40) + b"\x01" + bytes(4095 - 0xF40)
    a, b, start, count = struct.unpack_from("<H2x3H", page, 0xF48)
    return dict(event="fan platform snapshot", task=fan, timer=timer, now=now, deadline=deadline,
                physical=physical, range_a=a, range_b=b, output_start=start, output_count=count,
                nonzero=sum(bool(byte) for byte in page))


class EngineBuffer(BufferPage):
    """Continue the first three fills, retaining the complete original page."""

    fills = FILLS + ((2 * LENGTH, 3),)

    def __init__(self, previous: BufferPage, sentinel: int = 0xA5) -> None:
        assert previous.index == len(FILLS) and previous.board_index == len(BOARD)
        assert previous.operations == 0 and len(previous.expected) == 4096
        assert previous.backing.raw == previous.expected
        super().__init__(sentinel)
        self.index = previous.index
        self.board_index = previous.board_index
        self.expected = previous.expected + self.expected
        self.backing = ctypes.create_string_buffer(bytes(self.expected), len(self.expected))
        self.stages = []

    def observe(self, guest: Uc, prefix: int) -> None:
        super().observe(guest, prefix)

        def inspect(machine: Uc, pc: int, size: int, data: object) -> None:
            entry = prefix + DESCRIPTOR
            destination = machine.reg_read(UC_ARM_REG_R0)
            if pc == 0x13F64:
                assert not self.stages and word(machine, prefix + 0x4BE9C) == SLOT
                assert word(machine, entry + 4) == destination == DESTINATION
                assert word(machine, entry + 12) == 0 and machine.reg_read(UC_ARM_REG_R1) == LENGTH
            elif pc == 0x1782B4C:
                if machine.reg_read(UC_ARM_REG_LR) != 0x1782FFC or not self.stages:
                    return
                assert self.stages == [0x13F64] and destination == DESTINATION
                assert machine.reg_read(UC_ARM_REG_R1) == 0 and machine.reg_read(UC_ARM_REG_R2) == LENGTH
            elif pc == 0x13F90:
                assert destination == DESCRIPTOR and word(machine, entry + 12) == 2
                assert self.operations == LENGTH // 4 and self.writeback
                assert machine.mem_read(self.page, len(self.expected)) == self.expected
            else:
                assert pc == 0x16B1C and destination == DESCRIPTOR
                assert word(machine, entry + 8) == 3 and word(machine, prefix + 0x4BE9C) == SLOT + 1
            self.stages.append(pc)

        for site in (0x13F64, 0x1782B4C, 0x13F90, 0x16B1C):
            guest.hook_add(UC_HOOK_CODE, inspect, begin=site, end=site)

    def map(self, cpu: Uc, guest: Uc, prefix: int, address: int, size: int, value: int) -> None:
        assert self.stages == [0x13F64, 0x1782B4C]
        assert self.board_index == len(BOARD) + len(PAIR)
        assert prefix == 0x1E000000 and address == prefix + DESTINATION
        assert 4096 < address - self.page + LENGTH <= len(self.expected)
        super().map(cpu, guest, prefix, address, size, value)

    def finish(self, cpu: Uc, guest: Uc, prefix: int) -> dict:
        assert self.stages == [0x13F64, 0x1782B4C, 0x13F90, 0x16B1C]
        row = super().finish(cpu, guest, prefix)
        return dict(row, prefix=prefix, slot=SLOT, length_pc=self.stages[1], second_page=SOURCE + 4096,
                    second_bytes=DESTINATION - LOCAL + LENGTH - 4096)

    def board(self, cpu: Uc, guest: Uc, page: int, events: list) -> None:
        """Read only the four observed locations from the existing modeled board."""
        prefix = page - 0x1F10000
        binding(cpu, prefix)
        assert page_descriptor(cpu, page) == 0xC0000FF2 and self.board_index == len(BOARD)

        def read(machine: Uc, offset: int, width: int, data: object) -> int:
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert word(cpu, 0x203B5B4C) == ENGINE and width == 4
            index = self.board_index - len(BOARD)
            assert 0 <= index < len(BOARD_READS) and (pc, offset) == BOARD_READS[index]
            self.board_index += 1
            sample = word(cpu, 0xC0000000 + offset)
            events.append(dict(event="modeled engine board word", task=ENGINE, pc=pc, width=width,
                               physical=0xC0000000 + offset, sample=sample))
            return sample

        def reject(machine, offset, width, value, data):
            raise AssertionError(("unexpected engine board store", offset, width))

        guest.mmio_map(page, 4096, read, None, reject, None)
