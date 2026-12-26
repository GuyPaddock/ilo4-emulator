"""Watch HEALTH worker sleep requests before the native timer operation."""

import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP

from retry_lookup import local_slot, word
from single_page_service import ServiceCopy
from smif_transfer import Events

# Worker name, return address in the worker, first delay in microseconds.
FIRST_SLEEP = {"cpu": (0x4056C, 1_000_000), "DIMM temperature mon": (0x44AEC, 10_000_000)}
# Subsequent call sites use immediate microsecond delays.
LATER_SLEEP = {"cpu": (0x4060C, 50), "DIMM temperature mon": (0x44AF4, 1000)}
SLEEP_ENTRY = 0x17A532C
TIMER_CALL = 0x17A5380


def observe_sleep(cpu: Uc, guest: Uc, prefix: int, task: int, name: str, events: Events,
                  followup: bool = False) -> None:
    """Pair the worker's delay with the converted stack argument.

    Args:
        cpu: Kernel context with the current task and stack bounds.
        guest: HEALTH context for this dispatch.
        prefix: Current virtual base for this task.
        task: Native task owning this stack.
        name: Registered child name.
        events: Dispatch trace to receive observations.
        followup: Also accept the worker’s short delay during continued execution.
    """
    allowed = (FIRST_SLEEP[name], LATER_SLEEP[name]) if followup else (FIRST_SLEEP[name],)
    pending: list[tuple[int, int, int]] = []

    def observe(machine: Uc, pc: int, width: int, data: object) -> None:
        """Check the caller at entry and read the seconds and fraction before the call."""
        assert width == 4 and word(cpu, 0x203B5B4C) == task
        sp = machine.reg_read(UC_ARM_REG_SP)
        assert word(cpu, task + 0x1EC) <= sp <= word(cpu, task + 0x1F0)
        if pc == SLEEP_ENTRY:
            link = machine.reg_read(UC_ARM_REG_LR)
            delay = machine.reg_read(UC_ARM_REG_R0)
            assert not pending and (link, delay) in allowed, (name, hex(link), delay)
            pending.append((sp, link, delay))
            return
        saved, link, delay = pending.pop()
        assert pc == TIMER_CALL and saved == sp + 36
        pointer = machine.reg_read(UC_ARM_REG_R0)
        assert pointer == sp + 8 and machine.reg_read(UC_ARM_REG_R1) == 0
        seconds, fraction = struct.unpack("<II", machine.mem_read(prefix + pointer, 8))
        assert (seconds << 32) + fraction == (delay << 32) // 1_000_000
        label = "HEALTH worker sleep" if followup else "HEALTH initial sleep"
        events.append(dict(event=label, task=task, name=name, link=link, pc=pc,
                           delay_us=delay, seconds=seconds, fraction=fraction, argument=pointer))

    for pc in (SLEEP_ENTRY, TIMER_CALL):
        guest.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)


def unused_tail(cpu: Uc, namespace: int, slots: int) -> tuple[int, ...]:
    """Locate unopened records within the last populated object-table leaf.

    Args:
        cpu: Kernel memory before the creation exchange.
        namespace: HEALTH address-space object.
        slots: Number of additional records needed.

    Returns:
        Original namespace layout and first blank record address.
    """
    total, inline, count, directory = struct.unpack("<4I", cpu.mem_read(namespace + 0x38, 16))
    assert 0 < count < total and word(cpu, namespace + 0x4C) == total - count
    index, offset = divmod(total - count, 64)
    assert offset and 0 < slots <= 64 - offset
    leaf = word(cpu, directory + 4 * index)
    assert leaf and leaf % 4096 == 0
    first = leaf + 64 * offset
    assert cpu.mem_read(first, 64 * slots) == bytes(64 * slots)
    return total, inline, count, directory, first


def check_tail(cpu: Uc, namespace: int, before: tuple[int, ...], handles: list[int]) -> dict:
    """Verify native extension without admitting arbitrary new handles.

    Args:
        cpu: Kernel memory after the handler received the four offers.
        namespace: Original HEALTH address space.
        before: Layout and blank records observed before the transfer.
        handles: Newly issued references in descriptor order.

    Returns:
        Growth observation for the task lifecycle trace.
    """
    total, inline, count, directory, first = before
    last = total + len(handles)
    assert handles == list(range(total + 1, last + 1))
    assert struct.unpack("<4I", cpu.mem_read(namespace + 0x38, 16)) == (last, inline, count, directory)
    assert word(cpu, namespace + 0x4C) == last - count
    for i, handle in enumerate(handles):
        slot = local_slot(cpu, namespace, handle)
        assert slot == first + 64 * i and word(cpu, slot) == handle << 6 | 1
        assert word(cpu, slot + 16) == namespace
    return dict(event="HEALTH handler references appended", namespace=namespace, before=total,
                after=last, first=first, handles=handles)


class ReplyStores:
    """Observe actual stores to a HEALTH ROM destination, including unchanged bytes."""

    def __init__(self, cpu: Uc, transfer: ServiceCopy):
        """Snapshot the receiving page before the native copy.

        Args:
            cpu: Kernel context executing the paired transfer.
            transfer: Matched ROM service and HEALTH descriptors.
        """
        self.copy = transfer
        assert transfer.reply and len(transfer.payload) == 280
        assert transfer.output // 4096 == transfer.table // 4096
        self.page = transfer.output & ~4095
        self.before = bytes(cpu.mem_read(self.page, 4096))
        self.stores: list[tuple[int, int, int, int]] = []
        start = transfer.output_address & ~4095
        self.hook = cpu.hook_add(UC_HOOK_MEM_WRITE, self.record, begin=start, end=start + 4095)

    def record(self, cpu: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Retain kernel PC, page offset, width and value in instruction order."""
        self.stores.append((cpu.reg_read(UC_ARM_REG_PC), address % 4096, size, value))

    def finish(self, cpu: Uc) -> dict:
        """Verify each store against the source and compare the entire receiving page.

        Args:
            cpu: Kernel context after the native reply.

        Returns:
            Observed writes in order, with offsets relative to the payload start.
        """
        cpu.hook_del(self.hook)
        transfer = self.copy
        start = transfer.output % 4096
        count = transfer.table % 4096 + 12
        length = transfer.declared
        assert count + 4 <= start or start + length <= count
        expected = bytearray(self.before)
        expected[start:start + length] = transfer.payload[:length]
        struct.pack_into("<I", expected, count, 280)
        assert cpu.mem_read(self.page, 4096) == expected
        counts = []
        covered = set()
        trace = []
        for pc, offset, width, value in self.stores:
            if offset == count:
                assert width == 4
                counts.append(value)
            else:
                assert value == int.from_bytes(expected[offset:offset + width], "little")
                assert start <= offset <= start + length - width
                covered.update(range(offset - start, offset - start + width))
            trace.append([pc, offset - start, width])
        assert covered == set(range(length)) and counts == [length, 280]
        return dict(event="HEALTH ROM destination stores", task=transfer.receiver, tx=transfer.tx,
                    rx=transfer.rx, declared=transfer.declared, written=len(covered), stores=trace, counts=counts)


# Direct calls in the parent's startup sequence, ending with the fan constructor.
STARTUP_CALLS = {0x15798: 0x4AEC8, 0x1579C: 0x70434, 0x157A0: 0x56954,
                 0x157A4: 0x438E4, 0x157A8: 0x3EFAC}


def observe_parent(cpu: Uc, guest: Uc, parent: int, events: Events) -> None:
    """Record only initializer entries actually reached by the running parent.

    Args:
        cpu: Kernel memory holding the current task.
        guest: HEALTH context on this turn.
        parent: Original HEALTH task address.
        events: Ordered trace for the turn.
    """
    def visit(machine: Uc, pc: int, width: int, data: object) -> None:
        """Require a matching native caller and stack in the parent task."""
        caller = machine.reg_read(UC_ARM_REG_LR) - 4
        assert word(cpu, 0x203B5B4C) == parent and width == 4
        assert STARTUP_CALLS[caller] == pc
        sp = machine.reg_read(UC_ARM_REG_SP)
        assert word(cpu, parent + 0x1EC) <= sp <= word(cpu, parent + 0x1F0)
        events.append(dict(event="HEALTH parent initializer", task=parent, caller=caller, pc=pc, sp=sp))

    for target in STARTUP_CALLS.values():
        guest.hook_add(UC_HOOK_CODE, visit, begin=target, end=target)
