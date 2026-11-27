"""Compare native partition iteration under static and file-backed loader inputs."""

import ctypes
import json
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5)

from initial_task_loader import construct_initial_tasks


def check_partition_iteration(cpu: Uc, image: bytes, metadata: int, partitions: int, root: int, source: int,
                              board_mib: int, trace: Path | None, translation_tables: bool,
                              dram_base: int, dram: ctypes.Array[ctypes.c_char] | None, publish_request: bool = False,
                              startup_stage: str | None = None, receive_event: dict[str, int | str] | None = None) -> None:
    """Collect constructor outcomes on the root namespace built by this run."""
    events: list[dict[str, int | str]] = []
    returned: list[tuple[int, int]] = []

    def region_mismatch(machine: Uc, address: int, size: int, data: object) -> None:
        """Record the bounds compared by the static root-region binding pass."""
        events.append(dict(event="static lower bound", requested=machine.reg_read(UC_ARM_REG_R2),
                           lower=machine.reg_read(UC_ARM_REG_R3)))

    def partition_return(machine: Uc, address: int, size: int, data: object) -> None:
        """Verify the namespace owner and retain its reserve at constructor return."""
        index = machine.reg_read(UC_ARM_REG_R5)
        status = machine.reg_read(UC_ARM_REG_R0)
        owner = int.from_bytes(machine.mem_read(partitions + index * 64 + 24, 4), "little")
        remaining = int.from_bytes(machine.mem_read(root + 24, 4), "little")
        row = dict(event="partition return", partition=index, status=status, owner=owner, root_pages=remaining)
        if status == 0:
            assert owner and int.from_bytes(machine.mem_read(owner, 4), "little") & 63 == 3
            namespace = int.from_bytes(machine.mem_read(owner + 16, 4), "little")
            assert machine.mem_read(namespace, 4) == struct.pack("<I", owner)
            row.update(namespace=namespace, pages=int.from_bytes(machine.mem_read(namespace + 24, 4), "little"))
        events.append(row)
        returned.append((index, status))

    cpu.hook_add(UC_HOOK_CODE, region_mismatch, begin=0x200b6eb0, end=0x200b6eb0)
    cpu.hook_add(UC_HOOK_CODE, partition_return, begin=0x2008bb00, end=0x2008bb00)
    cpu.reg_write(UC_ARM_REG_R0, metadata)
    cpu.reg_write(UC_ARM_REG_R1, partitions)
    cpu.reg_write(UC_ARM_REG_R2, source)
    cpu.reg_write(UC_ARM_REG_R3, 1)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.emu_start(0x2008ba84, 0x11000, count=650000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
    status = cpu.reg_read(UC_ARM_REG_R0)
    remaining = int.from_bytes(cpu.mem_read(root + 24, 4), "little")
    if source == 0:
        assert events == [dict(event="static lower bound", requested=0, lower=0x20001000)]
        assert status == 171 and remaining == 7550
    else:
        count = int.from_bytes(cpu.mem_read(metadata, 4), "little")
        expected = [(index, 0) for index in range(1, count)]
        if board_mib == 64:
            expected = expected[:23] + [(24, 161)]
            assert status == 161 and remaining == 0
        else:
            assert status == 0 and remaining == (7054 if startup_stage == "manager-load" else 7060)
        assert returned == expected
        owners = [row["owner"] for row in events if row["status"] == 0]
        assert len(set(owners)) == len(owners)
        assert events[11]["partition"] == 12 and events[11]["pages"] == 15
    events.append(dict(event="iterator return", board_mib=board_mib, status=status, root_pages=remaining))
    if source and status == 0:
        # Select the two subsequent loader calls with the operands from their common caller.
        cpu.reg_write(UC_ARM_REG_R0, metadata)
        cpu.reg_write(UC_ARM_REG_R1, 0x200be7e0)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(0x2008b5e8, 0x11000, count=100000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        events.append(dict(event="shared library pass", status=0))
        cpu.reg_write(UC_ARM_REG_R0, metadata)
        cpu.reg_write(UC_ARM_REG_R1, 0xffffffff)
        cpu.reg_write(UC_ARM_REG_R2, 1)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        if dram is not None:
            events.extend(construct_initial_tasks(cpu, image, metadata, partitions, dram_base, dram, publish_request, startup_stage))
        elif translation_tables:
            def observe_copy(machine: Uc, pc: int, size: int, data: object) -> None:
                """Stop immediately before the guest copy requires a translated destination."""
                if machine.reg_read(UC_ARM_REG_R0) == 0x205b000:
                    machine.emu_stop()

            cpu.hook_add(UC_HOOK_CODE, observe_copy, begin=0x200b2fec, end=0x200b2fec)
            cpu.emu_start(0x2008aaa4, 0x11000, count=10000000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b2fec and cpu.reg_read(UC_ARM_REG_R0) == 0x205b000
            entry = int.from_bytes(cpu.mem_read(0xa0004080, 4), "little")
            assert entry != 0
            events.append(dict(event="copy awaiting translated destination", destination=0x205b000,
                               pc=0x200b2fec, table_entry=entry))
        else:
            cpu.emu_start(0x2008aaa4, 0x200b2674, count=10000000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b2674 and cpu.reg_read(UC_ARM_REG_R0) == 0
            events.append(dict(event="initial task setup stopped before missing record", pc=0x200b2674,
                               record=cpu.reg_read(UC_ARM_REG_R0)))
    if receive_event is not None:
        events.insert(0, receive_event)
    if trace is not None:
        trace.write_text("".join(json.dumps(row) + "\n" for row in events))
