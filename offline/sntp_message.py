"""Check SNTPService and LogService transfers and the high-priority GPIO sender."""

import struct

from unicorn import UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from network_message import NetworkMessage
from peer_buffer import MASK
from retry_lookup import word
from single_page_service import backing


class SntpMessage(NetworkMessage):
    @classmethod
    def capture(cls, cpu, task, tasks, low, high, operation, clients):
        tx, rx, src, dst = (cpu.reg_read(reg) for reg in
                            (UC_ARM_REG_R7, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_R10))
        sender, receiver = ((word(cpu, rec + 32) << 9) & 0xFFFFFFFF for rec in (tx, rx))
        reply = operation == 66
        queued = operation == 59
        assert operation in (152, 59, 66)
        assert task == word(cpu, 0x203B5B4C) == (receiver if queued else sender)
        worker, client = (sender, receiver) if reply else (receiver, sender)
        service = {31: "SNTPService", 25: "LogService"}[tasks[worker]]
        assert client in {t for (t, _), (name, _) in clients.items() if name == service}
        label = bytes(cpu.mem_read(word(cpu, worker + 0xC4), word(cpu, worker + 0xC8)))
        assert label == (b"LogMsgSvcTask" if service == "LogService" else b"VascomSNTP")
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        assert src & MASK == word(cpu, tx + 36) and dst & MASK == word(cpu, rx + 36)
        assert src & ~MASK != dst & ~MASK
        mappings, expected = {}, {}

        def mapped(address, size):
            addr = backing(cpu, address, size, low, high)
            page, physical = address & ~4095, addr & ~4095
            if page not in mappings:
                assert physical not in expected
                mappings[page] = physical
                expected[physical] = bytearray(cpu.mem_read(physical, 4096))
            assert mappings[page] == physical
            return expected[physical], addr % 4096

        table, a = mapped(src, 16 if reply else 48)
        output, b = mapped(dst, 16 if reply else 48)
        kind, pointer, length, done = struct.unpack_from("<4I", table, a if reply else a + 16)
        mode, target, capacity, used = struct.unpack_from("<4I", output, b)
        assert (kind, mode, done, used) == (145 if reply else 65, 145 if reply else 4, 0, 0)
        if service == "LogService":
            assert length == capacity == 280
        elif reply:
            assert length == capacity and length in (148, 548)
        else:
            assert length in (8, 148) and capacity == 280
        assert 0 < pointer <= MASK + 1 - length and 0 < target <= MASK + 1 - capacity
        origin = (src & ~MASK) + pointer
        result = (dst & ~MASK) + target
        source, start = mapped(origin, length)
        destination, end = mapped(result, length)
        payload = bytes(source[start:start + length])
        assert source is table and destination is output
        assert origin >= src + (16 if reply else 48) and result >= dst + (16 if reply else 48)
        if reply:
            struct.pack_into("<I", output, b + 12, length)
        else:
            kind, address, reply_size, done = struct.unpack_from("<4I", table, a + 32)
            assert (kind, done) == (145, 0) and reply_size == {8: 548, 148: 148, 280: 280}[length]
            assert 0 < address <= MASK + 1 - reply_size
            assert struct.unpack_from("<4I", table, a) == (0, 256, 0, 0)
            assert struct.unpack_from("<8I", output, b + 16) == (20, 0, 0, 0, 148, 0, 0, 0)
            struct.pack_into("<12I", output, b, 0, 256, 0, 1, 17, target, length, length, 148, target + length, capacity - length, 0)
        destination[end:end + length] = payload
        faults = [(0x200A38A8, dst, UC_MEM_READ_UNMAPPED)]
        if queued:
            faults.insert(0, (0x200A38A0, src, UC_MEM_READ_UNMAPPED))
        witness = cls(tx, rx, sender, receiver, src & MASK, dst & MASK, expected, mappings, faults, payload, length, reply)

        witness.service = service
        return witness

    def complete(self, cpu):
        result = super().complete(cpu)
        result["event"] = self.service + (" reply delivered" if self.reply else " request delivered")
        return result


def pending(cpu, task, handle, request, tasks, clients):
    from provider_clients import queued
    from retry_lookup import local_slot

    name, endpoint = clients[task, handle]
    slot = local_slot(cpu, word(cpu, task + 0x78), handle)
    assert word(cpu, slot) == (handle << 6) | 1 and word(cpu, slot + 32) == endpoint
    server = word(cpu, endpoint + 16)
    assert word(cpu, endpoint) & 63 == word(cpu, server) & 63 == 2
    assert word(cpu, server + 16) == endpoint
    senders = queued(cpu, server, tasks)
    assert senders[request] == task
    assert set(senders.values()) <= {t for (t, _), binding in clients.items() if binding == (name, endpoint)}
    return dict(event=name + " request queued", task=task, handle=handle, request=request,
                endpoint=endpoint, server=server, senders=sorted(senders.values()))


def gpio_wait(cpu, task, handle, request, tasks):
    from provider_clients import queued
    from retry_lookup import local_slot

    slot = local_slot(cpu, word(cpu, task + 0x78), handle)
    assert word(cpu, slot) == (handle << 6) | 1 and word(cpu, task + 0x90) == 190
    endpoint = word(cpu, slot + 32)
    assert word(cpu, endpoint) & 63 == 2
    server = word(cpu, endpoint + 16)
    assert word(cpu, server) & 63 == 2 and word(cpu, server + 16) == endpoint
    assert word(cpu, task + 0x158) == 21 and word(cpu, task + 0x124) == request
    directory = bytes(cpu.mem_read(word(cpu, 0x20009c00), 1024 * 100))
    offset, = [i for i in range(0, len(directory), 100) if directory.startswith(b"GpioService\0", i)]
    record, = struct.unpack_from("<I", directory, offset + 88)
    assert word(cpu, record) & 63 == 3 and word(cpu, record + 4) == endpoint
    assert word(cpu, server + 12) & ~63 == request and word(cpu, request + 60) & ~3 == server + 12
    assert word(cpu, request + 40) == 190 and word(cpu, task + 0x118) == 0
    assert (word(cpu, request + 32) << 9) & 0xFFFFFFFF == task
    senders = queued(cpu, server, tasks, (1, 127, 190))
    assert senders[request] == task
    priorities = sorted(word(cpu, t + 0x90) for t in senders.values())
    return dict(event="brownout request queued", priorities=priorities, task=task, handle=handle, request=request,
                endpoint=endpoint, server=server, priority=190, senders=sorted(senders.values()), service="GpioService")
