"""Model the shared ASM window used by CHIF's WHEA error record initializer."""

import ctypes
from hashlib import sha256
import json
import os
import struct
from collections.abc import Callable

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R7

from bounded_worker import platform_mapping
from initial_task_services import page_descriptor
from provider_rtc import RTC_SAMPLE
from retry_lookup import word
from smif_start import compare_input

ASM = 0x172000
OFFSET = 0x7000
Backing = ctypes.Array[ctypes.c_char]
Events = list[dict[str, int | str]]


def select_layout(buffer: Backing, events: Events) -> None:
    """Set one modeled offset at the checkpoint, preserving the other 32 KiB contents."""
    assert ctypes.sizeof(buffer) == 32768 and buffer[24:32] == bytes(8)
    before = bytes(buffer)
    offset = 0 if compare_input() else OFFSET
    struct.pack_into("<I", buffer, 24, offset)
    events.append(dict(event="synthetic ASM layout", offset=offset, size=0,
                       original=sha256(before).hexdigest(), digest=sha256(buffer).hexdigest()))


def bind_clock(kernel: Uc, guest: Uc, prefix: int, task: int, events: Events, reject: Callable) -> None:
    page = prefix + 0x1F02000
    assert page_descriptor(kernel, page) == 0x80200FF2

    def read(machine: Uc, offset: int, size: int, data: object) -> int:
        assert word(kernel, 0x203B5B4C) == task and (offset, size) == (0x70, 4)
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert pc == 0x4F34C
        events.append(dict(event="CHIF board sample", task=task, pc=pc, physical=0x80200070, value=RTC_SAMPLE))
        return RTC_SAMPLE

    guest.mmio_map(page, 4096, read, None, reject, None)


def bind_asm(kernel: Uc, guest: Uc, prefix: int, task: int, address: int, buffer: Backing, events: Events) -> None:
    """Allow writes only on the record page. Both mappings share the original svcsILO backing."""
    pc = guest.reg_read(UC_ARM_REG_PC)
    offset = address - prefix - ASM
    assert (pc, offset) in ((0x2CB48, 24), (0x2CE74, OFFSET)), (hex(pc), hex(offset))
    page = address & ~4095
    start = offset & ~4095
    descriptor = page_descriptor(kernel, page)
    assert descriptor == (0xD0000000 + start) | 0xFF2, hex(descriptor)
    assert 0 <= start <= ctypes.sizeof(buffer) - 4096
    guest.mem_map_ptr(page, 4096, 3 if start else 1, ctypes.addressof(buffer) + start)
    events.append(dict(event="CHIF shared ASM page", task=task, pc=pc, local=page - prefix, descriptor=descriptor))


def observe_whea(kernel: Uc, guest: Uc, prefix: int, task: int, buffer: Backing, events: Events) -> None:
    def store(machine: Uc, access: int, address: int, width: int, value: int, data: object) -> None:
        events.append(dict(event="CHIF record store", task=task, pc=machine.reg_read(UC_ARM_REG_PC),
                           offset=address - prefix - ASM, width=width, value=value))

    def visit(machine: Uc, pc: int, size: int, data: object) -> None:
        reg = machine.reg_read
        assert word(kernel, 0x203B5B4C) == task
        info = dict(task=task, pc=pc, prefix=prefix)
        if pc == 0x2CB3C:
            state = reg(UC_ARM_REG_R7)
            entry = page_descriptor(kernel, prefix + (state & ~4095))
            local = (entry & ~4095) + state % 4096
            assert state == 0x9B780 and entry & 4095 == 0xFFE
            events.append(dict(event="CHIF WHEA input", result=reg(UC_ARM_REG_R0), base=word(kernel,local + 36),
                               end=word(kernel,local + 40), **info))
        elif pc == 0x2CE34:
            entry = page_descriptor(kernel, prefix + 0x95000)
            pointer = (entry & ~4095) + 0xBEC
            events.append(dict(event="CHIF WHEA selection", start=word(kernel,pointer), count=word(kernel,pointer + 4), **info))
        elif pc == 0x2CE74:
            events.append(dict(event="CHIF record load", index=reg(UC_ARM_REG_R1), address=reg(UC_ARM_REG_R3), **info))
        else:
            events.append(dict(event="CHIF records initialized", digest=sha256(buffer).hexdigest(), **info))


    for pc in (0x2CB3C, 0x2CE34, 0x2CE74, 0x2CF54):
        guest.hook_add(UC_HOOK_CODE, visit, begin=pc, end=pc)
    guest.hook_add(UC_HOOK_MEM_WRITE, store, begin=prefix + ASM, end=prefix + ASM + 32767)


def report_layout(events: Events) -> int:
    """Emit separate transcripts for the failed zero input and the synthetic record window."""
    start, = (i for i, row in enumerate(events) if row["event"] == "synthetic ASM layout")
    assert events[start - 1]["event"] == "SMIF receive posted"
    if events[start]["offset"] == 0:
        assert events[-1]["event"] == "CHIF unmapped record"
        print("CHIF_WHEA_ZERO", json.dumps(events[start:]), flush=True)
        os._exit(0)
    assert events[start]["offset"] == OFFSET and events[-1]["event"] == "runtime resource lookup reply"
    assert events[-1]["name"] == "smif_service" and events[-1]["response_word"] == 0
    print("CHIF_WHEA", json.dumps(events[start:]), flush=True)
    return start


def platform_view(kernel: Uc, guest: Uc, image: bytes, prefix: int, task: int, pages: dict[int, int]) -> dict:
    """Check the CHIF publisher against the HEALTH pages observed during reload."""
    base, length = platform_mapping(image, 11, 14)
    other, extent = platform_mapping(image, 8, 11)
    assert length == extent == 0x30000
    assert guest.mem_read(prefix + 0x96704, 8) == struct.pack("<II", base, base)
    assert set(pages) == {other, other + 4096, other + 8192}
    for local, physical in pages.items():
        assert page_descriptor(kernel, prefix + base + local - other) == physical | 0xFF2
    descriptors = [page_descriptor(kernel, prefix + base + i) for i in range(0, length, 4096)]
    assert all(p & 4095 == 0xFF2 for p in descriptors)
    assert len(set(descriptors)) == length // 4096
    return dict(event="CHIF platform definition view", task=task, base=base, length=length, other=other,
                matching=len(pages), descriptors=descriptors)
