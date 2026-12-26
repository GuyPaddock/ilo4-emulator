"""Follow the shared I2C receive record through the next svcsILO poll."""

import ctypes
import struct

from unicorn import UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R9

from initial_task_services import page_descriptor
from retry_lookup import local_slot, word
from root_timer import q32


def begin(cpu, interface, events):
    """Anchor both pending clients to the same worker and its armed timer."""
    interface.eeprom_start = len(events)
    worker, client, rtc = 0x22AE3000, 0x240A6000, 0x225A2000
    interface.poll_client = client
    namespace = word(cpu, worker + 0x78)
    timer = local_slot(cpu, namespace, 47)
    assert word(cpu, timer) == 47 << 6 | 7
    assert word(cpu, timer + 12) == word(cpu, worker + 0x124) != 0
    rx = local_slot(cpu, namespace, 191)
    tx = word(cpu, rx + 40)
    assert word(cpu, tx + 40) == rx and word(cpu, rtc + 0x124) == tx
    request = word(cpu, client + 0x124)
    server = local_slot(cpu, namespace, 197)
    assert word(cpu, request + 40) == word(cpu, client + 0x90) == 127
    assert word(cpu, request + 60) & ~3 == server + 12
    assert word(cpu, server + 12) == request
    assert word(cpu, client + 0x158) == word(cpu, rtc + 0x158) == 21
    now = q32(cpu, 0x200EF3DC)
    interface.poll_deadline = q32(cpu, timer + 32)
    assert now == interface.retry_deadline < interface.poll_deadline
    interface.device_limit = interface.poll_deadline
    events.append(dict(event="I2C queue at fan retry", worker=worker, client=client, rtc=rtc, tx=tx,
                       rx=rx, request=request, server=server, timer=timer, now=now, deadline=interface.poll_deadline))


def advance(cpu, interface, active, turn, events):
    """Cap busy samples at the first two deadlines, then keep the existing 1 ms grid."""
    now = q32(cpu, 0x200EF3DC)
    if now >= interface.poll_deadline:
        interface.device_limit = interface.retry_deadline + (1 << 29)
        if now >= interface.device_limit:
            # A rolling horizon longer than the sampler grid imposes no further alignment.
            interface.device_limit = now + (1 << 29)
    fan = interface.retry_fan
    semaphore = local_slot(cpu, word(cpu, fan + 0x78), 87)
    assert (word(cpu, semaphore + 28), word(cpu, semaphore + 32)) == (1, fan)
    if active != interface.poll_client:
        return False
    events.append(dict(event="svcsILO poll boundary", task=active, now=now, fan=fan, semaphore=semaphore,
                       owner=word(cpu, semaphore + 32), state=word(cpu, active + 0x158)))
    return any(row["event"] == "EEPROM poll requeued" for row in turn)


def check_rtc(payload):
    """Validate the RTC request sharing the EEPROM server's packet format."""
    assert len(payload) == 1116 and payload[:2] == bytes((0xE2, 4))
    assert struct.unpack_from("<4I", payload, 4) == (0, 136, 1, 1)
    assert payload[20] == 9 and payload[1044:1056] == b"rtc/rtc_i2c\0"
    assert struct.unpack_from("<I", payload, 1108) == (478,)


def map_rom_view(cpu, guest, task, view, page, address, access, size, dram, base, events):
    """Resolve the original partition-22 view and its linked physical region."""
    assert word(cpu, 0x203B5B4C) == task == 0x23BCD000
    assert (guest.reg_read(UC_ARM_REG_PC), address, access, size) == (0x31FC8, page, UC_MEM_READ_UNMAPPED, 4)
    assert word(cpu, view) == 97 << 6 | 4
    assert (word(cpu, view + 24), word(cpu, view + 28)) == (0x9000, 0x9FFF)
    source = word(cpu, view + 48)
    physical = word(cpu, source + 24)
    assert word(cpu, source) & 63 == 4 and word(cpu, source + 28) == physical + 4095
    assert page_descriptor(cpu, page) == physical | 0xFF2
    assert base <= physical <= base + ctypes.sizeof(dram) - 4096
    guest.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + physical - base)
    events.append(dict(event="ROM worker view mapped", task=task, view=view, source=source,
                       physical=physical, first=word(cpu, physical)))


def network_source(cpu, task, handle, slot, refs, address, access, size, dram, base, pages, events):
    """Confirm a late reference shares the endpoint already used by other clients."""
    assert (task, handle) in ((0x2411B000, 137), (0x2477F000, 109), (0x2256E000, 79))
    assert address == cpu.reg_read(UC_ARM_REG_R9) and access == UC_MEM_READ_UNMAPPED and size == 4
    assert word(cpu, slot) == handle << 6 | 1
    endpoint = word(cpu, slot + 32)
    assert endpoint in refs.values() and word(cpu, endpoint) & 63 == 2
    assert refs.get((task, handle), endpoint) == endpoint
    refs[task, handle] = endpoint
    page = address & ~4095
    descriptor = page_descriptor(cpu, page)
    physical = descriptor & ~4095
    assert descriptor & 4095 == 0xFFE and base <= physical <= base + ctypes.sizeof(dram) - 4096
    cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + physical - base)
    pages.append(page)
    events.append(dict(event="network client source mapped", task=task, handle=handle, physical=physical,
                       endpoint=endpoint, address=address))
