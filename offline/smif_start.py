"""Observe the stock SMIF client, CHIF constructor and service entry on cold dispatches."""

import json
import os
import sys
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R11, UC_ARM_REG_SP,
)

from health_route import stack_words
from initial_task_services import page_descriptor


def compare_input():
    """Run the alternate bit first, from the same kernel and application state."""
    sys.stdout.flush()
    child = os.fork()
    if not child:
        return 1
    result = os.waitpid(child, 0)
    assert result == (child, 0)
    return 0


def finish(network, events, sntp_boundary, smif_boundary, sample):
    """Check earlier endpoints separately, even when the new service has yet to start."""
    from sntp_start import finish as finish_sntp

    assert network.start < sntp_boundary < smif_boundary < len(events)
    assert sample in (0, 1) and events[-1]["event"] == "CHIF device store pending"
    print("SMIF_START", json.dumps(dict(sample=sample, events=events[smif_boundary:])), flush=True)
    if sample:
        os._exit(0)
    finish_sntp(network, events[:smif_boundary], sntp_boundary)


def observe(kernel, guest, prefix, task, partition, events):
    """Read arguments from the current dispatch, without writing guest memory or registers."""
    assert partition in (8, 11)

    if partition == 11:
        from smif_memory import clear_observer
        clear_observer(kernel, guest, task, prefix, events)

    def report(machine, pc, size, user):
        assert machine is guest and size == 4
        reg = machine.reg_read
        context = dict(task=task, partition=partition, prefix=prefix, pc=pc)
        if partition == 8:
            name = reg(UC_ARM_REG_R7)
            address = prefix + name
            pte = page_descriptor(kernel, address & ~4095)
            assert pte & 4095 == 0xAAE and name == 0x83CCC
            label = bytes(kernel.mem_read((pte & ~4095) + address % 4096, 13))
            assert label == b"smif_service\0"
            frames = stack_words(kernel, task, prefix, reg(UC_ARM_REG_R11))
            events.append(dict(event="HEALTH SMIF retry instruction", name=name,
                               returns=[lr for _, _, lr, _ in frames],
                               result=reg(UC_ARM_REG_R0), count=reg(UC_ARM_REG_R6), **context))
        elif pc in (0x177BC, 0x177C4, 0x18454, 0x185FC):
            sp = reg(UC_ARM_REG_SP)
            name, output = struct.unpack("<II", guest.mem_read(prefix + sp, 8))
            daemon = pc in (0x177BC, 0x177C4)
            label = b"smif_daemon" if daemon else b"smif_service_TASK"
            assert guest.mem_read(prefix + name, len(label) + 1) == label + b"\0"
            assert output == (0x9B6E8 if daemon else sp + 32) and reg(UC_ARM_REG_R2) == 0
            events.append(dict(event="SMIF worker constructor", priority=reg(UC_ARM_REG_R0),
                               entry=reg(UC_ARM_REG_R1), stack_bytes=reg(UC_ARM_REG_R3),
                               output=output, name=label.decode("ascii"), **context))
        elif pc == 0x1881164:
            assert guest.mem_read(prefix + reg(UC_ARM_REG_R0), 13) == b"smif_service\0"
            assert reg(UC_ARM_REG_LR) == 0x2A5E8
            events.append(dict(event="SMIF service entry", handler=reg(UC_ARM_REG_R1),
                               request=reg(UC_ARM_REG_R2), reply=reg(UC_ARM_REG_R3), **context))
        else:
            events.append(dict(event="CHIF startup instruction", r0=reg(UC_ARM_REG_R0),
                               lr=reg(UC_ARM_REG_LR), **context))

    sites = (0x18818BC, 0x1881864) if partition == 8 else (
        0x10134, 0x2D0A4, 0x101EC, 0x10224, 0x1027C, 0x17464, 0x17658, 0x177BC, 0x177C4, 0x177C8,
        0x183C8, 0x1841C, 0x18454, 0x185FC, 0x18600, 0x18610, 0x17DB8, 0x1881164,
    )
    for site in sites:
        guest.hook_add(UC_HOOK_CODE, report, begin=site, end=site)
