"""Read-only witnesses for the first native HEALTH fan dispatch."""

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R6, UC_ARM_REG_R7

from initial_task_services import page_descriptor
from retry_lookup import local_slot, word
from smif_transfer import Events

# Same downstream sites as the isolated fan-construction fixture, in HEALTH coordinates.
OUTPUT_SITES = (0x36C5C, 0x36304, 0x3523C, 0x33FDC, 0x20D90)


def observe_lookup(cpu: Uc, guest: Uc, prefix: int, task: int, ocsd: bool, events: Events) -> None:
    """Identify lookups by their actual read-only service string.

    Args:
        cpu: Kernel memory with the task's translation tables.
        guest: HEALTH context on this turn.
        prefix: Current virtual base of HEALTH.
        task: Task issuing the lookup.
        ocsd: Select the OCSD caller rather than the power manager clients.
        events: Ordered observations for this turn.
    """
    expected, label = (0x79784, b"hostService\0") if ocsd else (0x838BC, b"pwrmgr_api\0")

    def returned(machine: Uc, pc: int, width: int, data: object) -> None:
        """Check the pointer and page permissions on the lookup return path."""
        pointer = machine.reg_read(UC_ARM_REG_R7)
        pte = page_descriptor(cpu, prefix + (pointer & ~4095))
        assert pointer == expected and pte & 4095 == 0xAAE and width == 4
        assert cpu.mem_read((pte & ~4095) + pointer % 4096, len(label)) == label
        events.append(dict(event="HEALTH service lookup result", task=task, pc=pc, pointer=pointer,
                           name=label[:-1].decode("ascii"), result=machine.reg_read(UC_ARM_REG_R0)))

    guest.hook_add(UC_HOOK_CODE, returned, begin=0x18818BC, end=0x18818BC)


def observe_fan(cpu: Uc, guest: Uc, prefix: int, task: int, events: Events) -> None:
    """Observe the real task's semaphore, mode and two platform count inputs.

    Args:
        cpu: Kernel context that owns the namespace and semaphore records.
        guest: HEALTH context selected by the native scheduler.
        prefix: Address-space base for this dispatch.
        task: Registered fan task.
        events: Current dispatch's trace.
    """
    namespace = word(cpu, task + 0x78)

    def sample(machine: Uc, pc: int, width: int, data: object) -> None:
        """Observe guest registers without mapping data before the guest reads it."""
        assert width == 4 and word(cpu, 0x203B5B4C) == task
        r0, r1 = machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)
        if pc in (0x39114, 0x39118):
            handle = word(machine, prefix + 0xC8A6C)
            record = local_slot(cpu, namespace, handle)
            assert word(cpu, record) == handle << 6 | 9 and r1 == 0
            assert r0 == (handle if pc == 0x39114 else 0)
            events.append(dict(event="HEALTH fan semaphore", task=task, pc=pc, handle=handle,
                               record=record, depth=word(cpu, record + 28), owner=word(cpu, record + 32)))
        elif pc == 0x391C0:
            mode = machine.reg_read(UC_ARM_REG_R6)
            assert mode == 0xC0A7C
            events.append(dict(event="HEALTH fan mode", task=task, pc=pc, value=word(machine, prefix + mode)))
        elif pc == 0x9DD88:
            # The guest has just loaded both halfwords, added them and truncated to 16 bits.
            first = int.from_bytes(machine.mem_read(prefix + 0x190F48, 2), "little")
            second = int.from_bytes(machine.mem_read(prefix + 0x190F4C, 2), "little")
            assert r1 == first and r0 == (first + second) & 0xFFFF
            events.append(dict(event="HEALTH fan count result", task=task, pc=pc, first=first, second=second, total=r0))
        else:
            events.append(dict(event="HEALTH fan output or release site", task=task, pc=pc))

    for site in (0x39114, 0x39118, 0x391C0, 0x9DD88, 0x3942C, *OUTPUT_SITES):
        guest.hook_add(UC_HOOK_CODE, sample, begin=site, end=site)
