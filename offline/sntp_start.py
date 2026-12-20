"""Observe SNTP startup and the native HEALTH lookup without supplying results."""

import json
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_SP,
)

from initial_task_services import page_descriptor


def finish(network, events, boundary):
    """Retain the previous endpoint as an exact prefix for the existing verifier."""
    assert network.server is not None and boundary > network.start
    print("SNTP_START", json.dumps(events[boundary:]), flush=True)
    network.finish(events[:boundary])


def observe(kernel, guest, prefix, task, partition, events):
    def report(machine, pc, size, user):
        assert machine is guest and size == 4
        reg = machine.reg_read
        args = [reg(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
        sample = dict(task=task, pc=pc, partition=partition, prefix=prefix)
        if partition == 8:
            name = reg(UC_ARM_REG_R7)
            address = prefix + name
            pte = page_descriptor(kernel, address & ~4095)
            assert pte & 4095 == 0xAAE and address % 4096 <= 4096 - 12
            label = bytes(kernel.mem_read((pte & ~4095) + address % 4096, 12))
            assert label == b"SNTPService\0"
            events.append(dict(event="HEALTH SNTP retry instruction", name=name,
                               result=args[0], count=reg(UC_ARM_REG_R6), **sample))
        elif pc == 0x20C3C:
            sp = reg(UC_ARM_REG_SP)
            assert args[1:] == [sp + 24, sp + 104, 40]
            words = struct.unpack("<10I", guest.mem_read(prefix + args[2], 40))
            events.append(dict(event="SNTP event message", words=words, **sample))
        elif pc in (0x1171C, 0x11724):
            name, output = struct.unpack("<II", guest.mem_read(prefix + reg(UC_ARM_REG_SP), 8))
            assert guest.mem_read(prefix + name, 11) == b"VascomSNTP\0"
            assert output == 0x42BD8 and args == [127, 0x115C0, 0, 8192]
            events.append(dict(event="SNTP worker constructor", priority=args[0], entry=args[1],
                               stack_bytes=args[3], output=output, **sample))
        elif pc == 0x1881164:
            assert guest.mem_read(prefix + args[0], 12) == b"SNTPService\0"
            assert reg(UC_ARM_REG_LR) == 0x115E8
            events.append(dict(event="SNTP service entry", handler=args[1], request=args[2], reply=args[3], **sample))
        else:
            events.append(dict(event="SNTP startup instruction", r0=args[0], **sample))

    sites = (0x1881864, 0x18818BC) if partition == 8 else (
        0x11624, 0x1165C, 0x20C3C, 0x20C5C, 0x20C7C, 0x11660, 0x116A4, 0x116F0,
        0x1171C, 0x11724, 0x11728, 0x11740, 0x115C0, 0x1881164,
    )
    for site in sites:
        guest.hook_add(UC_HOOK_CODE, report, begin=site, end=site)


def bind_board(kernel, guest, task, partition, page, events, reject_write):
    """Use the existing simulated board values only at the observed load sites."""
    physical, sites = {
        19: (0xD1000000, {0x15E68: (0, 1)}),
        20: (0xC0000000, {0x226F0: (0xA0, 4)}),
        29: (0xC0000000, {0x1FCC8: (0xA0, 4)}),
    }[partition]
    assert page_descriptor(kernel, page) == physical | 0xFF2

    def read(machine, offset, size, data):
        from unicorn.arm_const import UC_ARM_REG_PC
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert (offset, size) == sites[pc]
        value = int.from_bytes(kernel.mem_read(physical + offset, size), "little")
        events.append(dict(event="modeled peer board read", task=task, partition=partition,
                           pc=pc, physical=physical + offset, size=size, value=value))
        return value

    guest.mmio_map(page, 4096, read, None, reject_write, None)
