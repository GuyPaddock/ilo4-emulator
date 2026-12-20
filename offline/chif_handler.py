"""Observe CHIF task startup and the shared records it prepares for doorbell events."""

import hashlib
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import (
    UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP,
)

from initial_task_services import page_descriptor
from retry_lookup import word
from smif_memory import ALIAS, CLEAR, SHARED

DRIVER = 0x200EF4A8
HANDLER = 0x13FC0
CONFIG = (0x1000, 0x2000, 0x1F020D0, 0x1F020D4, 0, 0, 0, 0)


def shared_records():
    """Each 128-byte record has a local pointer at +64 to a 100-byte area."""
    data = bytearray(CLEAR)
    for index in range(32):
        struct.pack_into("<I", data, index * 128 + 64, 0x2000 + index * 100)
    return data


def observe(kernel, guest, task, prefix, events):
    """Capture the constructor, activation argument and handler's first lookup."""
    stores = []

    def record(machine, access, address, width, value, data):
        assert width == 4 and not address % 4
        offset = address - prefix - 0x1000
        assert 0 <= offset < CLEAR
        stores.append((offset, value))

    def visit(machine, pc, width, data):
        reg = machine.reg_read
        sp = reg(UC_ARM_REG_SP)
        fields = dict(task=task, pc=pc, prefix=prefix)
        if pc in (0x10218, 0x10220):
            name, output = struct.unpack("<2I", machine.mem_read(prefix + sp, 8))
            assert machine.mem_read(prefix + name, 13) == b"chif_handler\0"
            assert output == 0x9B5AC
            assert (reg(UC_ARM_REG_R0), reg(UC_ARM_REG_R1), reg(UC_ARM_REG_R2),
                    reg(UC_ARM_REG_R3)) == (127, HANDLER, 0, 4096)
            events.append(dict(event="CHIF handler constructor", entry=HANDLER, priority=127,
                               stack_bytes=4096, output=output, **fields))
        elif pc == 0x10234:
            handle = reg(UC_ARM_REG_R0)
            assert machine.mem_read(prefix + 0x9B5AC, 4) == struct.pack("<I", handle)
            events.append(dict(event="CHIF handler activation call", handle=handle, **fields))
        elif pc == HANDLER:
            if kernel is None:
                config = machine.mem_read(prefix + 0x93968, 32)
            else:
                entry = page_descriptor(kernel, prefix + 0x93000)
                assert entry & 4095 == 0xFFE
                config = kernel.mem_read((entry & ~4095) + 0x968, 32)
            assert struct.unpack("<8I", config) == CONFIG
            events.append(dict(event="CHIF handler entry", stack=sp, **fields))
            machine.hook_add(UC_HOOK_MEM_WRITE, record, begin=prefix + 0x1000, end=prefix + 0x8FFF)
        elif pc == 0x14004:
            assert reg(UC_ARM_REG_R0) == sp + 28
            assert machine.mem_read(prefix + reg(UC_ARM_REG_R1), 12) == b"IODDOORBELL\0"
            assert len(stores) == 2048
            assert stores[:CLEAR // 4] == [(offset, 0) for offset in range(0, CLEAR, 4)]
            assert [(o, v) for o, v in stores if v] == [
                (128 * i + 64, 0x2000 + 100 * i) for i in range(32)]
            expected = shared_records()
            assert machine.mem_read(prefix + 0x1000, CLEAR) == expected
            if kernel is not None:
                assert kernel.mem_read(SHARED, CLEAR) == kernel.mem_read(ALIAS, CLEAR) == expected
            events.append(dict(event="CHIF handler records ready", name="IODDOORBELL",
                               stores=len(stores), digest=hashlib.sha256(expected).hexdigest(), **fields))

    for site in (0x10218, 0x10220, 0x10234, HANDLER, 0x14004):
        guest.hook_add(UC_HOOK_CODE, visit, begin=site, end=site)


def bind_parent(kernel, guest, prefix, task, events, sample):
    """Record the parent writes, with only bit zero varied in the intervening halfword read."""
    page = prefix + 0x1F02000
    assert sample in (0, 1) and page_descriptor(kernel, page) == 0x80200FF2
    order = [(0x10244, 0xD4, 4, 0x4000000), (0x10248, 0xB2, 2, sample)]
    if sample:
        order.append((0x10258, 0xD4, 4, 1))

    def access(machine, offset, width, value, writing):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert machine is guest and word(kernel, 0x203B5B4C) == task
        assert order and order[0] == (pc, offset, width, value)
        assert writing == (pc != 0x10248)
        order.pop(0)
        events.append(dict(event="CHIF parent register write" if writing else "synthetic CHIF parent read",
                           task=task, pc=pc, physical=0x80200000 + offset, size=width, value=value))

    def read(machine, offset, width, data):
        access(machine, offset, width, sample, False)
        return sample

    def write(machine, offset, width, value, data):
        access(machine, offset, width, value, True)

    def complete(machine, pc, size, data):
        assert not order

    guest.mmio_map(page, 4096, read, None, write, None)
    guest.hook_add(UC_HOOK_CODE, complete, begin=0x1025C, end=0x1025C)


def bind_doorbell(kernel, guest, prefix, task, events, reject):
    """Use an inactive input twice. No interrupt or device state is injected."""
    page = prefix + 0x1F02000
    assert page_descriptor(kernel, page) == 0x80200FF2
    sites = iter((0x13BA0, 0x14A7C))

    def read(machine, offset, width, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert (pc, offset, width) == (next(sites), 0xD0, 4)
        assert word(kernel, 0x203B5B4C) == task
        events.append(dict(event="synthetic quiet doorbell", task=task, pc=pc,
                           physical=0x802000D0, size=width, value=0))
        return 0

    guest.mmio_map(page, 4096, read, None, reject, None)


def watch_driver(kernel, task, events):
    def observe_entry(machine, pc, size, data):
        assert word(kernel, 0x203B5B4C) == task
        arg = machine.reg_read(UC_ARM_REG_R2)
        if pc in (0x2001B9AC, 0x2001BA8C):
            assert machine.reg_read(UC_ARM_REG_R0) == DRIVER
            assert machine.reg_read(UC_ARM_REG_R1) == 0xFFFFFFFF
            assert arg == (0 if pc == 0x2001B9AC else task + 12)
            events.append(dict(event="native doorbell callback", task=task, pc=pc, argument=arg,
                               driver=DRIVER, count=word(kernel, DRIVER + 0x14C)))
        else:
            assert machine.reg_read(UC_ARM_REG_R0) + machine.reg_read(UC_ARM_REG_R6 if pc == 0x20015F50 else UC_ARM_REG_R5) == 0x201294FA
            events.append(dict(event="native doorbell byte store", task=task, pc=pc,
                               value=machine.reg_read(UC_ARM_REG_R1)))

    return [kernel.hook_add(UC_HOOK_CODE, observe_entry, begin=pc, end=pc)
            for pc in (0x2001B9AC, 0x2001BA8C, 0x20015F50, 0x20015EF0)]


def device_wait(kernel, task, selected, reference):
    target = word(kernel, reference + 32)
    assert word(kernel, reference) == 131 << 6 | 1
    assert word(kernel, reference + 16) == word(kernel, task + 0x78)
    assert word(kernel, target) & 63 == 8 and word(kernel, target + 28) == DRIVER
    node = word(kernel, task + 0x124)
    assert not word(kernel, task + 0x118) and word(kernel, task + 0x158) == 21
    assert word(kernel, target + 12) == node and word(kernel, node + 60) == (target + 12) | 1
    assert (word(kernel, node + 32) << 9) & 0xFFFFFFFF == task
    assert word(kernel, node + 40) == word(kernel, task + 0x90) == 127
    return dict(event="CHIF waiting on doorbell", task=task, selected=selected, reference=reference,
                target=target, driver=DRIVER, request=node)


def registration(kernel, task):
    """Verify the resulting live simulated directory record and both connection ends."""
    directory = word(kernel, 0x20009C00)
    table = bytes(kernel.mem_read(directory, 102400))
    offset, = [i for i in range(0, len(table), 100) if table.startswith(b"smif_service\0", i)]
    slot = struct.unpack_from("<I", table, offset + 88)[0]
    assert word(kernel, slot) & 63 == 3
    endpoint = word(kernel, slot + 4)
    peer = word(kernel, endpoint + 16)
    assert word(kernel, endpoint) & 63 == word(kernel, peer) & 63 == 2
    assert word(kernel, peer + 16) == endpoint and endpoint != peer
    return dict(event="SMIF directory record verified", task=task, index=offset // 100,
                registration=slot, endpoint=endpoint, peer=peer)


def finish(network, events, sntp_boundary, smif_boundary):
    import json
    from chif_log import finish as finish_logging

    start, = [i for i, row in enumerate(events) if row["event"] == "CHIF handler constructor"]
    assert events[start - 1]["pc"] == 0x101EC
    print("CHIF_HANDLER", json.dumps(events[start:]), flush=True)
    finish_logging(network, events[:start], sntp_boundary, smif_boundary)


def clock_reader(kernel, task, events):
    def read(machine, offset, width, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert width == 4 and (pc, offset) in ((0xCFBE0, 152), (0xCFBE4, 156), (0xCFBF4, 152), (0xCFBF8, 156))
        value = word(kernel, 0xC0000000 + offset)
        events.append(dict(event="REST board clock read", task=task, pc=pc, offset=offset, value=value))
        return value

    return read


def next_record(cpu, namespace, partition, name):
    """Recognize only a one-slot extension within the already backed last leaf."""
    total, inline, count, directory = struct.unpack("<4I", cpu.mem_read(namespace + 0x38, 16))
    assert partition == 11 and (name, total) in (("BLACKBOX", 298), ("xeplat_service", 299))
    assert count == 53 and word(cpu, namespace + 0x4C) == total - count
    index, offset = divmod(total - count, 64)
    assert offset
    leaf = word(cpu, directory + 4 * index)
    assert leaf and not leaf % 4096 and cpu.mem_read(leaf + offset * 64, 64) == bytes(64)
    return total, inline, count, directory, leaf


def verify_growth(cpu, namespace, handle, before):
    from retry_lookup import local_slot

    total, inline, count, directory, leaf = before
    assert handle == total + 1
    assert struct.unpack("<4I", cpu.mem_read(namespace + 0x38, 16)) == (handle, inline, count, directory)
    assert word(cpu, namespace + 0x4C) == handle - count
    assert local_slot(cpu, namespace, handle) == leaf + (total - count) % 64 * 64


def service_wait(cpu, turn, record):
    from provider_receive import Receive

    dispatch, post, switch = turn
    task = record["task"]
    assert dispatch["task"] == switch["task"] == task
    assert (post["handle"], post["operation"], post["status"], post["r3"]) == (301, 59, 0, 304)
    assert (switch["handle"], switch["operation"], switch["state"]) == (1, 56, 21)
    assert word(cpu, task + 0x158) == 21 and not word(cpu, task + 0x118)
    receive = Receive.resolve(cpu, task, post["handle"], post["r3"])
    receive.queued(cpu)
    assert registration(cpu, task) == record and receive.endpoint == record["peer"]
    local = word(cpu, receive.record + 36)
    start, end = struct.unpack("<2I", cpu.mem_read(task + 0x1EC, 8))
    assert local == 0xFE3E4 and local + 48 <= start
    page = page_descriptor(cpu, dispatch["prefix"] + (local & ~4095))
    assert page & 4095 == 0xFFE
    table = cpu.mem_read((page & ~4095) + local % 4096, 48)
    kind, payload, length, used = struct.unpack_from("<4I", table)
    assert (kind, length, used) == (4, 3148, 0)
    assert struct.unpack_from("<8I", table, 16) == (20, 0, 0, 0, 148, 0, 0, 0)
    assert payload == 0xFE48C and local + 48 <= payload <= start - length
    for address in range(payload & ~4095, payload + length, 4096):
        assert page_descriptor(cpu, dispatch["prefix"] + address) & 4095 == 0xFFE
    return dict(event="SMIF receive posted", task=task, request=receive.record, peer=receive.endpoint,
                descriptor=local, buffer=payload, capacity=length, stack=[start, end])
