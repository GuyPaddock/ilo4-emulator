"""Measure the event-log library's retry bound in a private HEALTH application fork."""

import struct
from dataclasses import dataclass, field

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R6, UC_CPU_ARM_926)

from health_diagnostic import HealthDiagnostic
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

            self.controls.append(check_retry_bound(cpu, machine, prefix, lower, upper, 138, answer_diagnostics=True))
            native = HealthDiagnostic(cpu, prefix)
            self.controls.append(check_retry_bound(cpu, machine, prefix, lower, upper, 138, native=native))

        def count_at_call(machine: Uc, pc: int, size: int, data: object) -> None:
            count = machine.reg_read(UC_ARM_REG_R6)
            assert count == 80 - len(self.attempts)
            self.attempts.append(count)

        guest.hook_add(UC_HOOK_CODE, fork_at_entry, begin=0x1c25db8, end=0x1c25db8)
        guest.hook_add(UC_HOOK_CODE, count_at_call, begin=0x1c25e08, end=0x1c25e08)


def check_retry_bound(cpu: Uc, guest: Uc, prefix: int, lower: int, upper: int,
                      status: int, *, answer_diagnostics: bool = False,
                      native: HealthDiagnostic | None = None) -> dict[str, int | str]:
    """Execute the caller with modeled helper returns until its timeout path enters the supervisor."""
    assert status in (138, 5) and not (answer_diagnostics and native is not None)
    continue_timeout = answer_diagnostics or native is not None
    probe = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    probe.ctl_set_cpu_model(UC_CPU_ARM_926)
    probe.context_restore(guest.context_save())
    entry = probe.reg_read(UC_ARM_REG_PC)
    assert entry == 0x1c25db8 and probe.reg_read(UC_ARM_REG_LR) == 0x1c25fe4
    attempts = sleeps = diagnostics = 0
    traps: list[int] = []
    answered = 0
    milestones: list[int] = []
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
        """Optionally supply a register-only error for each of the four diagnostic requests."""
        nonlocal answered
        if continue_timeout and (machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)) == (4, 162):
            assert number == 2 and machine.reg_read(UC_ARM_REG_PC) == 0x1780a0c and answered < 4
            answered += 1
            if native is None:
                machine.reg_write(UC_ARM_REG_R0, 1)
            else:
                native.dispatch(machine)
            return
        traps.append(number)
        machine.emu_stop()

    def observe_timeout(machine: Uc, pc: int, size: int, data: object) -> None:
        """Check application-visible values at the timeout return and HEALTH's diagnostic."""
        result = machine.reg_read(UC_ARM_REG_R0)
        if pc == 0x1c25e2c:
            assert result == (0xffffffff if native is None else 0)
        elif pc == 0x76d20:
            assert result == 185
        elif pc == 0x76e84:
            # Stock code stores R0 into the word addressed by R1 + 0x184 at 0x76e80.
            address = prefix + machine.reg_read(UC_ARM_REG_R1) + 0x184
            assert result == 0x1c26310 and machine.mem_read(address, 4) == struct.pack("<I", result)
        elif pc == 0x76e64:
            text = b"Could not enable libsocket, error=\0"
            assert machine.mem_read(prefix + result, len(text)) == text
        milestones.append(pc)

    if continue_timeout:
        for pc in (0x1c25e2c, 0x76d20, 0x76e64, 0x76e78, 0x76e84):
            probe.hook_add(UC_HOOK_CODE, observe_timeout, begin=pc, end=pc)
    probe.hook_add(UC_HOOK_MEM_UNMAPPED, copy_page)
    probe.hook_add(UC_HOOK_CODE, lookup, begin=0x17a3948, end=0x17a3948)
    probe.hook_add(UC_HOOK_CODE, sleep, begin=0x17a52cc, end=0x17a52cc)
    probe.hook_add(UC_HOOK_CODE, diagnostic, begin=0x17b6694, end=0x17b6694)
    probe.hook_add(UC_HOOK_INTR, stop_on_call)
    probe.emu_start(entry, 0, count=200000)
    assert (attempts, sleeps) == ((80, 80) if status == 138 else (1, 0))
    assert diagnostics == 1 and traps == [2]
    handle = probe.reg_read(UC_ARM_REG_R0)
    operation = probe.reg_read(UC_ARM_REG_R1)
    if continue_timeout:
        assert answered == 4 and milestones == [0x1c25e2c, 0x76d20, 0x76e64, 0x76e78, 0x76e84]
        assert (handle, operation, probe.reg_read(UC_ARM_REG_PC)) == (4, 94, 0x1780a70)
        if native is not None:
            assert native.counts == [71, 34, 24, 1]
            return dict(event="isolated HEALTH timeout with stock diagnostic dispatch", lookup_status=status,
                        attempts=attempts, waits=sleeps, diagnostic_operation=162, native_replies=answered,
                        native_status=0, packet_output_offset=156, message_bytes=sum(native.counts),
                        diagnostic_return=0, health_result=185, health_resume=0x76e78,
                        handle=handle, operation=operation, resume=probe.reg_read(UC_ARM_REG_PC))
        return dict(event="exploratory HEALTH timeout continuation", lookup_status=status, attempts=attempts,
                    waits=sleeps, diagnostic_operation=162, modeled_status=1, modeled_replies=answered,
                    diagnostic_return=0xffffffff, health_result=185, health_resume=0x76e78,
                    handle=handle, operation=operation, resume=probe.reg_read(UC_ARM_REG_PC))
    assert (probe.reg_read(UC_ARM_REG_R0), probe.reg_read(UC_ARM_REG_R1)) == (4, 162)
    return dict(event="isolated HEALTH runtime retry bound", lookup_status=status, attempts=attempts,
                waits=sleeps, requested_ms=125 * sleeps, diagnostic_calls=diagnostics,
                handle=4, operation=162, resume=probe.reg_read(UC_ARM_REG_PC))
