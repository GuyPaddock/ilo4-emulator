"""Validate native logging transfers and CHIF's first shared-memory clear."""

import hashlib
import struct

from unicorn import UC_HOOK_MEM_WRITE, UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from retry_lookup import local_slot, word

# Owner view base, source, owner view, mutex and notification handles.
QUEUES = {
    "lcq_health": (0xF000, 237, 257, 238, 242),
    "lcq_ahs": (0xD8000, 243, 244, 245, 247),
    "lcq_amail": (0xD9000, 248, 249, 250, 251),
    "lcq_syslog": (0xDA000, 252, 253, 254, 255),
    "lcq_live_logs": (0xDB000, 274, 275, 276, 277),
    "lcq_snmp": (0xDC000, 278, 280, 281, 282),
}
CLIENTS = {36: ("lcq_amail", 102), 37: ("lcq_syslog", 100)}
SHARED = 0x67FE0000
ALIAS = 0x27FE0000
CLEAR = 7296


def queue_record(kernel, task, partition, local, physical):
    namespace = word(kernel, task + 0x78)
    if partition == 25:
        name, = [label for label, handles in QUEUES.items() if handles[0] == local]
        owner = namespace
        view = local_slot(kernel, namespace, QUEUES[name][2])
        if name == "lcq_health":
            assert word(kernel, view) == (257 << 6) | 1
            view = word(kernel, view + 32)
    else:
        name, base = CLIENTS[partition]
        assert local == 0xC000
        view = local_slot(kernel, namespace, base + 3)
        assert word(kernel, view) == ((base + 3) << 6) | 4
        owner = word(kernel, word(kernel, view + 48) + 20)
        assert owner != namespace
        for slot, h in zip(range(base, base + 3), QUEUES[name][1:2] + QUEUES[name][3:], strict=True):
            ref = local_slot(kernel, namespace, slot)
            assert word(kernel, ref) == (slot << 6) | 1
            assert word(kernel, ref + 16) == namespace
            assert word(kernel, ref + 32) == local_slot(kernel, owner, h)
    source = local_slot(kernel, owner, QUEUES[name][1])
    assert word(kernel, source) == (QUEUES[name][1] << 6) | 4
    assert word(kernel, source + 20) == owner and word(kernel, view) & 63 == 4
    assert word(kernel, view + 48) == source and word(kernel, view + 60) == 1
    for record, start in ((source, physical), (view, local)):
        assert (word(kernel, record + 24), word(kernel, record + 28)) == (start, start + 4095)
    return name, source, view


def queue_witness(kernel, guest, task, partition, page, prefix, physical, address, access, size, events):
    """Compare full shared pages at the next supervisor trap, before kernel dispatch."""
    send = partition == 25
    pc = guest.reg_read(UC_ARM_REG_PC)
    assert (access, size) == (UC_MEM_READ_UNMAPPED, 4)
    assert (pc, address - page) == ((0x4FE14, 40) if send else (0x1C32F5C, 0))
    assert page_descriptor(kernel, page) == physical | 0xFF2
    name, source, view = queue_record(kernel, task, partition, page - prefix, physical)
    expected = bytearray(kernel.mem_read(physical, 4096))
    original = bytes(expected)
    before = hashlib.sha256(original).hexdigest()
    assert struct.unpack_from("<3I", expected) == (3, 0, 0 if send else 1)
    assert struct.unpack_from("<4I", expected, 36) == (512, 4, 9, 3)
    if send:
        struct.pack_into("<II", expected, 52, 1, task)
        struct.pack_into("<3I", expected, 72, 1, 1, 1)
        expected[84:584] = bytes(500)
        struct.pack_into("<7I", expected, 84, 0x1001C, 0x9010000, 0x490023, 0, 0, 0, 1)
    else:
        struct.pack_into("<I", expected, 4, 1)
    prepared = bytes(expected)
    if send:
        struct.pack_into("<II", expected, 8, 1, 0)
    else:
        struct.pack_into("<I", expected, 56, 0)
    stores = []
    stages = []

    def write(machine, access, addr, width, value, data):
        offset = addr - page
        assert width == 4 and offset % 4 == 0
        if send:
            assert offset in (8, 12, 52, 56) or 72 <= offset < 584
        else:
            assert offset in (4, 56)
        stores.append(offset)

    def finish():
        actual = kernel.mem_read(physical, 4096)
        assert guest.mem_read(page, 4096) == actual
        if not stores:
            assert not stages and original == actual
            return False
        if len(stores) == (137 if send else 1):
            assert prepared == actual
            stages.append(len(stores))
            return False
        assert stages and actual == expected
        if send:
            assert stores[:5] == [52, 56, 72, 76, 80] and stores[-2:] == [12, 8]
            assert set(stores[5:-2]) == set(range(84, 584, 4))
        else:
            assert stores == [4, 56]
        events.append(dict(event="log queue publish" if send else "log queue consume",
                           name=name, task=task, partition=partition, source=source, view=view,
                           local=page - prefix, physical=physical, pc=pc, stores=len(stores),
                           stages=stages, before=before, after=hashlib.sha256(expected).hexdigest()))
        return True

    guest.hook_add(UC_HOOK_MEM_WRITE, write, begin=page, end=page + 4095)
    return finish


def check_device_binding(kernel, prefix):
    """Check every translation in the mapping made just before the shared buffer clear."""
    for i in range(4096):
        assert page_descriptor(kernel, prefix + 0x600000 + 4096 * i) == (0x82000000 + 4096 * i) | 0xFF2
    for i in range(8):
        assert page_descriptor(kernel, prefix + 0x1000 + 4096 * i) == (SHARED + 4096 * i) | 0xFF2


def clear_observer(kernel, guest, task, prefix, events):
    """Check each zero store even when the backing bytes started at zero."""
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R7

    offsets = []
    before = []

    def write(machine, access, address, size, value, data):
        assert address == prefix + 0x1000 + 4 * len(offsets)
        assert size == 4 and value == 0
        offsets.append(address - prefix)

    def instruction(machine, pc, size, data):
        assert size == 4 and machine is guest
        if pc == 0x10150:
            check_device_binding(kernel, prefix)
            assert machine.reg_read(UC_ARM_REG_R0) == 0x1000 and machine.reg_read(UC_ARM_REG_R1) == CLEAR
            before.append(bytes(kernel.mem_read(SHARED, 32768)))
            assert before[0] == kernel.mem_read(ALIAS, 32768)
            machine.hook_add(UC_HOOK_MEM_WRITE, write, begin=prefix + 0x1000, end=prefix + 0x8FFF)
        elif pc == 0x10154:
            expected = bytes(CLEAR) + before[0][CLEAR:]
            assert len(offsets) == CLEAR // 4
            assert guest.mem_read(prefix + 0x1000, 8192) == expected[:8192]
            assert kernel.mem_read(SHARED, 32768) == kernel.mem_read(ALIAS, 32768) == expected
            events.append(dict(event="CHIF shared buffer cleared", task=task, local=0x1000,
                               physical=SHARED, alias=ALIAS, length=CLEAR, stores=len(offsets),
                               before=hashlib.sha256(before[0]).hexdigest(),
                               after=hashlib.sha256(expected).hexdigest(), device_pages=4096))
        else:
            assert pc == 0x1018C and events[-1]["event"] == "CHIF shared buffer cleared"
            address = machine.reg_read(UC_ARM_REG_R7)
            value = machine.reg_read(UC_ARM_REG_R0)
            assert machine.reg_read(UC_ARM_REG_R2) == SHARED
            assert address == 0x1F02050 and value == ALIAS | 4
            assert page_descriptor(kernel, prefix + address - 80) == 0x80200FF2
            events.append(dict(event="CHIF device store pending", task=task, pc=pc, local=address,
                               physical=0x80200050, value=value, size=4, prefix=prefix))
            machine.emu_stop()

    for pc in (0x10150, 0x10154, 0x1018C):
        guest.hook_add(UC_HOOK_CODE, instruction, begin=pc, end=pc)
