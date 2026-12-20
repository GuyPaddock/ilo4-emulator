"""Optional CHIF continuation. The single simulated output has no modeled side effects."""

import json

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from retry_lookup import word


def bind(kernel, guest, prefix, task, events):
    """Record one write. Reject any read or other store on this simulated device page."""
    local = 0x1F02000
    assert page_descriptor(kernel, prefix + local) == 0x80200FF2

    def read(machine, offset, size, data):
        raise AssertionError((machine.reg_read(UC_ARM_REG_PC), offset, size))

    def write(machine, offset, size, value, data):
        assert machine is guest and machine.reg_read(UC_ARM_REG_PC) == 0x1018C
        assert word(kernel, 0x203B5B4C) == task
        assert (offset, size, value) == (80, 4, 0x27FE0004)
        assert events[-1]["event"] == "CHIF device store pending"
        events.append(dict(event="simulated CHIF register write", task=task,
                           physical=0x80200000 + offset, size=size, value=value))

    guest.mmio_map(prefix + local, 4096, read, None, write, None)


def stop_before_handler(guest, events):
    def stop(machine, pc, size, data):
        assert machine is guest and size == 4
        assert events[-1]["event"] == "CHIF startup instruction" and events[-1]["pc"] == pc
        machine.emu_stop()

    guest.hook_add(UC_HOOK_CODE, stop, begin=0x101EC, end=0x101EC)


def handoff(kernel, task, selected, semaphore, node):
    """The native scheduler has selected the current owner while the other task waits."""
    assert word(kernel, semaphore) == (109 << 6) | 9
    assert word(kernel, semaphore + 28) == 1 and word(kernel, semaphore + 32) == selected
    assert task != selected and word(kernel, selected + 0x158) == 0
    assert word(kernel, task + 0x78) == word(kernel, selected + 0x78)
    assert word(kernel, selected + 0x90) == word(kernel, task + 0x90) == 127
    assert (word(kernel, node + 32) << 9) & 0xFFFFFFFF == task
    return dict(event="CHIF semaphore wait", task=task, owner=selected, semaphore=semaphore,
                request=node, handle=109)


def finish(network, events, sntp_boundary, smif_boundary):
    from smif_start import finish as finish_smif
    boundary, = [i for i, row in enumerate(events) if row["event"] == "simulated CHIF register write"]
    print("CHIF_LOG", json.dumps(events[boundary:]), flush=True)
    finish_smif(network, events[:boundary], sntp_boundary, smif_boundary, 0)
