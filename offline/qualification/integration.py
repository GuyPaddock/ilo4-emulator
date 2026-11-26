"""Run successive stock fan-4 output paths in a single synthetic ARM address space."""

import sys
from pathlib import Path

from unicorn import UC_HOOK_BLOCK, UC_HOOK_CODE, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
    UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_SP,
)

from stock_tail import CHANNEL, HISTORY, REGISTER, make_machine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fan_hold import FanHold


GLOBAL_RECORD = 0x22000
TABLE = 0x40000
FAULT_COUNT = 0x11B4E8
FLAGS = 0x58
CACHE = 0x5C
GROUP = 0x5D


def store(cpu: Uc, address: int, value: int, size: int = 1) -> None:
    """Set a synthetic input to a stock instruction."""
    cpu.mem_write(address, value.to_bytes(size, "little"))


def read(cpu: Uc, address: int, size: int = 1) -> int:
    """Read an unsigned ARM value."""
    return int.from_bytes(cpu.mem_read(address, size), "little")


def execute(cpu: Uc, start: int, end: int, instruction_limit: int = 10000) -> None:
    """Stop at the expected boundary, including when an unexpected path loops."""
    cpu.ctl_flush_tb()  # A previous run may have translated past this stop address.
    cpu.emu_start(start, end, count=instruction_limit)
    if cpu.reg_read(UC_ARM_REG_PC) != end:
        raise RuntimeError(f"unexpected stop at {cpu.reg_read(UC_ARM_REG_PC):#x}")


class OutputPasses:
    """Share native RAM and record every emitted register store across passes."""

    def __init__(self, image: bytes, hold: bool) -> None:
        self.cpu = make_machine(image)
        self.policy = FanHold(5.0) if hold else None
        self.blocks: set[int] = set()
        self.writes: list[int] = []
        self.cpu.hook_add(UC_HOOK_BLOCK, self.record_block)
        self.cpu.hook_add(UC_HOOK_MEM_WRITE, self.record_write, begin=REGISTER, end=REGISTER)
        # Real indexed and global record lookups consume this platform table.
        store(self.cpu, 0xD63F4, TABLE, 4)
        store(self.cpu, TABLE + 0x1F50, 6, 2)
        store(self.cpu, TABLE + 3 * 4, CHANNEL, 4)
        store(self.cpu, TABLE + 6 * 4, GLOBAL_RECORD, 4)
        store(self.cpu, 0xC0A7C, 1, 4)
        store(self.cpu, CHANNEL + 0x62, 160)
        store(self.cpu, GLOBAL_RECORD + 0x62, 145)
        self.cpu.reg_write(UC_ARM_REG_R7, read(self.cpu, 0xE10240, 4))

    def record_block(self, cpu: Uc, address: int, size: int, data: object) -> None:
        """Distinguish a taken exceptional path even when its value loses the max."""
        self.blocks.add(address)

    def record_write(self, cpu: Uc, access: int, address: int, size: int,
                     value: int, data: object) -> None:
        """Count repeated stores even if they leave the register unchanged."""
        self.writes.append(value)

    def check_pass(self, label: str, second: int, group: int, expected: tuple[int, ...],
                   expected_writes: list[int], late_manual: int | None = None,
                   late_skip: bool = False, expected_status: int = 0) -> None:
        """Check history, raw cache, register, sticky status and actual store sequence."""
        cpu = self.cpu
        self.blocks.clear()
        self.writes.clear()
        store(cpu, CHANNEL + GROUP, group)
        cpu.reg_write(UC_ARM_REG_R6, 3)
        execute(cpu, 0xE10004, 0xE107EC)
        native = read(cpu, HISTORY, 4)
        if late_manual is not None:
            # Place the real shell setter's byte stores after this pass's mode checks.
            set_manual_duty(cpu, CHANNEL, late_manual)
        if self.policy:
            exceptional = bool(self.blocks.intersection(
                {0xE0FD1C, 0xE10560, 0xE105F4, 0xE10670, 0xE10110, 0xE10180}
            ))
            selected = self.policy.update(4, second, native, normal=not exceptional)
            cpu.reg_write(UC_ARM_REG_R5, selected)
        if late_skip:
            store(cpu, 0xC0A7C, 0, 4)
        result_slot = cpu.reg_read(UC_ARM_REG_SP) + 16
        store(cpu, result_slot, 0xBAD, 4)
        execute(cpu, 0xE107EC, 0xE10940)
        result = read(cpu, result_slot, 4)
        expected_result = 0xBAD if late_skip else expected_status
        if result != expected_result or read(cpu, CHANNEL + GROUP) != group:
            raise AssertionError((label, "dispatch result or group", result, group))
        if self.policy and not self.writes:
            self.policy.channels.pop(4, None)
        observed = (native, read(cpu, CHANNEL + CACHE), read(cpu, REGISTER),
                    read(cpu, CHANNEL + 0x5A))
        if (observed, self.writes) != (expected, expected_writes):
            raise AssertionError((label, observed, self.writes, expected, expected_writes))
        print(label, observed, self.writes, f"access={result}" if result != 0xBAD else "skipped")


def set_manual_duty(cpu: Uc, record: int, duty: int) -> None:
    """Interpose the shell setter's native stores, preserving the paused task context."""
    context = cpu.context_save()
    cpu.reg_write(UC_ARM_REG_R0, duty)
    cpu.reg_write(UC_ARM_REG_R2, record)
    execute(cpu, 0xE19FEC, 0xE1A00C)
    cpu.context_restore(context)


def check_retries(image: bytes, hold: bool) -> None:
    """Repeated skips and failures must resume even with an unchanged cache byte."""
    run = OutputPasses(image, hold)
    held = 93 if hold else 86
    run.check_pass("seed", 0, 93, (93, 93, 93, 0), [93])
    store(run.cpu, CHANNEL + FLAGS, 0x800, 2)
    run.check_pass("skip", 1, 86, (86, held, 93, 0), [], late_skip=True)
    store(run.cpu, 0xC0A7C, 1, 4)
    run.check_pass("repeat skip", 2, 86, (86, 86, 93, 0), [], late_skip=True)
    store(run.cpu, CHANNEL + FLAGS, 0, 2)
    store(run.cpu, 0xC0A7C, 1, 4)
    run.check_pass("resume", 3, 86, (86, 86, 86, 0), [86])
    run.check_pass("rise", 4, 93, (93, 93, 93, 0), [93])
    store(run.cpu, CHANNEL + 0x33, 0)
    run.check_pass("invalid descriptor", 5, 86, (86, held, 93, 8), [], expected_status=1)
    run.check_pass("repeat failure", 6, 86, (86, 86, 93, 8), [], expected_status=1)
    store(run.cpu, CHANNEL + 0x33, 20)
    run.check_pass("repair", 7, 86, (86, 86, 86, 8), [86])
    run.check_pass("repeat success", 8, 86, (86, 86, 86, 8), [86])
    store(run.cpu, CHANNEL + 0x32, 0)
    run.check_pass("unsupported descriptor type", 9, 105, (105, 105, 86, 8), [])
    store(run.cpu, CHANNEL + 0x32, 12)
    run.check_pass("restore descriptor", 10, 105, (105, 105, 105, 8), [105])


def check_modes(image: bytes, hold: bool) -> None:
    """Test pending decreases across native fault overlap, manual precedence and clear."""
    run = OutputPasses(image, hold)
    held = 93 if hold else 86
    run.check_pass("seed", 0, 93, (93, 93, 93, 0), [93])
    run.check_pass("pending", 1, 86, (86, held, held, 0), [held])
    store(run.cpu, FAULT_COUNT, 2)
    run.check_pass("two sensor faults", 2, 86, (160, 160, 160, 0), [160])
    store(run.cpu, FAULT_COUNT, 1)
    run.check_pass("one sensor fault", 3, 86, (160, 160, 160, 0), [160])
    set_manual_duty(run.cpu, CHANNEL, 77)
    run.check_pass("local lock with fault", 4, 86, (77, 77, 77, 0), [77])
    set_manual_duty(run.cpu, GLOBAL_RECORD, 69)
    run.check_pass("global and local lock with fault", 5, 86, (69, 69, 69, 0), [69])
    store(run.cpu, CHANNEL + FLAGS, 0x300, 2)
    run.check_pass("forced zero with both locks and fault", 6, 86, (0, 0, 0, 0), [0])
    store(run.cpu, CHANNEL + FLAGS, 0, 2)
    store(run.cpu, GLOBAL_RECORD + FLAGS, 0, 2)
    store(run.cpu, FAULT_COUNT, 0)
    run.check_pass("re-entry", 7, 86, (86, 86, 86, 0), [86])
    run.check_pass("rise", 8, 93, (93, 93, 93, 0), [93])
    run.check_pass("manual after selection", 9, 86, (86, held, held, 0), [held], 180)
    run.check_pass("next pass sees lock", 10, 86, (180, 180, 180, 0), [180])
    run.writes.clear()
    run.cpu.reg_write(UC_ARM_REG_R5, 3)
    execute(run.cpu, 0xE0F208, 0xE0F224)
    execute(run.cpu, 0xE152A8, 0xE152D8)
    observed = (read(run.cpu, CHANNEL + CACHE), read(run.cpu, CHANNEL + GROUP),
                read(run.cpu, HISTORY, 4), read(run.cpu, REGISTER))
    if observed != (0, 0, 180, 0) or run.writes != [0]:
        raise AssertionError((observed, run.writes))
    print("clear bytes then reissue", observed, run.writes)


def check_history(image: bytes, hold: bool) -> None:
    """Distinguish the limiter's next-pass feedback from the held cache."""
    run = OutputPasses(image, hold)
    run.check_pass("seed low-duty limiter", 0, 48, (48, 48, 48, 0), [48])
    for second, native in ((1, 46), (2, 44)):
        emitted = 48 if hold else native
        run.check_pass("decline through limiter", second, 30,
                       (native, emitted, emitted, 0), [emitted])
    # Execute the independent stopped-mode dispatch with a different duty.
    store(run.cpu, CHANNEL + FLAGS, 0x2000, 2)
    store(run.cpu, CHANNEL + 0x64, 57)
    run.cpu.reg_write(UC_ARM_REG_R5, 3)
    run.writes.clear()
    execute(run.cpu, 0xE151F4, 0xE15244)
    if run.writes != [57] or read(run.cpu, HISTORY, 4) != 44:
        raise AssertionError(("alternate dispatch", run.writes))
    # Read the real per-channel reporting slice into a separate buffer.
    run.cpu.reg_write(UC_ARM_REG_R7, 0x28000)
    run.cpu.reg_write(UC_ARM_REG_R6, 3)
    execute(run.cpu, 0xE04458, 0xE0446C)
    reported = read(run.cpu, 0x28000 + 4 + 3)
    expected = 48 if hold else 44
    if reported != expected or read(run.cpu, CHANNEL + CACHE) != expected:
        raise AssertionError(("report after alternate dispatch", reported))
    print("alternate dispatch, cache report / register", reported, read(run.cpu, REGISTER))


def check_zone(image: bytes, hold: bool) -> None:
    """Use real sensor-to-channel association lookups with synthetic platform records."""
    run = OutputPasses(image, hold)
    cpu = run.cpu
    store(cpu, 0x11ED44 + 0x120, 2, 4)
    store(cpu, TABLE + 0x1F46, 8, 2)
    store(cpu, TABLE + 0x1F48, 1, 2)
    store(cpu, TABLE + 8 * 4, 0x24000, 4)
    store(cpu, 0x24002, 57, 2)
    store(cpu, CHANNEL + 0x72, 1)
    store(cpu, CHANNEL + 0x7C, 57, 2)
    store(cpu, CHANNEL + 0x7E, 1)
    run.check_pass("seed zone", 0, 93, (93, 93, 93, 0), [93])
    held = 93 if hold else 86
    run.check_pass("pending before zone", 1, 86, (86, held, held, 0), [held])
    store(cpu, 0x11B514 + 0x18, 1)
    run.check_pass("mapped OCSD blowout", 2, 86, (160, 160, 160, 0), [160])
    store(cpu, FAULT_COUNT, 1)
    store(cpu, 0x11B514 + 0x18, 0)
    run.check_pass("zone clears with fault active", 3, 86, (160, 160, 160, 0), [160])
    store(cpu, FAULT_COUNT, 0)
    run.check_pass("zone and sensor fault clear", 4, 86, (86, 86, 86, 0), [86])
    store(cpu, 0x11B514 + 0x18, 1)
    store(cpu, CHANNEL + 0x7C, 58, 2)
    run.check_pass("unassociated active zone", 5, 86, (86, 86, 86, 0), [86])


def check_early_exit(image: bytes, hold: bool) -> None:
    """Expose stale history when a disabled channel passes around the policy entirely."""
    run = OutputPasses(image, hold)
    held = 93 if hold else 86
    run.check_pass("seed early exit", 0, 93, (93, 93, 93, 0), [93])
    run.check_pass("pending before disable", 1, 86, (86, held, held, 0), [held])
    store(run.cpu, CHANNEL + 4, 16)
    run.writes.clear()
    execute(run.cpu, 0xE10004, 0xE10A28)
    if run.writes or read(run.cpu, CHANNEL + CACHE) != held or read(run.cpu, HISTORY, 4) != 86:
        raise AssertionError("disabled pass changed an output")
    store(run.cpu, CHANNEL + 4, 0)
    expected = 86 if hold else 84
    run.check_pass("reentry with no invalidation on skipped channel", 7, 84,
                   (84, expected, expected, 0), [expected])
    store(run.cpu, 0xC0A7C, 3, 4)
    run.check_pass("mode 3 non-auxiliary channel", 8, 84, (0, 0, 0, 0), [0])


def check_clock(image: bytes) -> None:
    """Force rollover between the native pair reads and check the retried result."""
    cpu = make_machine(image)
    counter = 0x1F10098
    cpu.mem_map(counter & ~0xFFF, 0x1000)
    store(cpu, counter, 0xFFFFFFF0, 4)
    store(cpu, counter + 4, 7, 4)
    samples = 0

    def advance(machine: Uc, address: int, size: int, data: object) -> None:
        """Move through a word carry on the second high-word read."""
        nonlocal samples
        samples += 1
        if samples == 1:
            store(machine, counter, 5, 4)
            store(machine, counter + 4, 8, 4)

    cpu.hook_add(UC_HOOK_CODE, advance, begin=0xE7787C, end=0xE7787C)
    cpu.reg_write(UC_ARM_REG_LR, 0x50000)
    execute(cpu, 0xE77854, 0x50000)
    observed = (cpu.reg_read(UC_ARM_REG_R0), cpu.reg_read(UC_ARM_REG_R1), samples)
    if observed != (5, 8, 2):
        raise AssertionError(observed)
    print("clock rollover, low/high/retry-loop reads", observed)


def main() -> None:
    """Run each multi-pass scenario against both stock and modeled selection."""
    image = Path(sys.argv[1]).read_bytes()
    for hold in (False, True):
        print("hold" if hold else "stock")
        check_retries(image, hold)
        check_modes(image, hold)
        check_history(image, hold)
        check_zone(image, hold)
        check_early_exit(image, hold)
    check_clock(image)


if __name__ == "__main__":
    main()
