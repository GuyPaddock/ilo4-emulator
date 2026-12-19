"""Observe startup of the USB interrupt task with no external IRQ injection."""

from dataclasses import dataclass, field
import struct

from unicorn.arm_const import UC_ARM_REG_PC
from initial_task_services import page_descriptor
from retry_lookup import local_slot, word


@dataclass
class UsbStartup:
    """A write-only sink for one specific initialization sequence, with no read model."""

    task: int
    prefix: int
    events: list
    writes: list = field(default_factory=list)
    handle: int = 0
    slot: int = 0
    target: int = 0
    driver: int = 0

    def bind(self, cpu, guest, page):
        assert page == self.prefix + 0x1f13000
        assert page_descriptor(cpu, page) == 0xc0010ff2
        assert word(cpu, 0x203b5b4c) == self.task
        assert not self.writes
        guest.mmio_map(page, 4096, self.read, None, self.write, None)

    @staticmethod
    def read(machine, offset, size, data):
        raise AssertionError(("unmodeled USB read", offset, size))

    def write(self, machine, offset, size, value, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        expected = [(0x1a5e8, 4, 4, 0x1ff), (0x1a5f4, 12, 4, 0xffff01ff)]
        assert len(self.writes) < len(expected)
        assert (pc, offset, size, value) == expected[len(self.writes)]
        self.writes.append(offset)
        self.events.append(dict(event="USB store observed without hardware effect", task=self.task,
                                pc=pc, physical=0xc0010000 + offset, value=value, size=size))

    def before_wait(self, cpu, guest, handle):
        assert self.writes == [4, 12] and not self.handle
        address = self.prefix + 0x74c68
        descriptor = page_descriptor(cpu, address & ~4095)
        assert descriptor & 4095 == 0xffe
        assert handle == word(cpu, (descriptor & ~4095) + address % 4096)
        assert handle == int.from_bytes(guest.mem_read(address, 4), "little")
        namespace = word(cpu, self.task + 0x78)
        slot = local_slot(cpu, namespace, handle)
        assert word(cpu, slot) == handle << 6 | 1 and word(cpu, slot + 16) == namespace
        target = word(cpu, slot + 32)
        assert word(cpu, target) & 63 == 8 and word(cpu, target + 16) == word(cpu, 0x203b5670)
        driver = word(cpu, target + 28)
        assert word(cpu, driver + 0x44) == 6
        assert cpu.mem_read(word(cpu, driver + 0x40), 7) == b"IODUSB\0"
        assert not word(cpu, target + 12)
        self.handle, self.slot, self.target, self.driver = handle, slot, target, driver
        self.events.append(dict(event="USB wait operand", task=self.task, handle=handle, slot=self.slot,
                                target=target, driver=driver, name="IODUSB", local=0x74c68))

    def blocked(self, cpu, selected):
        """Verify the request linked to the root driver and the scheduler's next task."""
        task = self.task
        assert self.handle and selected != task and word(cpu, 0x203b5b4c) == selected
        assert word(cpu, selected + 0x158) == 0 and word(cpu, task + 0x158) == 21
        assert word(cpu, self.slot + 32) == self.target and word(cpu, self.target + 28) == self.driver
        request = word(cpu, task + 0x124)
        assert request and not word(cpu, task + 0x118)
        assert word(cpu, self.target + 12) == request
        assert word(cpu, request + 60) & ~3 == self.target + 12
        assert word(cpu, request + 32) << 9 & 0xffffffff == task
        assert word(cpu, request + 40) == word(cpu, task + 0x90)
        return dict(event="USB interrupt task queued on driver", task=task, selected=selected,
                    handle=self.handle, target=self.target, request=request,
                    priority=word(cpu, request + 40), resume=word(cpu, task + 28))


@dataclass
class UsbControl:
    """Exploratory USB register. No bus activity or interrupts are generated."""

    value: int = 0
    sample: int | None = None
    waiter: UsbStartup | None = None
    request: int = 0

    def remember_wait(self, cpu, worker, selected):
        assert self.waiter is None
        row = worker.blocked(cpu, selected)
        self.request = row["request"]
        self.waiter = worker
        return row

    def verify_wait(self, cpu):
        worker = self.waiter
        assert worker and self.request
        assert word(cpu, worker.task + 0x158) == 21 and word(cpu, worker.task + 0x124) == self.request
        assert word(cpu, self.request + 60) & ~3 == worker.target + 12
        assert word(cpu, worker.target + 12) == self.request
        assert word(cpu, worker.slot + 32) == worker.target and word(cpu, worker.target + 28) == worker.driver
        return dict(event="USB interrupt wait still linked", task=worker.task, target=worker.target,
                    request=self.request, control=self.value)

    def bind(self, cpu, guest, page, task, events):
        assert page_descriptor(cpu, page) == 0xc0010ff2
        assert word(cpu, 0x203b5b4c) == task
        context = (task, events)
        guest.mmio_map(page, 4096, self.read, context, self.write, context)

    def read(self, machine, offset, size, context):
        task, events = context
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert (offset, size, pc) == (0x14, 4, 0x1974c)
        assert self.sample is None
        self.sample = self.value
        events.append(dict(event="modeled USB control read", task=task, pc=pc,
                           physical=0xc0010000 + offset, size=size, value=self.value))
        return self.value

    def write(self, machine, offset, size, value, context):
        task, events = context
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert (offset, size, pc) == (0x14, 4, 0x19758)
        assert self.sample is not None and value == self.sample | 0x800
        self.value, self.sample = value, None
        events.append(dict(event="modeled USB control store", task=task, pc=pc,
                           physical=0xc0010000 + offset, size=size, value=value))


def inline_path(client):
    """A same-page path needs no second mapping fault during the native copy."""
    ptr, size = struct.unpack_from("<2I", client.page, client.descriptor % 4096 + 20)
    assert size == len(client.path)
    if not size or ptr // 4096 != client.descriptor // 4096:
        return b""
    offset = ptr % 4096
    assert offset + size <= 4096
    result = client.page[offset:offset + size]
    assert result == client.path
    return result


def endpoint_wait(cpu, task, handle, selected):
    namespace = word(cpu, task + 0x78)
    slot = local_slot(cpu, namespace, handle)
    if word(cpu, slot) == handle << 6 | 1:
        assert word(cpu, slot + 16) == namespace
        endpoint = word(cpu, slot + 32)
        assert word(cpu, endpoint) & 63 == 2
    else:
        assert word(cpu, slot) == handle << 6 | 2
        endpoint = slot
    peer = word(cpu, endpoint + 16)
    assert word(cpu, peer) & 63 == 2 and word(cpu, peer + 16) == endpoint
    assert word(cpu, task + 0x158) == 21 and not word(cpu, task + 0x118)
    request = word(cpu, task + 0x124)
    assert request and word(cpu, endpoint + 12) == request
    assert word(cpu, request + 60) & ~3 == endpoint + 12
    assert word(cpu, request + 32) << 9 & 0xffffffff == task
    assert word(cpu, request + 40) == word(cpu, task + 0x90)
    return dict(event="task queued on endpoint", task=task, slot=slot, handle=handle, endpoint=endpoint,
                peer=peer, request=request, selected=selected)


@dataclass(frozen=True)
class PlainEvent:
    client: int
    worker: int
    tx: int
    rx: int
    source: int
    destination: int
    src: int
    dst: int
    before: bytes
    expected: bytes

    @classmethod
    def capture(cls, cpu, clients, post, src, dst, access, size, low, high, direct_handle=None):
        from unicorn import UC_MEM_READ_UNMAPPED
        from unicorn.arm_const import UC_ARM_REG_R6, UC_ARM_REG_R7
        from provider_clients import owner
        from single_page_service import backing

        assert access == UC_MEM_READ_UNMAPPED and size == 4
        tx, rx = cpu.reg_read(UC_ARM_REG_R7), cpu.reg_read(UC_ARM_REG_R6)
        client = owner(cpu, tx)
        assert owner(cpu, rx) == post.task and rx == post.record
        if direct_handle is None:
            assert clients.pending[client] == tx and clients.routes[client] == rx
        else:
            assert client == word(cpu, 0x203B5B4C) and client not in clients.pending
            bound = clients.resolve(cpu, client, direct_handle)
            assert bound["receive"] == rx and bound["server"] == post.endpoint
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        assert word(cpu, tx + 36) == src % (1 << 25) and word(cpu, rx + 36) == dst % (1 << 25)
        source = backing(cpu, src, 48, low, high)
        destination = backing(cpu, dst, 48, low, high)
        assert source // 4096 != destination // 4096
        origin = bytes(cpu.mem_read(source & ~4095, 4096))
        expected = bytearray(cpu.mem_read(destination & ~4095, 4096))
        start, end = source % 4096, destination % 4096
        kind, data, length, used = struct.unpack_from("<4I", origin, start)
        assert (kind, length, used) == (1, 40, 0)
        assert struct.unpack_from("<8I", origin, start + 16) == (64, 0, 0, 0, 128, 0, 0, 0)
        kind, output, capacity, done = struct.unpack_from("<4I", expected, end)
        assert (kind, capacity, done) == (1, 40, 0)
        extra = struct.unpack_from("<4I", expected, end + 16)
        assert (extra[0], extra[2], extra[3]) == (4, 22, 0)
        assert data // 4096 == src % (1 << 25) // 4096 and output // 4096 == dst % (1 << 25) // 4096
        assert max(output % 4096, data % 4096) <= 4056
        expected[output % 4096:output % 4096 + 40] = origin[data % 4096:data % 4096 + 40]
        struct.pack_into("<5I", expected, end + 12, 40, 0, 0, 0, 1)
        struct.pack_into("<4I", expected, end + 32, *extra)
        return cls(client, post.task, tx, rx, source, destination, src, dst, origin, bytes(expected))

    def complete(self, cpu):
        assert word(cpu, self.tx + 40) == self.rx and word(cpu, self.rx + 40) == self.tx
        assert word(cpu, self.tx + 36) == self.src % (1 << 25) + 32
        assert word(cpu, self.rx + 36) == self.dst % (1 << 25) + 32
        assert cpu.mem_read(self.source & ~4095, 4096) == self.before
        assert cpu.mem_read(self.destination & ~4095, 4096) == self.expected
        return dict(event="provider event without object", task=self.client, worker=self.worker,
                    tx=self.tx, rx=self.rx, length=40)


def observed_binding(cpu, clients, task, handle):
    """Match an existing endpoint pair to a caller using its own handle."""
    namespace = word(cpu, task + 0x78)
    if not 0 < handle <= word(cpu, namespace + 0x38):
        return None
    slot = local_slot(cpu, namespace, handle)
    if word(cpu, slot) != handle << 6 | 1:
        return None
    target = word(cpu, slot + 32)
    matches = {(r["server"], r["worker"], r["receive"], r["name"])
               for r in clients.bindings.values() if r["endpoint"] == target}
    if not matches:
        return None
    (server, worker, receive, name), = matches
    assert word(cpu, slot + 16) == namespace
    assert word(cpu, target + 16) == server and word(cpu, server + 16) == target
    post = clients.post[worker]
    assert post.record == receive and post.endpoint == server
    return dict(event="provider binding resolved by endpoint", name=name, task=task, handle=handle,
                reference=slot, endpoint=target, server=server, worker=worker, receive=receive)


def payload_fragments(cpu, prefix, pointer, length, low, high):
    """Translate each part of a bounded PJFS request in the current client view."""
    assert 0 < length <= 2048 and 0 < pointer <= (1 << 25) - length
    done = 0
    while done < length:
        address = prefix + pointer + done
        size = min(4096 - address % 4096, length - done)
        pte = page_descriptor(cpu, address & ~4095)
        physical = pte & ~4095
        assert pte & 4095 in (0xffe, 0xaae) and low <= physical <= high - 4096
        yield address, physical, bytes(cpu.mem_read(physical + address % 4096, size))
        done += size


def large_view(cpu, task, prefix):
    """Check all 4096 small-page translations without mapping a host device."""
    namespace = word(cpu, task + 0x78)
    view = local_slot(cpu, namespace, 33)
    source = local_slot(cpu, namespace, 141)
    assert word(cpu, source) == 141 << 6 | 1 and word(cpu, view) == 33 << 6 | 1
    view, source = word(cpu, view + 32), word(cpu, source + 32)
    assert word(cpu, view + 48) == source and word(cpu, source + 52) == view
    assert (word(cpu, view + 24), word(cpu, view + 28)) == (0x600000, 0x15fffff)
    assert (word(cpu, source + 24), word(cpu, source + 28)) == (0x83000000, 0x83ffffff)
    for offset in range(0, 0x1000000, 4096):
        assert page_descriptor(cpu, prefix + 0x600000 + offset) == 0x83000ff2 + offset
    return dict(event="USB large view verified", task=task, source=source, view=view,
                start=0x600000, physical=0x83000000, pages=4096)
