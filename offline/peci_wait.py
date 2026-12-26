"""Observe the platform-name copy and the first HEALTH IODPECI wait."""

from unicorn import Uc, UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R7, UC_ARM_REG_SP

from initial_task_services import page_descriptor
from retry_lookup import local_slot, word
from root_timer import q32
from smif_transfer import Events


def observe_name(cpu: Uc, guest: Uc, prefix: int, task: int, receipt, events: Events) -> None:
    """End the reply observer when the caller has copied the model out of its stack frame."""
    assert receipt.client == task and receipt.resume == guest.reg_read(UC_ARM_REG_PC)
    start = prefix + receipt.local
    assert page_descriptor(cpu, start & ~4095) == receipt.physical | 0xFFE
    assert len(receipt.payload) == 40 and start % 4096 <= 4056
    assert cpu.mem_read(receipt.physical + start % 4096, 40) == receipt.payload
    offsets = []

    def read(machine: Uc, access: int, address: int, width: int, value: int, data: object) -> None:
        offset = address - start
        assert word(cpu, 0x203B5B4C) == task and width == 4 and 0 <= offset <= 36
        assert machine.mem_read(address, width) == receipt.payload[offset:offset + width]
        offsets.append(offset)

    def copied(machine: Uc, pc: int, width: int, data: object) -> None:
        assert offsets == [0, *range(8, 40, 4)] and width == 4
        assert receipt.local == machine.reg_read(UC_ARM_REG_SP) + 4
        dest = machine.reg_read(UC_ARM_REG_R7)
        assert receipt.local + 40 <= dest <= word(cpu, task + 0x1F0) - 32
        assert machine.mem_read(prefix + dest, 32) == receipt.payload[8:]
        machine.hook_del(reader)
        events.append(dict(event="HEALTH platform name copied", task=task, pc=pc, offsets=offsets,
                           source=receipt.local, destination=dest, payload=receipt.payload[8:].hex()))

    reader = guest.hook_add(UC_HOOK_MEM_READ, read, begin=start, end=start + 39)
    guest.hook_add(UC_HOOK_CODE, copied, begin=0x7DCB8, end=0x7DCB8)


def bind(cpu: Uc, guest: Uc, page: int, task: int, previous: int, events: Events) -> None:
    """Reuse the earlier modeled register value and record stores without simulating completion."""
    assert page_descriptor(cpu, page) == 0x80000FF2 and previous == 0x80
    packet = bytearray()

    def read(machine: Uc, offset: int, width: int, data: object) -> int:
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert (pc, offset, width) == (0x5ABA4, 0x40C, 4)
        events.append(dict(event="PECI retained register input", task=task, pc=pc,
                           physical=0x8000040C, value=previous))
        return previous

    def write(machine: Uc, offset: int, width: int, value: int, data: object) -> None:
        pc = machine.reg_read(UC_ARM_REG_PC)
        if pc == 0x5ABEC:
            assert width == 1 and offset == 0x500 + len(packet) and len(packet) < 10
            packet.append(value)
        else:
            assert (pc, offset, width, value) in (
                (0x5AB9C, 0x404, 4, 0xFFFFFFFF), (0x5ABBC, 0x580, 1, 0), (0x5AC64, 0x400, 4, 0x10A3001))
            if pc == 0x5AC64:
                assert packet == bytes.fromhex("a5000501000100000042")
        events.append(dict(event="PECI request store", task=task, pc=pc, physical=0x80000000 + offset,
                           width=width, value=value))

    guest.mmio_map(page, 4096, read, None, write, None)


def wait(cpu: Uc, task: int, selected: int, alias: int = 191) -> dict:
    """Check the paired device and timer requests without choosing which wakes the task."""
    namespace = word(cpu, task + 0x78)
    original, ref, timer, pending = (local_slot(cpu, namespace, h) for h in (165, alias, 66, 190))
    target = word(cpu, original + 32)
    for handle, slot in ((165, original), (alias, ref)):
        assert word(cpu, slot) == handle << 6 | 1
        assert word(cpu, slot + 16) == namespace and word(cpu, slot + 32) == target
    assert word(cpu, target) & 63 == 8 and word(cpu, target + 28) == 0x200F3728
    node = word(cpu, task + 0x124)
    assert not word(cpu, task + 0x118) and word(cpu, task + 0x158) == 21
    assert word(cpu, timer) == 66 << 6 | 7 and word(cpu, pending) == 190 << 6 | 5
    for obj, request in ((target, node), (timer, pending)):
        assert word(cpu, obj + 12) == request and word(cpu, request + 60) == (obj + 12) | 1
        assert (word(cpu, request + 32) << 9) & 0xFFFFFFFF == task
        assert word(cpu, request + 40) == word(cpu, task + 0x90) == 190
    now, deadline = q32(cpu, 0x200EF3DC), q32(cpu, timer + 32)
    assert deadline - now == 1 << 31
    return dict(event="HEALTH IODPECI wait", task=task, selected=selected, original=original,
                reference=ref, target=target, node=node, timer=timer, pending=pending, now=now, deadline=deadline)
