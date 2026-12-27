"""Observe USB service construction without supplying allocation or IPC results."""

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R8,
)

from health_interface import task_name
from initial_task_services import page_descriptor
from provider_syslog import referenced_queue_region
from retry_lookup import local_slot, word
from startup_region import StartupRegion

WORKER = 0x23485000
ENTRY = 0x1D218
CREATE = 0x1881164
SIZED = 0x18811C4
REFERENCE = 258


def observe(cpu: Uc, guest: Uc, prefix: int, events: list[dict]) -> None:
    """Record the selected child and the shared service constructor arguments."""
    assert task_name(cpu, WORKER) == "usb_service_TASK"
    namespace = word(cpu, WORKER + 0x78)
    child = local_slot(cpu, namespace, 356)
    assert word(cpu, child) == 356 << 6 | 6 and word(cpu, child + 16) == WORKER

    def record(machine: Uc, pc: int, size: int, data: object) -> None:
        assert word(cpu, 0x203B5B4C) == WORKER and size == 4
        if pc == CREATE:
            name, handler, request, reply = (machine.reg_read(reg) for reg in
                                             (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
            assert name == 0x67088
            descriptor = page_descriptor(cpu, prefix + (name & ~4095))
            assert descriptor & 4095 in (0xAAE, 0xFFE)
            assert cpu.mem_read((descriptor & ~4095) + name % 4096, 12) == b"usb_service\0"
            events.append(dict(event="USB service constructor", task=WORKER, pc=pc, child=356,
                               handler=handler, request=request, reply=reply, name="usb_service"))
        else:
            assert pc == SIZED
            events.append(dict(event="USB service queue dimensions", task=WORKER, pc=pc,
                               entries=machine.reg_read(UC_ARM_REG_R6), width=machine.reg_read(UC_ARM_REG_R8)))

    for pc in (CREATE, SIZED):
        guest.hook_add(UC_HOOK_CODE, record, begin=pc, end=pc)


def before_map(cpu: Uc, prefix: int, source: int, events: list[dict], low: int, high: int) -> StartupRegion:
    """Follow reference 258 from the running worker to its unbound view."""
    assert word(cpu, 0x203B5B4C) == WORKER
    region = referenced_queue_region(cpu, WORKER, prefix, source, REFERENCE, events, low, high)
    assert region.page == prefix + 0x6F000
    events.append(dict(event="USB service view resolved", task=WORKER, handle=REFERENCE,
                       source=source, view=word(cpu, region.destination) >> 6,
                       slot=local_slot(cpu, region.owner, REFERENCE), target=region.destination,
                       physical=region.physical, local=region.page - prefix))
    return region
