"""Witness the two PECI clients without supplying service results."""

from unicorn import Uc, UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R7, UC_ARM_REG_SP

from initial_task_services import page_descriptor
from retry_lookup import word
from smif_transfer import Events


def observe_monitor(guest: Uc, prefix: int, task: int, events: Events) -> None:
    """Follow the transport status, response word and conditional retry."""
    def inspect(machine: Uc, pc: int, size: int, data: object) -> None:
        assert size == 4
        result = machine.reg_read(UC_ARM_REG_R0)
        if pc == 0x866F4:
            output = machine.reg_read(UC_ARM_REG_SP) + 4
            status = word(guest, prefix + output + 8)
            events.append(dict(event="PECI ROM call returned", task=task, pc=pc,
                               output=output, transport=result, status=status))
        else:
            events.append(dict(event="PECI monitor retry call", task=task, pc=pc, seconds=result))

    for site in (0x866F4, 0x2E4F0):
        guest.hook_add(UC_HOOK_CODE, inspect, begin=site, end=site)


def observe_feeder(cpu: Uc, guest: Uc, prefix: int, task: int, events: Events) -> None:
    def returned(machine: Uc, pc: int, size: int, data: object) -> None:
        local = machine.reg_read(UC_ARM_REG_R7)
        assert local == 0x8A944 and size == 4
        pte = page_descriptor(cpu, prefix + (local & ~4095))
        assert pte & 4095 == 0xAAE
        assert cpu.mem_read((pte & ~4095) + local % 4096, 9) == b"BLACKBOX\0"
        events.append(dict(event="PECI BLACKBOX lookup returned", task=task, pc=pc, name=local,
                           result=machine.reg_read(UC_ARM_REG_R0)))

    guest.hook_add(UC_HOOK_CODE, returned, begin=0x18818BC, end=0x18818BC)


def queued(cpu: Uc, task: int, slot: int, request: int) -> dict:
    """Verify the new node and its immediate parent in the pending tree."""
    endpoint = word(cpu, slot + 32)
    server = word(cpu, endpoint + 16)
    assert word(cpu, server + 16) == endpoint
    root = word(cpu, server + 12) & ~63
    assert root and root != request and word(cpu, root + 60) & ~3 == server + 12
    assert word(cpu, root + 52) == request + 52 and word(cpu, request + 60) & ~3 == root + 52
    assert word(cpu, request + 40) == 127 and word(cpu, task + 0x124) == request
    assert word(cpu, task + 0x158) == 21 and (word(cpu, request + 32) << 9) & 0xFFFFFFFF == task
    return dict(event="PECI BLACKBOX request queued", task=task, slot=slot, endpoint=endpoint,
                server=server, root=root, request=request, cursor=word(cpu, request + 36))
