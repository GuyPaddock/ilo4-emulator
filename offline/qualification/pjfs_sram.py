"""Isolated sensitivity controls for PJFS's first configuration SRAM copy."""

import ctypes
import hashlib
import struct
from dataclasses import dataclass

from unicorn import (UC_ARCH_ARM, UC_HOOK_INTR, UC_HOOK_MEM_READ, UC_HOOK_MEM_UNMAPPED, UC_HOOK_MEM_WRITE,
                     UC_MODE_ARM, UC_PROT_READ, Uc)
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3,
                               UC_CPU_ARM_926)

from initial_task_services import page_descriptor


def check_sram_copy(cpu: Uc, guest: Uc, prefix: int, dram_base: int,
                    dram_size: int) -> list[dict[str, int | str]]:
    """Fork only application memory and run each supplied page until the next supervisor call."""
    events: list[dict[str, int | str]] = []
    for pattern in ("zero", "ones", "indexed"):
        if pattern == "indexed":
            contents = bytes((index * 73 + index // 256) % 256 for index in range(4096))
        else:
            contents = bytes([255 if pattern == "ones" else 0]) * 4096
        probe = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        probe.ctl_set_cpu_model(UC_CPU_ARM_926)
        probe.context_restore(guest.context_save())
        source = prefix + probe.reg_read(UC_ARM_REG_R1)
        destination = prefix + probe.reg_read(UC_ARM_REG_R0)
        caller = probe.reg_read(UC_ARM_REG_LR)
        assert source == prefix + 0x61000 and caller == 0x127d0
        probe.mem_map(source, 4096, UC_PROT_READ)
        probe.mem_write(source, contents)
        reads = bytearray(4096)

        def observe_read(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Mark each SRAM byte consumed by an executed load."""
            start = address - source
            assert 0 <= start <= len(reads) - size
            reads[start:start + size] = bytes([1]) * size

        def copy_page(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> bool:
            """Copy an existing private translation into the independent application fork."""
            page = address & ~4095
            assert page & ~0x1ffffff == prefix
            descriptor = page_descriptor(cpu, page)
            physical = descriptor & ~4095
            assert dram_base <= physical <= dram_base + dram_size - 4096
            permissions = {0xaae: 5, 0xffe: 3}[descriptor & 4095]
            machine.mem_map(page, 4096, permissions)
            machine.mem_write(page, bytes(cpu.mem_read(physical, 4096)))
            return True

        traps: list[int] = []

        def stop_on_call(machine: Uc, number: int, data: object) -> None:
            """Stop before the kernel could observe the synthetic application state."""
            traps.append(number)
            machine.emu_stop()

        probe.hook_add(UC_HOOK_MEM_UNMAPPED, copy_page)
        probe.hook_add(UC_HOOK_MEM_READ, observe_read, begin=source, end=source + 4095)
        probe.hook_add(UC_HOOK_INTR, stop_on_call)
        probe.emu_start(probe.reg_read(UC_ARM_REG_PC), caller, count=10000)
        assert probe.reg_read(UC_ARM_REG_PC) == caller and not traps
        length = sum(reads)
        assert length == 512 and reads == bytes([1]) * length + bytes(4096 - length)
        assert probe.mem_read(destination, length) == contents[:length]
        # Invalidate the translated block ending at the previous emulation stop.
        probe.ctl_flush_tb()
        probe.emu_start(caller, 0, count=100000)
        assert traps == [2] and sum(reads) == length
        assert (probe.reg_read(UC_ARM_REG_R0), probe.reg_read(UC_ARM_REG_R1)) == (78, 88)
        events.append(dict(event="synthetic SRAM copy control", pattern=pattern, copied=length, distinct_bytes_read=sum(reads),
                           source=source - prefix, destination=destination - prefix,
                           copy_sha256=hashlib.sha256(contents[:length]).hexdigest(),
                           handle=probe.reg_read(UC_ARM_REG_R0), operation=probe.reg_read(UC_ARM_REG_R1),
                           resume=probe.reg_read(UC_ARM_REG_PC)))
    return events


@dataclass
class PjfsConfigurationStartup:
    """Keep the native objects observed across the configuration startup yield."""

    parent: int = 0
    worker_handle: int = 0
    worker: int = 0
    fyi_reference: int = 0
    dhcp_client: int = 0
    result_written: bool = False


class SyntheticSram:
    """Disposable backing for an explicitly selected configuration SRAM control."""

    def __init__(self, fill: int) -> None:
        assert fill in (0, 255)
        self.fill = fill
        self.filled = False
        self.local = 0x61000
        self.size = 0x36000
        self.buffer = ctypes.create_string_buffer(self.size)
        ctypes.memset(ctypes.addressof(self.buffer), fill, self.size)

    def expose_input(self, guest: Uc, prefix: int) -> None:
        """Expose the first synthetic page to the initial application load."""
        guest.mem_map_ptr(prefix + self.local, 4096, UC_PROT_READ, ctypes.addressof(self.buffer))

    def run_fill(self, cpu: Uc, guest: Uc, prefix: int, target: int) -> dict[str, int | str]:
        """Execute the native supervisor call while checking its complete store sequence."""
        assert not self.filled
        packet = guest.reg_read(UC_ARM_REG_R3)
        local, length, value = struct.unpack("<3I", guest.mem_read(prefix + packet, 12))
        assert (local, length, value) == (self.local, self.size - 4096, 255)
        base = prefix + local
        for offset in range(0, self.size, 4096):
            assert page_descriptor(cpu, base + offset) == (0xd000a000 + offset) | 0xff2
        assert self.buffer.raw == bytes([self.fill]) * self.size
        written = 0
        stores = 0

        def observe(machine: Uc, access: int, address: int, size: int, data: int, user: object) -> None:
            nonlocal written, stores
            assert size == 4 and address == base + written and written + size <= length
            assert data & 0xffffffff == 0xffffffff
            if stores == 0:
                assert machine.reg_read(UC_ARM_REG_PC) == 0x200b2f2c
            written += size
            stores += 1

        cpu.mem_map_ptr(base, self.size, 3, ctypes.addressof(self.buffer))
        hook = cpu.hook_add(UC_HOOK_MEM_WRITE, observe, begin=base, end=base + self.size - 1)
        try:
            cpu.emu_start(0x20001008, target, count=1000000)
            assert cpu.reg_read(UC_ARM_REG_PC) == target and cpu.reg_read(UC_ARM_REG_R0) == 0
            assert written == length
            assert self.buffer.raw == bytes([value]) * length + bytes([self.fill]) * (self.size - length)
            assert guest.mem_read(base, 4096) == self.buffer.raw[:4096]
        finally:
            cpu.hook_del(hook)
            cpu.mem_unmap(base, self.size)
        self.filled = True
        return dict(event="native fill of synthetic configuration SRAM", fill=self.fill, request=packet,
                    local=local, physical=0xd000a000, length=written, stores=stores, value=value,
                    trailing_bytes=self.size - length, status=0, resume=target)
