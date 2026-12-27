"""Observe the scheduled svcsILO children and the board word before their wait."""

from unicorn import Uc, UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R7

from initial_task_services import page_descriptor
from retry_lookup import word
from smif_transfer import Events

PARENT = 0x240BC000
REQUEST = 0x24076000
CHILDREN = {
    343: (0x2407A000, "Reset-VFS sync", 0x12124),
    348: (0x24078000, "RESET ILO", 0x12160),
    353: (REQUEST, "rstreq", 0x12514),
}
LOCAL = 0x1F100B4
PHYSICAL = 0xC00000B4
MASK = 1 << 15


def activated(cpu: Uc, handle: int, slot: int, selected: int, entry: int, events: Events) -> int:
    """Join creation and activation to the live task slot and selected entry."""
    child, name, start = CHILDREN[handle]
    assert (selected, entry) == (child, start)
    assert word(cpu, slot) == handle << 6 | 6 and word(cpu, slot + 16) == child
    assert word(cpu, PARENT + 0x78) == word(cpu, child + 0x78)
    assert word(cpu, PARENT + 0x158) == word(cpu, child + 0x158) == 0
    assert bytes(cpu.mem_read(word(cpu, child + 0xC4), word(cpu, child + 0xC8))) == name.encode()
    call, = [r for r in events if r["event"] == "provider activation request" and r["handle"] == handle]
    assert (call["task"], call["child"], call["name"], call["entry"]) == (PARENT, child, name, start)
    assert call["state"] == 4 and call["priority"] == 190
    events.append(dict(event="svcsILO child slot selected", parent=PARENT, child=child,
                       slot=slot, handle=handle, entry=start, priority=call["priority"]))
    return call["priority"]


def map_request(cpu: Uc, guest: Uc, prefix: int, page: int, address: int, access: int,
                width: int, events: Events) -> None:
    """Read the existing synthetic board word once. Record the store without signaling a device."""
    assert word(cpu, 0x203B5B4C) == REQUEST
    assert (access, address - prefix, width) == (UC_MEM_READ_UNMAPPED, LOCAL, 4)
    assert page_descriptor(cpu, page) == 0xC0000FF2
    assert guest.reg_read(UC_ARM_REG_R7) == LOCAL
    sample = word(cpu, PHYSICAL)
    seen = []

    def read(machine, offset, size, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert not seen and (pc, offset, size) == (0x125F4, 0xB4, 4)
        seen.append(pc)
        events.append(dict(event="modeled request word", pc=pc, task=REQUEST, local=LOCAL,
                           physical=PHYSICAL, size=size, value=sample))
        return sample

    def store(machine, offset, size, value, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert seen == [0x125F4] and (pc, offset, size) == (0x125FC, 0xB4, 4)
        assert value == sample | MASK and word(cpu, PHYSICAL) == sample
        seen.append(pc)
        events.append(dict(event="discarded request word store", pc=pc, task=REQUEST,
                           physical=PHYSICAL, size=size, value=value))

    guest.mmio_map(page, 4096, read, None, store, None)
