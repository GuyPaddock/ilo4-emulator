"""Check the shared GPIO backlog behind a blocked BLACKBOX indexed read."""

from health_interface import task_name
from provider_clients import owner, queued
from retry_lookup import local_slot, word
from unicorn.arm_const import UC_ARM_REG_R6, UC_ARM_REG_R7


def observe_queue(cpu, interface, tasks, task, handle, request, selected):
    """Validate the queued VRD client independently of the currently paired sender."""
    server = interface.server
    reference = local_slot(cpu, word(cpu, task + 0x78), handle)
    endpoint = word(cpu, reference + 32)
    assert word(cpu, reference) == handle << 6 | 1
    assert endpoint == interface.binding["target"] and word(cpu, endpoint + 16) == server
    assert word(cpu, server + 16) == endpoint
    assert tasks[task] == 5 and task_name(cpu, task) == "gpio_mon"
    tree = queued(cpu, server, tasks, (1, 127, 190))
    assert tree[request] == task
    worker = interface.pair["worker"]
    rx = local_slot(cpu, word(cpu, worker + 0x78), 53)
    tx = word(cpu, rx + 40)
    client = owner(cpu, tx)
    assert owner(cpu, rx) == worker and word(cpu, tx + 40) == rx
    assert tx not in tree and word(cpu, client + 0x124) == tx and word(cpu, client + 0x158) == 21
    assert tasks[client] == 34
    members = sorted((tasks[sender], sender, node) for node, sender in tree.items())
    interface.gpio_indexed = True
    return dict(event="VRD queued behind BLACKBOX", task=task, request=request, worker=worker,
                server=server, paired=client, tx=tx, rx=rx, selected=selected, members=members)


def gpio_transfer(cpu, tasks, operation):
    """Restrict both directions of the worker's copies to observed client tasks."""
    assert operation in (59, 66)
    record = cpu.reg_read(UC_ARM_REG_R6 if operation == 66 else UC_ARM_REG_R7)
    client = owner(cpu, record)
    partition = tasks[client]
    assert (partition, client) in ((5, 0x22601000), (9, 0x22AE3000), (25, 0x240A0000), (34, 0x24BFE000))
    return (14, partition, 515) if operation == 66 else (partition, 14, 12)


def local_event(cpu, clients, task, handle, current, prefix, address, access, size, dram, base, pages):
    """Follow a shared-namespace send when dispatch selects the receiver before copying."""
    import ctypes
    from provider_usb import PlainEvent
    from single_page_service import backing
    from unicorn import UC_MEM_READ_UNMAPPED
    from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R9, UC_ARM_REG_R10

    assert (task, current, handle) == (0x240A0000, 0x240B1000, 113)
    assert word(cpu, task + 0x78) == word(cpu, current + 0x78)
    route = clients.resolve(cpu, task, handle)
    assert route["name"] == "iLOEvents" and route["worker"] == current
    assert address & ~0x1ffffff == prefix and access == UC_MEM_READ_UNMAPPED and size == 4
    tx = cpu.reg_read(UC_ARM_REG_R7)
    rx = cpu.reg_read(UC_ARM_REG_R6)
    assert owner(cpu, tx) == task and owner(cpu, rx) == current
    assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx and rx == route["receive"]
    src, dst = cpu.reg_read(UC_ARM_REG_R9), cpu.reg_read(UC_ARM_REG_R10)
    assert src == prefix + word(cpu, tx + 36) and dst == prefix + word(cpu, rx + 36)
    high = base + ctypes.sizeof(dram)
    pc = cpu.reg_read(UC_ARM_REG_PC)
    copy = None
    if pc == 0x200A38A0:
        assert address == src
    else:
        assert pc == 0x200A38A8 and address == dst
        copy = PlainEvent.capture(cpu, clients, clients.post[current], src, dst, access, size,
                                  base, high, handle, switched=True)
    physical = backing(cpu, address, 48, base, high) & ~4095
    page = address & ~4095
    cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + physical - base)
    pages.append(page)
    return copy
