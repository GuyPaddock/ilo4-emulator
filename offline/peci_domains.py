"""Watch the stock wake-on-PECI domain walk after its first timeout."""

import struct
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6,
                               UC_ARM_REG_R7, UC_ARM_REG_SP)

from initial_task_services import page_descriptor
from retry_lookup import word
from single_page_service import backing

TABLE = 0xD8EE0
ARGUMENTS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)


def observe(cpu, guest, prefix, task, events, low, high):
    """Read the selected record at the branch and the actual package call arguments."""
    def visit(machine, pc, width, data):
        assert width == 4 and word(cpu, 0x203B5B4C) == task
        index = machine.reg_read(UC_ARM_REG_R5)
        if pc == 0x406A4:
            assert index == 16
            events.append(dict(event="HEALTH domain scan finished", task=task, count=index))
            return
        assert 0 <= index < 16
        local = TABLE + 16 * index
        assert machine.reg_read(UC_ARM_REG_R6) == local
        physical = backing(cpu, prefix + local, 16, low, high)
        target, gate = struct.unpack("<HH", cpu.mem_read(physical + 2, 4))
        if pc == 0x4064C:
            events.append(dict(event="HEALTH domain examined", task=task, index=index,
                               address=local, target=target, gate=gate))
            return
        assert target and gate
        if pc == 0x40674:
            events.append(dict(event="HEALTH domain returned", task=task, index=index,
                               target=target, gate=gate, status=machine.reg_read(UC_ARM_REG_R0)))
            return
        assert pc == 0x40670
        args = [machine.reg_read(r) for r in ARGUMENTS]
        assert args == [target & 255, 5, 1, 4]
        sp = machine.reg_read(UC_ARM_REG_SP)
        assert word(cpu, task + 0x1EC) <= sp <= word(cpu, task + 0x1F0) - 12
        stack = backing(cpu, prefix + sp, 12, low, high)
        assert struct.unpack("<3I", cpu.mem_read(stack, 12)) == (sp + 8, 0x40770, 1)
        events.append(dict(event="HEALTH domain package call", task=task, index=index, args=args, value=1))

    for pc in (0x4064C, 0x40670, 0x40674, 0x406A4):
        guest.hook_add(UC_HOOK_CODE, visit, begin=pc, end=pc)


def bind(cpu, guest, page, task, previous, events):
    """Check the engine lengths and target against the bytes written by HEALTH."""
    assert page_descriptor(cpu, page) == 0x80000FF2 and previous == 0x80
    request, = [row for row in events if row["event"] == "HEALTH domain package call"]
    target = request["args"][0]
    packet = bytearray()
    stage = []

    def read(machine, offset, width, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert (pc, offset, width) == (0x5ABA4, 0x40C, 4) and stage == ["clear"]
        stage.append("read")
        events.append(dict(event="PECI retained register input", task=task, pc=pc,
                           physical=0x8000040C, value=previous))
        return previous

    def write(machine, offset, width, value, data):
        pc = machine.reg_read(UC_ARM_REG_PC)
        if pc == 0x5AB9C:
            assert not stage and (offset, width, value) == (0x404, 4, 0xFFFFFFFF)
            stage.append("clear")
        elif pc == 0x5ABBC:
            assert stage == ["clear", "read"] and (offset, width, value) == (0x580, 1, 0)
            stage.append("payload")
        elif pc == 0x5ABEC:
            assert stage[-1] == "payload" and width == 1 and offset == 0x500 + len(packet)
            assert len(packet) == machine.reg_read(UC_ARM_REG_R2) < machine.reg_read(UC_ARM_REG_R5) == 10
            source = machine.reg_read(UC_ARM_REG_R7)
            assert word(cpu, task + 0x1EC) <= source <= word(cpu, task + 0x1F0) - 10
            assert machine.mem_read((page & ~0x1FFFFFF) + source + len(packet), 1)[0] == value
            packet.append(value)
        else:
            assert stage[-1] == "payload" and (pc, offset, width) == (0x5AC64, 0x400, 4)
            assert len(packet) == 10 and packet[:9] == bytes.fromhex("a50005010001000000")
            assert value == (1 << 24 | len(packet) << 16 | target << 8 | 1)
            stage.append("submitted")
        events.append(dict(event="PECI request store", task=task, pc=pc, physical=0x80000000 + offset,
                           width=width, value=value))

    guest.mmio_map(page, 4096, read, None, write, None)


def advance(cpu, interface, active, turn, index):
    """Keep device callbacks distinct from later dispatches of the same parent."""
    import peci_timeout

    last = turn[-1]
    if last["event"] == "HEALTH IODPECI wait":
        assert not interface.in_device_wait and active == interface.parent
        first = interface.timeout
        assert first["deadline"] == last["now"] and last["alias"] == 193
        assert first["reference"] != last["reference"] and word(cpu, first["reference"]) == 191 << 6
        assert all(first[key] == last[key] for key in ("original", "target", "node", "timer", "pending"))
        peci_timeout.begin(cpu, interface, last, index)
        interface.in_device_wait = True
    elif interface.in_device_wait:
        if peci_timeout.check_turn(cpu, interface, active, turn):
            interface.in_device_wait = False
    elif last["event"] == "CPU ready":
        assert active == interface.parent and interface.timeout["alias"] == 193
        child = interface.children[last["child"]]
        assert child.name == "cpu" and child.activated and not child.entered
        return True
    return False
