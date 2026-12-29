"""Observe the delayed power startup and supply three synthetic board bytes."""

import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3

import busy_worker
from retry_lookup import word
from single_page_service import backing

POWER = 0x23990000
GPIO = 0x23240000
CHILDREN = {
    138: (0x2397E000, 0x20E50, b"pwrmgr_host_transition_task"),
    154: (0x23978000, 0x22BC4, b"pwrmgr_host_power_shutdown_task"),
}
REQUESTS = {6: (0xDE1, 0x2000), 16: (0xDE1, 0x100), 25: (0xCE1, 0)}


def observe(guest, task, events):
    """Observe partition-local instruction boundaries without supplying returns."""
    def visit(machine, address, size, data):
        assert size == 4
        row = dict(event="power startup site", task=task, pc=address)
        if address in (0x3EB08, 0x5C14C, 0x3EB48, 0x3EB58, 0x5F9B8, 0x3EB8C):
            row["result"] = machine.reg_read(UC_ARM_REG_R0)
        if address == 0x5F9B4:
            prefix = machine.cpr_read(15, 0, 13, 0, 0, 0, False)
            assert machine.mem_read(prefix + machine.reg_read(UC_ARM_REG_R0), 11) == b"iLOService\0"
            row["command"] = int.from_bytes(machine.mem_read(prefix + machine.reg_read(UC_ARM_REG_R1), 4), "little")
            row["length"] = machine.reg_read(UC_ARM_REG_R2)
        events.append(row)

    for pc in (0x1D590, 0x3EB04, 0x3EB08, 0x3EB40, 0x5C14C, 0x3EB48, 0x3EB58,
               0x5F9B4, 0x5F9B8, 0x3EB8C, 0x3EBC0, 0x22704, 0x10630, 0x10660):
        guest.hook_add(UC_HOOK_CODE, visit, begin=pc, end=pc)


def short_arm(cpu, guest, prefix, low, high, record, now):
    assert word(cpu, 0x203B5B4C) == POWER and word(cpu, record) == 47 << 6 | 7
    packet = guest.reg_read(UC_ARM_REG_R3)
    assert packet == 0xBEE80
    source = backing(cpu, prefix + packet, 8, low, high)
    assert cpu.mem_read(source, 8) == guest.mem_read(prefix + packet, 8)
    seconds, fraction = struct.unpack("<2I", cpu.mem_read(source, 8))
    assert (seconds, fraction) == (0, 4294967)
    return dict(event="power delay argument", task=POWER, handle=47, record=record,
                packet=packet, now=now, duration=fraction)


def gpio_request(interface, payload, events):
    command, mask, offset = struct.unpack("<3I", payload)
    assert interface.power_gpio_pending is None and REQUESTS[offset] == (command, mask)
    interface.power_gpio_pending = (offset, "read")
    events.append(dict(event="power board request", task=POWER, offset=offset, mask=mask, command=command))


def gpio_read(interface, guest, task, offset, size, events):
    pc = guest.reg_read(UC_ARM_REG_PC)
    assert (task, size, pc) == (GPIO, 1, 0x10AFC if offset == 25 else 0x10B30)
    assert interface.power_gpio_pending == (offset, "read")
    value = interface.power_gpio_bytes[offset]
    assert 0 <= value <= 255
    interface.power_gpio_pending = None if offset == 25 else (offset, "write")
    events.append(dict(event="synthetic power board read", task=task, pc=pc, offset=offset, sample=value))
    return value


def gpio_write(interface, guest, task, offset, size, value, events):
    pc = guest.reg_read(UC_ARM_REG_PC)
    assert (task, size, pc) == (GPIO, 1, 0x10B44)
    assert interface.power_gpio_pending == (offset, "write")
    assert value == interface.power_gpio_bytes[offset] | (REQUESTS[offset][1] >> 8)
    interface.power_gpio_bytes[offset] = value
    interface.power_gpio_pending = None
    events.append(dict(event="simulated power board store", task=task, pc=pc, offset=offset, sample=value))


def activated(cpu, task, record, handle, selected, entry):
    expected, start, name = CHILDREN[handle]
    assert selected == expected and entry == start
    assert word(cpu, record) == handle << 6 | 6 and word(cpu, record + 16) == selected
    assert word(cpu, selected + 0x78) == word(cpu, task + 0x78)
    assert word(cpu, selected + 0x90) == 190
    assert cpu.mem_read(word(cpu, selected + 0xC4), word(cpu, selected + 0xC8)) == name
    return 190


def metadata(turn):
    omit = {"first", "second", "third", "fourth", "payload", "message", "data", "status_words"}
    for row in busy_worker.metadata(turn):
        yield {k: v for k, v in row.items() if k not in omit
               and (not isinstance(v, str) or k in ("event", "name", "mode"))}
