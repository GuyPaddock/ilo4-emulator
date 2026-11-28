"""Measure the event-log library's retry bound in a private HEALTH application fork."""

import struct
from dataclasses import dataclass, field

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R6, UC_CPU_ARM_926)

from initial_task_services import page_descriptor
from runtime_lookup import CLIENT_SERVICE


@dataclass
class RetryWitness:
    """Record native remaining-attempt counts independently of the private controls."""

    attempts: list[int] = field(default_factory=list)
    controls: list[dict[str, int | str]] = field(default_factory=list)

    def observe(self, cpu: Uc, guest: Uc, prefix: int, lower: int, upper: int) -> None:
        """Attach to the application library during each scheduled HEALTH turn."""
        def fork_at_entry(machine: Uc, pc: int, size: int, data: object) -> None:
            assert not self.controls and not self.attempts
            for result in (138, 5):
                self.controls.append(check_retry_bound(cpu, machine, prefix, lower, upper, result))

        def count_at_call(machine: Uc, pc: int, size: int, data: object) -> None:
            count = machine.reg_read(UC_ARM_REG_R6)
            assert count == 80 - len(self.attempts)
            self.attempts.append(count)

        guest.hook_add(UC_HOOK_CODE, fork_at_entry, begin=0x1c25db8, end=0x1c25db8)
        guest.hook_add(UC_HOOK_CODE, count_at_call, begin=0x1c25e08, end=0x1c25e08)


def check_retry_bound(cpu: Uc, guest: Uc, prefix: int, lower: int, upper: int,
                      status: int) -> dict[str, int | str]:
    """Execute the caller with modeled helper returns until its timeout path enters the supervisor."""
    assert status in (138, 5)
    probe = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    probe.ctl_set_cpu_model(UC_CPU_ARM_926)
    probe.context_restore(guest.context_save())
    entry = probe.reg_read(UC_ARM_REG_PC)
    assert entry == 0x1c25db8 and probe.reg_read(UC_ARM_REG_LR) == 0x1c25fe4
    attempts = sleeps = diagnostics = 0
    traps: list[int] = []
    service = CLIENT_SERVICE.encode("ascii") + bytes(1)
    message = b"Timed out trying to get TCP/IP client connection from Resource Manager\n\0"

    def copy_page(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> bool:
        """Copy only DRAM pages visible through the suspended application's translations."""
        page = address & ~4095
        assert page & ~0x1ffffff == prefix
        descriptor = page_descriptor(cpu, page)
        physical = descriptor & ~4095
        assert lower <= physical <= upper - 4096
        machine.mem_map(page, 4096, {0xaae: 5, 0xffe: 3}[descriptor & 4095])
        machine.mem_write(page, bytes(cpu.mem_read(physical, 4096)))
        return True

    def lookup(machine: Uc, pc: int, size: int, data: object) -> None:
        """Supply the specified missing-handle outcome at the observed lookup call site."""
        nonlocal attempts
        assert machine.reg_read(UC_ARM_REG_LR) == 0x1c25e0c
        assert machine.reg_read(UC_ARM_REG_R6) == 80 - attempts
        assert machine.mem_read(prefix + machine.reg_read(UC_ARM_REG_R1), len(service)) == service
        assert machine.mem_read(prefix + machine.reg_read(UC_ARM_REG_R0), 4) == bytes(4)
        attempts += 1
        machine.reg_write(UC_ARM_REG_R0, status)
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    def sleep(machine: Uc, pc: int, size: int, data: object) -> None:
        """Check the requested interval and return immediately within the isolated experiment."""
        nonlocal sleeps
        assert machine.reg_read(UC_ARM_REG_LR) == 0x1c25df4
        packet = prefix + machine.reg_read(UC_ARM_REG_R0)
        assert machine.mem_read(packet, 8) == struct.pack("<II", 0, 1 << 29)
        sleeps += 1
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    def diagnostic(machine: Uc, pc: int, size: int, data: object) -> None:
        """Identify the native diagnostic by its caller and complete format string."""
        nonlocal diagnostics
        assert machine.reg_read(UC_ARM_REG_LR) == 0x1c25e2c
        assert machine.mem_read(prefix + machine.reg_read(UC_ARM_REG_R0), len(message)) == message
        diagnostics += 1

    def stop_on_call(machine: Uc, number: int, data: object) -> None:
        """Stop before kernel services can observe the hypothetical timeout."""
        traps.append(number)
        machine.emu_stop()

    probe.hook_add(UC_HOOK_MEM_UNMAPPED, copy_page)
    probe.hook_add(UC_HOOK_CODE, lookup, begin=0x17a3948, end=0x17a3948)
    probe.hook_add(UC_HOOK_CODE, sleep, begin=0x17a52cc, end=0x17a52cc)
    probe.hook_add(UC_HOOK_CODE, diagnostic, begin=0x17b6694, end=0x17b6694)
    probe.hook_add(UC_HOOK_INTR, stop_on_call)
    probe.emu_start(entry, 0, count=200000)
    assert (attempts, sleeps) == ((80, 80) if status == 138 else (1, 0))
    assert diagnostics == 1 and traps == [2]
    assert (probe.reg_read(UC_ARM_REG_R0), probe.reg_read(UC_ARM_REG_R1)) == (4, 162)
    return dict(event="isolated HEALTH runtime retry bound", lookup_status=status, attempts=attempts,
                waits=sleeps, requested_ms=125 * sleeps, diagnostic_calls=diagnostics,
                handle=4, operation=162, resume=probe.reg_read(UC_ARM_REG_PC))
