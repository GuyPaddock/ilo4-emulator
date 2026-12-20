"""Check the two observed acquisitions of already registered log queues."""

from dataclasses import dataclass
import hashlib
import struct

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC

from retry_lookup import local_slot, word


@dataclass(frozen=True)
class QueueClient:
    name: str
    task: int
    descriptor: int
    slot: int
    refs: tuple[int, ...] = ()

    @classmethod
    def before(cls, cpu, guest, task, partition, prefix, local):
        name = {36: "lcq_amail", 37: "lcq_syslog"}[partition]
        lo, hi = word(cpu, task + 0x1EC), word(cpu, task + 0x1F0)
        assert lo <= local <= hi - 32
        kind, ptr, size, used = struct.unpack("<4I", guest.mem_read(prefix + local, 16))
        payload = f"procure name={name} passwd=MessageQueue\0".encode("ascii")
        assert (kind, size, used) == (65, len(payload), 0)
        assert lo <= ptr <= hi - size and guest.mem_read(prefix + ptr, size) == payload
        slot = 102 if partition == 36 else 100
        namespace = word(cpu, task + 0x78)
        for handle in range(slot, slot + 3):
            assert word(cpu, local_slot(cpu, namespace, handle)) == handle << 6
        return cls(name, task, local, slot)

    def returned(self, cpu, guest, prefix, request):
        lo, hi = word(cpu, self.task + 0x1EC), word(cpu, self.task + 0x1F0)
        cursor = word(cpu, request + 36)
        assert lo + 48 <= cursor <= hi and word(cpu, request + 40) == 0
        assert struct.unpack("<4I", guest.mem_read(prefix + self.descriptor + 16, 16)) == (0, 0, 1024, 1)
        namespace = word(cpu, self.task + 0x78)
        rows = struct.iter_unpack("<4I", guest.mem_read(prefix + cursor - 48, 48))
        refs = []
        for i, (kind, handle, _, count) in enumerate(rows):
            assert (kind, handle, count) == ((2, 2, 130)[i], self.slot + i, 1)
            ref = local_slot(cpu, namespace, handle)
            assert word(cpu, ref) == (handle << 6) | 1 and word(cpu, ref + 16) == namespace
            target = word(cpu, ref + 32)
            assert word(cpu, target) & 63 == (4, 9, 9)[i]
            refs.append(target)
        assert len(set(refs)) == 3
        return QueueClient(self.name, self.task, self.descriptor, self.slot, tuple(refs))

    def verify(self, cpu, handle, local, physical):
        source = self.refs[0]
        namespace = word(cpu, self.task + 0x78)
        owner = word(cpu, source + 20)
        assert owner != namespace
        for i, target in enumerate(self.refs):
            ref = local_slot(cpu, namespace, self.slot + i)
            assert word(cpu, ref + 32) == target
            assert local_slot(cpu, owner, word(cpu, target) >> 6) == target
        view = local_slot(cpu, namespace, handle)
        assert word(cpu, view) == (handle << 6) | 4 and word(cpu, view + 20) == namespace
        assert handle == self.slot + 3 and word(cpu, view + 48) == source and word(cpu, view + 60) == 1
        assert word(cpu, view + 24) == local and word(cpu, view + 28) == local + 4095
        assert word(cpu, source + 24) == physical and word(cpu, source + 28) == physical + 4095
        assert word(cpu, view + 52) == word(cpu, view + 56) == word(cpu, source + 52)
        assert word(cpu, word(cpu, source + 52) + 48) == source
        return dict(event="log queue client mapping", name=self.name, task=self.task, owner=owner,
                    local=local, physical=physical, descriptor=self.descriptor, view=view,
                    first_handle=self.slot, targets=list(self.refs), handles=[word(cpu, t) >> 6 for t in self.refs],
                    ready=self.slot + 2, sha256=hashlib.sha256(cpu.mem_read(physical, 4096)).hexdigest())

    def observe_attach(self, cpu, guest, page, physical, events):
        expected = bytearray(cpu.mem_read(physical, 4096))
        assert struct.unpack_from("<I", expected, 32) == (1,)
        struct.pack_into("<I", expected, 32, 2)
        stores = []

        def store(machine, access, address, size, value, data):
            assert not stores and machine.reg_read(UC_ARM_REG_PC) == 0x1782F44
            assert (address - page, size, value) == (32, 4, 2)
            stores.append(address)

        def finish():
            assert stores == [page + 32]
            assert guest.mem_read(page, 4096) == cpu.mem_read(physical, 4096) == expected
            events.append(dict(event="log queue client store verified", task=self.task, name=self.name,
                               pc=0x1782F44, physical=physical, offset=32, previous=1, value=2))

        guest.hook_add(UC_HOOK_MEM_WRITE, store, begin=page, end=page + 4095)
        return finish
