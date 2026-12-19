"""Observe provider receive ownership across dispatches, without changing guest memory."""

from dataclasses import dataclass
import struct

from retry_lookup import local_slot, namespace_slots, word


@dataclass(frozen=True)
class Receive:
    task: int
    namespace: int
    handle: int
    record: int
    service: int
    endpoint: int

    @classmethod
    def resolve(cls, cpu, task, handle, service):
        namespace = word(cpu, task + 0x78)
        record = local_slot(cpu, namespace, handle)
        endpoint = local_slot(cpu, namespace, service)
        assert word(cpu, record) == handle << 6 | 5
        assert word(cpu, record + 32) << 9 & 0xFFFFFFFF == task
        assert word(cpu, endpoint) == service << 6 | 2
        return cls(task, namespace, handle, record, service, endpoint)

    def queued(self, cpu):
        assert self == self.resolve(cpu, self.task, self.handle, self.service)
        assert word(cpu, self.record + 40) == 127
        assert word(cpu, self.endpoint + 12) == self.record
        assert word(cpu, self.record + 60) & ~3 == self.endpoint + 12
        assert word(cpu, self.record + 52) == word(cpu, self.record + 56) == 0


def owned_requests(cpu, task):
    namespace = word(cpu, task + 0x78)
    return {h: address for h, address in namespace_slots(cpu, namespace)
            if word(cpu, address) == h << 6 | 5 and word(cpu, address + 32) << 9 & 0xFFFFFFFF == task}


def observe_result(cpu, posts, task, operation, handle, output):
    """Keep the identity at the successful return, before later task switches."""
    if operation == 59:
        post = Receive.resolve(cpu, task, handle, output)
        posts[task, handle] = post
        print("PROVIDER_RX", hex(task), handle, output, hex(post.record), hex(post.endpoint),
              hex(word(cpu, post.record + 40)), hex(word(cpu, post.record + 60)), flush=True)
    elif operation in (64, 66):
        posts.pop((task, handle), None)
    elif operation == 63:
        posts.pop((task, output), None)


def waiting_receive(cpu, posts, task, selected):
    """Prove a single queued receive and distinguish companion and inactive records."""
    assert selected != task and word(cpu, task + 0x158) == 21 and not word(cpu, task + 0x118)
    requests = owned_requests(cpu, task)
    companion = word(cpu, task + 0x124)
    assert companion in requests.values()
    post, = [p for (owner, _), p in posts.items() if owner == task]
    post.queued(cpu)
    assert requests[post.handle] == post.record != companion
    idle = []
    for handle, address in requests.items():
        if address == post.record:
            continue
        assert not any(word(cpu, address + i) for i in (40, 52, 56, 60))
        if address != companion:
            idle.append(handle)
    print("PROVIDER_WAIT", hex(task), hex(companion), post.handle, post.service, hex(post.record),
          hex(post.endpoint), hex(word(cpu, post.record + 60)), idle, flush=True)
    return dict(event="provider wait after earlier receive", task=task, handles=list(requests))


@dataclass(frozen=True)
class EventOffer:
    """Observe a client transferring an object alongside a 40-byte event."""

    sender: int
    post: Receive
    tx: int
    source: int
    target: int
    src_cursor: int
    dst_cursor: int
    origin: bytes
    before: bytes
    offered: int
    retained: int
    free: tuple[int, ...]

    @property
    def physical(self):
        return self.target & ~4095

    @classmethod
    def capture(cls, cpu, task, posts, prefix, address, access, size, low, high):
        from unicorn import UC_MEM_READ_UNMAPPED
        from unicorn.arm_const import UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10
        from single_page_service import backing

        tx, rx, src, dst = (cpu.reg_read(r) for r in (UC_ARM_REG_R7, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_R10))
        assert word(cpu, tx + 32) << 9 & 0xFFFFFFFF == task
        post, = [p for p in posts.values() if p.record == rx]
        assert post == Receive.resolve(cpu, post.task, post.handle, post.service)
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        assert src == prefix + word(cpu, tx + 36) and dst == address
        assert dst & 0x1FFFFFF == word(cpu, rx + 36)
        assert access == UC_MEM_READ_UNMAPPED and size == 4
        source = backing(cpu, src, 48, low, high)
        target = backing(cpu, dst, 48, low, high)
        assert source // 4096 != target // 4096
        origin = bytes(cpu.mem_read(source & ~4095, 4096))
        before = bytes(cpu.mem_read(target & ~4095, 4096))
        kind, payload, length, used = struct.unpack_from("<4I", origin, source % 4096)
        assert (kind, length, used) == (1, 40, 0)
        kind, output, capacity, done = struct.unpack_from("<4I", before, target % 4096)
        assert (kind, capacity, done) == (1, 40, 0)
        assert payload // 4096 == src % (1 << 25) // 4096 and payload % 4096 <= 4056
        assert output // 4096 == dst % (1 << 25) // 4096 and output % 4096 <= 4056
        kind, offer, length, done = struct.unpack_from("<4I", origin, source % 4096 + 16)
        assert (kind, length, done) == (66, 0, 0)
        assert struct.unpack_from("<4I", origin, source % 4096 + 32) == (128, 0, 0, 0)
        offered = local_slot(cpu, word(cpu, task + 0x78), offer)
        retained = word(cpu, offered + 16)
        assert word(cpu, offered) == offer << 6 | 2 and word(cpu, retained) & 63 == 2
        assert word(cpu, retained + 16) == offered
        free = tuple(h for h, r in namespace_slots(cpu, post.namespace) if word(cpu, r) == h << 6)
        return cls(task, post, tx, source, target, src - prefix, dst & 0x1FFFFFF, origin, before, offered, retained, free)

    def complete(self, cpu):
        rx = self.post.record
        assert word(cpu, self.tx + 40) == rx and word(cpu, rx + 40) == self.tx
        assert word(cpu, self.tx + 36) == self.src_cursor + 32
        assert word(cpu, rx + 36) == self.dst_cursor + 32
        start, end = self.source % 4096, self.target % 4096
        offer = struct.unpack_from("<I", self.origin, start + 20)[0]
        assert word(cpu, self.offered) == offer << 6
        received = word(cpu, self.target + 20)
        assert received in self.free
        endpoint = local_slot(cpu, self.post.namespace, received)
        assert word(cpu, endpoint) == received << 6 | 2
        assert word(cpu, endpoint + 16) == self.retained and word(cpu, self.retained + 16) == endpoint
        source, target = bytearray(self.origin), bytearray(self.before)
        payload = struct.unpack_from("<I", source, start + 4)[0] % 4096
        output = struct.unpack_from("<I", target, end + 4)[0] % 4096
        target[output:output + 40] = source[payload:payload + 40]
        extra = struct.unpack_from("<4I", target, end + 16)
        assert (extra[0], extra[2], extra[3]) == (4, 22, 0)
        struct.pack_into("<I", source, start + 28, 1)
        struct.pack_into("<9I", target, end + 12, 40, 2, received, 0, 1, *extra)
        assert cpu.mem_read(self.source & ~4095, 4096) == source
        assert cpu.mem_read(self.physical, 4096) == target
        return dict(event="provider event with endpoint transferred", task=self.sender, worker=self.post.task,
                    tx=self.tx, rx=rx, offered=offer, acquired=received, endpoint=endpoint, peer=self.retained,
                    sender_slot=self.offered, length=40, service=self.post.endpoint)
