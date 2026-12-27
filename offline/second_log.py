"""Observe the second record on the existing shared log pages without supplying data."""

import hashlib
import struct

from unicorn import UC_HOOK_MEM_WRITE, UC_MEM_READ_UNMAPPED, Uc
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from smif_memory import queue_record
from smif_transfer import Events

WRITER = 0x240AC000
SLOT = 72 + 512
PAYLOAD = SLOT + 12
END = SLOT + 512


def prepared_page(original: bytes, send: bool) -> bytes:
    """Predict the page before the final index or ownership stores."""
    assert len(original) == 4096
    assert struct.unpack_from("<4I", original, 36) == (512, 4, 9, 3)
    assert struct.unpack_from("<3I", original, 72) == (1, 1, 1)
    expected = bytearray(original)
    if send:
        assert struct.unpack_from("<I", original, 8)[0] == 1
        assert struct.unpack_from("<I", original, 52)[0] == 1
        struct.pack_into("<I", expected, 52, 2)
        struct.pack_into("<I", expected, 60, WRITER)
        struct.pack_into("<3I", expected, SLOT, 1, 2, 1)
        expected[PAYLOAD:END] = bytes(500)
        struct.pack_into("<8I", expected, PAYLOAD, 0x20020, 0x9010000, 0x190023, 0, 0, 0, 1, 0)
    else:
        assert struct.unpack_from("<3I", original) == (3, 1, 2)
        assert struct.unpack_from("<I", original, 60)[0] == WRITER
        struct.pack_into("<I", expected, 4, 2)
    return bytes(expected)


def published_page(prepared: bytes, send: bool) -> bytes:
    expected = bytearray(prepared)
    if send:
        struct.pack_into("<I", expected, 16, 1)
        struct.pack_into("<I", expected, 8, 2)
    else:
        struct.pack_into("<I", expected, 60, 0)
    return bytes(expected)


def second_queue(kernel: Uc, guest: Uc, task: int, partition: int, page: int, prefix: int,
                 physical: int, address: int, access: int, size: int, events: Events):
    """Validate each intermediate supervisor boundary against the same physical page."""
    send = partition == 25
    pc = guest.reg_read(UC_ARM_REG_PC)
    assert (access, size) == (UC_MEM_READ_UNMAPPED, 4)
    assert (pc, address - page) == ((0x4FE14, 40) if send else (0x1C32F5C, 0))
    assert page_descriptor(kernel, page) == physical | 0xFF2
    assert task == {25: WRITER, 36: 0x24FC4000, 37: 0x25038000}[partition]
    name, source, view = queue_record(kernel, task, partition, page - prefix, physical)
    original = bytes(kernel.mem_read(physical, 4096))
    prepared = prepared_page(original, send)
    expected = published_page(prepared, send)
    stores = []
    stages = []
    allowed = {8, 16, 52, 60} if send else {4, 60}

    def write(machine, access, addr, width, value, data):
        offset = addr - page
        assert width == 4 and offset % 4 == 0
        assert offset in allowed or (send and SLOT <= offset < END)
        stores.append(offset)

    def finish():
        actual = kernel.mem_read(physical, 4096)
        assert guest.mem_read(page, 4096) == actual
        if not stores:
            assert not stages and original == actual
            return False
        if len(stores) == (138 if send else 1):
            assert prepared == actual
            stages.append(len(stores))
            return False
        assert stages and actual == expected
        if send:
            assert len(stores) == 140 and stores[:5] == [52, 60, SLOT, SLOT + 4, SLOT + 8]
            assert set(stores[5:-2]) == set(range(PAYLOAD, END, 4))
            assert stores[-2:] == [16, 8]
        else:
            assert stores == [4, 60]
        events.append(dict(event="second log queue publish" if send else "second log queue consume",
                           name=name, task=task, partition=partition, source=source, view=view,
                           local=page - prefix, physical=physical, pc=pc, stores=len(stores),
                           payload=hashlib.sha256(actual[PAYLOAD:PAYLOAD + 32]).hexdigest(),
                           slot=SLOT, stages=stages, before=hashlib.sha256(original).hexdigest(),
                           prepared=hashlib.sha256(prepared).hexdigest(), after=hashlib.sha256(actual).hexdigest()))
        return True

    guest.hook_add(UC_HOOK_MEM_WRITE, write, begin=page, end=page + 4095)
    return finish
