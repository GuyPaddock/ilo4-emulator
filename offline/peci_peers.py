"""Check CHIF clients scheduled while HEALTH waits for the second PECI domain."""

import struct

from unicorn import UC_HOOK_MEM_WRITE, UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from provider_clients import owner
from provider_receive import Receive
from retry_lookup import local_slot, word

# Partition, queue number, first received handle, view, publisher handle, local page, load PC.
CLIENTS = {
    7: (18, 123, 257, 365, 0xF000, 0x59C4C),
    8: (16, 194, 197, 369, 0xC000, 0xAF290),
    34: (17, 202, 257, 373, 0xF000, 0x5CCDC),
}


def channel(partition, name):
    return partition in CLIENTS and name == f"CHIF_SVC_MSGQ_{CLIENTS[partition][0]}"


def attach(cpu, guest, task, partition, page, prefix, physical, address, access, size, events):
    number, first, handle, source_handle, local, pc = CLIENTS[partition]
    assert (address, access, size) == (page, UC_MEM_READ_UNMAPPED, 4)
    assert guest.reg_read(UC_ARM_REG_PC) == pc and word(cpu, 0x203B5B4C) == task
    assert page - prefix == local and page_descriptor(cpu, page) == physical | 0xFF2
    ns = word(cpu, task + 0x78)
    view = local_slot(cpu, ns, handle)
    if handle == 257:
        assert word(cpu, view) == handle << 6 | 1 and word(cpu, view + 16) == ns
        view = word(cpu, view + 32)
    assert word(cpu, view) & 63 == 4 and word(cpu, view + 20) == ns
    assert word(cpu, view + 60) == 1
    source = word(cpu, view + 48)
    publisher = word(cpu, source + 20)
    assert publisher != ns and source == local_slot(cpu, publisher, source_handle)
    for record, start in ((view, local), (source, physical)):
        assert (word(cpu, record + 24), word(cpu, record + 28)) == (start, start + 4095)
    for index, offset in enumerate((0, 2, 3)):
        ref = local_slot(cpu, ns, first + index)
        assert word(cpu, ref) == (first + index) << 6 | 1 and word(cpu, ref + 16) == ns
        assert word(cpu, ref + 32) == local_slot(cpu, publisher, source_handle + offset)
    before = bytearray(cpu.mem_read(physical, 4096))
    assert struct.unpack_from("<I", before, 24) == (1,)
    struct.pack_into("<I", before, 24, 2)
    stores = []

    def store(machine, access, addr, width, value, data):
        assert machine.reg_read(UC_ARM_REG_PC) == 0x1782F44
        assert (addr - page, width, value) == (24, 4, 2)
        stores.append(addr)

    def finish():
        assert stores == [page + 24]
        assert guest.mem_read(page, 4096) == cpu.mem_read(physical, 4096) == before
        events.append(dict(event="CHIF client attached", task=task, partition=partition, number=number,
                           source=source, source_handle=source_handle, view=view, physical=physical,
                           local=local, handle=handle, first=first, offset=24, value=2))

    guest.hook_add(UC_HOOK_MEM_WRITE, store, begin=page, end=page + 4095)
    return finish


def busy_lookup(cpu, clients, task, row, tasks):
    """Account for the active client without marking an occupied receive as queued."""
    assert row["name"] == "TM_SVC" and row["response_word"] == 0 and tasks[task] in (8, 34)
    server = word(cpu, row["target"] + 16)
    post, = [p for p in clients.post.values() if p.endpoint == server]
    assert post == Receive.resolve(cpu, post.task, post.handle, post.service)
    assert word(cpu, server + 16) == row["target"] and not word(cpu, server + 12)
    peer = word(cpu, post.record + 40)
    active = owner(cpu, peer)
    assert tasks[active] == 7 and clients.pending[active] == peer and clients.routes[active] == post.record
    assert word(cpu, peer + 40) == post.record and word(cpu, active + 0x124) == peer
    assert word(cpu, active + 0x158) == 21 and not word(cpu, active + 0x118)
    binding = dict(event="client bound to busy provider receive", task=task, name=row["name"],
                   handle=row["handle"], endpoint=row["target"], server=server, worker=post.task,
                   receive=post.record, request_handle=post.handle)
    clients.bindings[task, row["handle"]] = binding
    return dict(row, event="busy TM_SVC lookup", active=active, peer=peer, **{
        k: binding[k] for k in ("worker", "server", "receive")})
