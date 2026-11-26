"""Execute the bounded fan policy in private ARM test memory.

The default machine isolates the policy. A stock fixture may instead supply its CPU
for the same-address-space calling-convention regression.
"""

import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_R12, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
    UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_SP,
)


@dataclass(frozen=True)
class WorkerFrameLayout:
    """Size, alignment and byte offsets emitted by the target C compiler."""

    size: int
    alignment: int
    bank: int
    scratch: int
    samples: int
    issue: int


@dataclass(frozen=True)
class ArmProgram:
    """Standalone policy instructions and the entry offsets exported by the ARM compiler."""

    code: bytes
    offsets: dict[str, int]
    frame: WorkerFrameLayout


def compile_policy(directory: Path) -> ArmProgram:
    """Build the policy without firmware symbols or a target runtime.

    Args:
        directory: Scratch directory for compiler output.

    Returns:
        Relocation-free ARM text and the policy's callable entry points.
    """
    obj = directory / "bounded.o"
    raw = directory / "bounded.text"
    subprocess.run([
        "clang", "--target=arm-none-eabi", "-mcpu=arm1176jzf-s", "-marm", "-ffreestanding",
        "-std=c11", "-O2", "-mllvm", "-max-store-memset=96", "-Wall", "-Wextra", "-Werror",
        "-c", str(Path(__file__).with_name("bounded_hold.c")), "-o", str(obj),
    ], check=True)
    relocations = subprocess.check_output(["llvm-readelf", "-r", obj], text=True)
    undefined = subprocess.check_output(["llvm-nm", "-u", obj], text=True)
    if "'.rel.text'" in relocations or "'.rela.text'" in relocations or undefined.strip():
        raise ValueError("policy requires an external symbol or a text relocation")
    symbols = subprocess.check_output(["llvm-nm", "-P", obj], text=True)
    offsets = {}
    for line in symbols.splitlines():
        name, kind, offset, *_ = line.split()
        if kind == "T":
            offsets[name] = int(offset, 16)
    layout_file = directory / "worker.layout"
    subprocess.run(["llvm-objcopy", "--dump-section", f".text={raw}",
                    "--dump-section", f".worker_layout={layout_file}", obj], check=True)
    frame = WorkerFrameLayout(*struct.unpack("<6I", layout_file.read_bytes()))
    code = raw.read_bytes()
    if not 0 < len(code) <= 4092 or any(offset % 4 or offset >= len(code) for offset in offsets.values()):
        raise ValueError("invalid test code page or function offset")
    return ArmProgram(code, offsets, frame)


def fan_descriptor(fan: int) -> bytes:
    """Construct the ordinary HoloShed descriptor for a synthetic one-based fan."""
    return bytes.fromhex("00 00 0c 14 00 00") + bytes([15 + fan]) + bytes(9)


class BoundedHold:
    """A single output worker owns an aligned state bank and private stack.

    Guard bytes on both sides of the state detect overrun on every return.
    Unmapped pages separate executable code, the stack and the state bank.
    """

    def __init__(self, program: ArmProgram, *, stock_cpu: Uc | None = None) -> None:
        """Create a new worker with the reset default and a fixed instruction limit.

        Args:
            program: Independently compiled policy text.
            stock_cpu: Existing offline machine; place test allocations beyond its mappings.
        """
        self.program = program
        self.owner: int | None = None
        self.shared_cpu = stock_cpu is not None
        self.cpu = stock_cpu if stock_cpu is not None else Uc(UC_ARCH_ARM, UC_MODE_ARM)
        origin = 0x4000000 if self.shared_cpu else 0
        self.code = origin + 0x10000
        self.stack = origin + 0x20F00
        self.bank = origin + 0x30010
        self.scratch = origin + 0x40010
        self.issue_inputs = origin + 0x50000
        self.clock = origin + 0x51000
        self.samples = origin + 0x52010
        self.replay_registers: dict[int, int] = {}
        self.cpu.mem_map(self.code, 4096, UC_PROT_READ | UC_PROT_EXEC)
        self.cpu.mem_write(self.code, program.code)
        self.cpu.mem_map(origin + 0x20000, 4096, UC_PROT_READ | UC_PROT_WRITE)
        self.cpu.mem_map(origin + 0x30000, 4096, UC_PROT_READ | UC_PROT_WRITE)
        self.cpu.mem_map(origin + 0x40000, 4096, UC_PROT_READ | UC_PROT_WRITE)
        self.cpu.mem_map(self.issue_inputs, 4096, UC_PROT_READ)
        self.cpu.mem_map(self.clock, 4096, UC_PROT_READ)
        self.cpu.mem_map(origin + 0x52000, 4096, UC_PROT_READ | UC_PROT_WRITE)
        self.guards: list[int] = []
        self.guard = bytes([0xA5]) * 16
        self.bank_size = self._call("size")
        self.scratch_size = self._call("pass_size")
        self.sample_size = self._call("sample_size")
        for address, size in ((self.bank, self.bank_size), (self.scratch, self.scratch_size),
                              (self.samples, self.sample_size)):
            if not 0 < size <= 4064:
                raise ValueError("policy state does not fit its guarded page")
            self.guards.extend((address - 16, address + size))
        for address in self.guards:
            self.cpu.mem_write(address, self.guard)

        self.initialize()

    def reserve_worker_frame(self, top: int) -> int:
        """Place the compiler-defined owner at an aligned, mapped test stack top.

        Args:
            top: Exclusive upper address of the reservation.

        Returns:
            Base address for the stock task's initial stack pointer.
        """
        frame = self.program.frame
        base = top - frame.size
        if frame.alignment != 8 or base % frame.alignment or not (
                0 <= frame.bank < frame.bank + self.bank_size <= frame.scratch
                < frame.scratch + self.scratch_size <= frame.samples
                < frame.samples + self.sample_size <= frame.issue < frame.issue + 40 <= frame.size):
            raise ValueError("invalid worker stack reservation")
        self.owner = base
        self.bank = base + frame.bank
        self.scratch = base + frame.scratch
        self.samples = base + frame.samples
        self.issue_inputs = base + frame.issue
        return base

    def initialize(self) -> None:
        """Begin a new owner lifetime with smoothing disabled, even on recycled memory."""
        if self.owner is None:
            self._call("initialize", self.bank, self.scratch, self.samples)
        else:
            self._call("owner_initialize", self.owner)

    def _call(self, operation: str, *arguments: int) -> int:
        """Call a policy function using 32-bit ARM procedure-call argument words.

        Args:
            operation: Name suffix of the C entry point.
            arguments: Words in ABI order, including the little-endian time pair.

        Returns:
            The returned r0 word. Void calls ignore it.
        """
        if not self.shared_cpu:
            return self._invoke(operation, arguments)
        # The emulator performs this handoff. Save only caller-clobbered words
        # and flags; any callee-saved register corruption must remain observable.
        volatile = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                    UC_ARM_REG_R12, UC_ARM_REG_LR, UC_ARM_REG_CPSR)
        if len(arguments) > 4:
            raise ValueError("shared-worker fixture uses register arguments only")
        saved = struct.pack("<7I", *(self.cpu.reg_read(reg) for reg in volatile))
        sp = self.cpu.reg_read(UC_ARM_REG_SP)
        pc = self.cpu.reg_read(UC_ARM_REG_PC)
        self.cpu.mem_write(sp - len(saved), saved)
        self.stack = (sp - len(saved)) & ~7
        result = self._invoke(operation, arguments)
        restored = bytes(self.cpu.mem_read(sp - len(saved), len(saved)))
        if restored != saved:
            raise AssertionError("policy overwrote saved native registers")
        for register, word in zip(volatile, struct.unpack("<7I", restored), strict=True):
            self.cpu.reg_write(register, word)
        self.cpu.reg_write(UC_ARM_REG_SP, sp)
        self.cpu.reg_write(UC_ARM_REG_PC, pc)
        return result

    def _invoke(self, operation: str, arguments: tuple[int, ...]) -> int:
        """Execute one compiled entry and check stack balance and preserved registers."""
        registers = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
        preserved = (UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
                     UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11)
        if not self.shared_cpu:
            for index, register in enumerate(preserved):
                self.cpu.reg_write(register, 0xA55A1000 + index)
        saved_registers = tuple(self.cpu.reg_read(reg) for reg in preserved)
        for register, value in zip(registers, arguments):
            self.cpu.reg_write(register, value)
        if len(arguments) > len(registers):
            stack_args = arguments[len(registers):]
            self.cpu.mem_write(self.stack, struct.pack(f"<{len(stack_args)}I", *stack_args))
        end = self.code + 4092
        self.cpu.reg_write(UC_ARM_REG_SP, self.stack)
        self.cpu.reg_write(UC_ARM_REG_LR, end)
        entry = self.code + self.program.offsets["bounded_hold_" + operation]
        self.cpu.emu_start(entry, end, count=256)
        if self.cpu.reg_read(UC_ARM_REG_PC) != end or self.cpu.reg_read(UC_ARM_REG_SP) != self.stack:
            raise RuntimeError(f"ARM policy {operation} failed to return within budget with a balanced stack")
        for index, register in enumerate(preserved):
            if self.cpu.reg_read(register) != saved_registers[index]:
                raise RuntimeError(f"ARM policy {operation} changed caller's r{index + 4}")
        for address in self.guards:
            if self.cpu.mem_read(address, 16) != self.guard:
                raise RuntimeError(f"ARM policy {operation} wrote outside its state allocation")
        return self.cpu.reg_read(UC_ARM_REG_R0)

    def issue(self, fan: int, tick: int, demand: int, ordinary: bool = True) -> int:
        """Select duty for one native issue at a supplied elapsed millisecond count.

        Args:
            fan: One-based physical fan.
            tick: Monotonic milliseconds representable by the 64-bit microsecond clock.
            demand: Native PWM byte.
            ordinary: Whether native selection and dispatch permit a hold.

        Returns:
            Candidate PWM byte for this issue.
        """
        self.begin(fan)
        if not ordinary:
            self.exclude()
        output = self.select(tick, demand, mode=1, history=demand, group=demand, ceiling=0,
                             descriptor=fan_descriptor(fan), register_offset=15 + fan,
                             prior_register=self.replay_registers.get(fan, 0), record_id=fan)
        self.replay_registers[fan] = output
        self.finish()
        return output

    def configure(self, duration: int) -> bool:
        """Apply an owner-side setting at a pass boundary.

        Args:
            duration: Hold duration in milliseconds, zero to disable.

        Returns:
            Whether the setting was accepted.
        """
        # The guest checks the duration limit. Reject values that cannot be
        # represented by its argument before Unicorn narrows the register.
        if not 0 <= duration <= 0xFFFFFFFF:
            return False
        if self.owner is not None:
            return bool(self._call("owner_configure", self.owner, duration))
        return bool(self._call("configure", self.bank, self.scratch, duration))

    def invalidate(self) -> None:
        """Discard all channels' histories on a native worker handover or clear."""
        if self.owner is None:
            self._call("invalidate", self.bank, self.scratch)
        else:
            self._call("owner_invalidate", self.owner)

    def reset_samples(self) -> None:
        """Start a fresh register-sampled channel pass."""
        self._call("reset_samples", self.samples)

    def capture_sample(self, kind: int, source: int, value: int) -> None:
        """Submit one register observation to the compiled pass accumulator."""
        if self.owner is None:
            self._call("capture", self.samples, kind, source, value)
        else:
            self._call("owner_capture", self.owner, kind, source, value)

    def sampled_group(self, source: int) -> int:
        """Return the group's PWM byte or 256 for an ineligible pass."""
        return self._call("sampled_group", self.samples, source)

    def can_sample_record(self, record: int, descriptor: int, resolved_bank: int, mapped_bank: int) -> bool:
        """Check the selected bank and stock HEALTH range before reading the fan record."""
        return bool(self._call("can_sample_record", record, descriptor, resolved_bank, mapped_bank))

    def begin(self, fan: int) -> bool:
        """Start a pass, abandoning any previous, unfinished issue.

        Args:
            fan: One-based physical fan.

        Returns:
            Whether the owner may consider this pass for a hold.
        """
        return bool(self._call("begin", self.bank, fan, self.scratch))

    def applied_duration_ms(self) -> int:
        """Read the worker's effective hold duration at a grouped-pass boundary."""
        if self.owner is None:
            raise ValueError("duration readback requires a worker frame")
        return self._call("owner_duration_ms", self.owner)

    def is_enabled(self) -> bool:
        """Check whether the next group should run the hold policy."""
        return self.applied_duration_ms() != 0

    def begin_sampled(self, fan: int) -> bool:
        """Begin one channel and discard every sample from its previous activation."""
        if self.owner is not None:
            return bool(self._call("owner_begin", self.owner, fan))
        return bool(self._call("begin_sampled", self.bank, fan, self.scratch, self.samples))

    def exclude(self) -> None:
        """Latch that stock took an exceptional or non-raw route on this pass."""
        if self.owner is None:
            self._call("exclude", self.scratch)
        else:
            self._call("owner_exclude", self.owner)

    def select(self, tick: int, demand: int, *, mode: int, history: int, group: int,
               ceiling: int, descriptor: bytes, register_offset: int, prior_register: int,
               record_id: int, resolved_bank: int = 0x30000, mapped_bank: int = 0x30000) -> int:
        """Prepare the store operand without publishing persistent history.

        Args:
            tick: Elapsed milliseconds to publish on the synthetic microsecond clock.
            demand: Native byte operand.
            mode: Native controller mode word at issue.
            history: Native requested duty in the history word.
            group: Current group duty byte.
            ceiling: Current configured PWM ceiling, or zero for no ceiling.
            descriptor: Sixteen raw bytes from the current channel record.
            register_offset: Native byte offset used by the register instruction.
            prior_register: Byte already read by the native register routine before this write.
            record_id: Opaque physical record identity from the current native channel iteration.
            resolved_bank: Base operand retained by the native register instruction.
            mapped_bank: Current fan-bank entry in the native mapping table.

        Returns:
            Duty to issue on this pass.
        """
        if len(descriptor) != 16:
            raise ValueError("expected a 16-byte native descriptor")
        fields = struct.pack("<IIBBBBI16sII", mode, history, group, demand, ceiling, prior_register,
                             register_offset, descriptor, resolved_bank, mapped_bank)
        self.cpu.mem_write(self.issue_inputs, fields)
        self.cpu.mem_write(self.clock, struct.pack("<Q", tick * 1000))
        return self._call("select", self.scratch, self.issue_inputs, self.clock, record_id)

    def select_sampled(self, tick: int, demand: int, *, record_id: int, descriptor_address: int,
                       mode: int, history: int, register_offset: int, resolved_bank: int,
                       mapped_bank: int, prior_register: int) -> int:
        """Feed the native operand words to the policy owning this channel's samples."""
        words = struct.pack("<9I", record_id, descriptor_address, mode, history, register_offset,
                            resolved_bank, mapped_bank, prior_register, demand)
        self.cpu.mem_write(self.issue_inputs, words)
        self.cpu.mem_write(self.clock, struct.pack("<Q", tick * 1000))
        if self.owner is not None:
            return self._call("owner_select", self.owner, self.clock)
        return self._call("select_sampled", self.scratch, self.issue_inputs, self.samples, self.clock)

    def finish(self) -> None:
        """Publish this pass's history once the native byte issue has completed."""
        if self.owner is not None:
            raise ValueError("worker completion requires native return operands")
        self._call("finish", self.bank, self.scratch)

    def complete_issue(self, status: int, address: int, issued_byte: int) -> None:
        """Close a staged owner decision using the issuing dispatcher's return.

        Args:
            status: Native access status word.
            address: Effective register address from the retained store operands.
            issued_byte: Full data word retained from the raw register store.
        """
        if self.owner is None:
            raise ValueError("native return requires a worker frame")
        self._call("owner_finish", self.owner, status, address, issued_byte)
