"""Exercise the stock reaction-count, global blowout and fan-output paths offline."""

import sys
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
    UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R8, UC_ARM_REG_R10, UC_ARM_REG_SP,
)

from integration import (
    CACHE, CHANNEL, FLAGS, GLOBAL_RECORD, REGISTER, TABLE, OutputPasses, execute,
    read, store,
)


BLOWOUT_ACTION = 8
BLOWOUT_FLAG = 64
FIRST_ID = 0x101
SECOND_ID = 0x102


def provide_services(cpu: Uc, address: int, size: int, data: object) -> None:
    """Supply scratch initialization, a failed option lookup and silent logging."""
    if address in (0xE015A8, 0xE01790):
        if cpu.reg_read(UC_ARM_REG_R1) != 4:
            raise AssertionError("unexpected scratch size")
        cpu.mem_write(cpu.reg_read(UC_ARM_REG_R0), bytes(16))
    elif address == 0xE01568:
        cpu.reg_write(UC_ARM_REG_R0, 1)
    elif address != 0xE771D0:
        raise AssertionError(address)
    if address == 0xE771D0:
        cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))
    else:
        cpu.reg_write(UC_ARM_REG_PC, address + 4)


def make_reaction_fixture(image: bytes, hold: bool) -> OutputPasses:
    """Provide synthetic records for a fan event and an independent fault source."""
    run = OutputPasses(image, hold)
    cpu = run.cpu
    for address in (0xE01568, 0xE015A8, 0xE01790, 0xE771D0):
        cpu.hook_add(UC_HOOK_CODE, provide_services, begin=address, end=address)
    # One synthetic entry in each of the routine's two source-record families.
    for group, index, record, identity in (
        (0x1F52, 8, 0x24000, FIRST_ID), (0x1F5A, 9, 0x25000, SECOND_ID)
    ):
        store(cpu, TABLE + group, index, 2)
        store(cpu, TABLE + group + 2, 1, 2)
        store(cpu, TABLE + 4 * index, record, 4)
        store(cpu, record + 2, identity, 2)
    store(cpu, read(cpu, 0xE017F8, 4), 1)
    store(cpu, read(cpu, 0xE01804, 4), BLOWOUT_ACTION, 4)
    store(cpu, GLOBAL_RECORD + FLAGS, 0x1000, 2)
    store(cpu, GLOBAL_RECORD + 0x62, 0)
    store(cpu, 0x24000 + 0x7A, BLOWOUT_ACTION, 2)
    return run


def deliver_event(cpu: Uc, source: int, active: int) -> None:
    """Execute the native fan-event tail or the other source's reaction input."""
    context = cpu.context_save()
    if source == FIRST_ID:
        cpu.reg_write(UC_ARM_REG_R5, read(cpu, 0xE01808, 4))
        cpu.reg_write(UC_ARM_REG_R6, 0x24000)
        cpu.reg_write(UC_ARM_REG_R8, active)
        stack = cpu.reg_read(UC_ARM_REG_SP)
        store(cpu, stack + 10, source, 2)
        store(cpu, stack + 16, 1, 4)
        execute(cpu, 0xDF4740 if active else 0xDF47E4, 0xDF496C)
    else:
        cpu.reg_write(UC_ARM_REG_R0, source)
        cpu.reg_write(UC_ARM_REG_R1, BLOWOUT_ACTION)
        cpu.reg_write(UC_ARM_REG_R2, active)
        cpu.reg_write(UC_ARM_REG_LR, 0x50000)
        execute(cpu, 0xE01520, 0x50000)
    cpu.context_restore(context)


def check_reactions(image: bytes, hold: bool) -> None:
    """Track repeated assertions by one source and overlapping assertions by two."""
    run = make_reaction_fixture(image, hold)
    cpu = run.cpu
    writes: list[int] = []

    def record_flag(machine: Uc, access: int, address: int, size: int,
                    value: int, data: object) -> None:
        """Count even a redundant low-byte store to the global flag."""
        writes.append(value)

    cpu.hook_add(UC_HOOK_MEM_WRITE, record_flag, begin=GLOBAL_RECORD + FLAGS,
                 end=GLOBAL_RECORD + FLAGS)
    run.check_pass("baseline", 0, 93, (93, 93, 93, 0), [93])
    emitted = 93 if hold else 86
    run.check_pass("pending", 1, 86, (86, emitted, emitted, 0), [emitted])
    first_count = read(cpu, 0xE01808, 4) + 28 + 3
    second_count = read(cpu, 0xE0180C, 4) + 8 + 3
    events = (
        (FIRST_ID, 1, 1, 0, [64]),
        (FIRST_ID, 1, 2, 0, []),
        (SECOND_ID, 1, 2, 1, []),
        (FIRST_ID, 0, 1, 1, []),
        (FIRST_ID, 0, 0, 1, []),
        (SECOND_ID, 0, 0, 0, [0]),
    )
    for second, (source, active, first, other, expected_writes) in enumerate(events, 2):
        writes.clear()
        deliver_event(cpu, source, active)
        counts = (read(cpu, first_count), read(cpu, second_count))
        flags = read(cpu, GLOBAL_RECORD + FLAGS, 2)
        expected_flags = 0x1000 | (BLOWOUT_FLAG if first or other else 0)
        if (counts, flags, writes) != ((first, other), expected_flags, expected_writes):
            raise AssertionError((source, counts, flags, writes))
        print(f"source={source:#x} active={active} counts={counts} flags={flags:#x} writes={writes}")
        duty = 160 if first or other else 86
        run.check_pass("fan 4", second, 86, (duty, duty, duty, 0), [duty])


def check_reload_guard(image: bytes, hold: bool) -> None:
    """A platform blowout must survive the final release of an event-owned count."""
    run = make_reaction_fixture(image, hold)
    cpu = run.cpu
    store(cpu, GLOBAL_RECORD + FLAGS, 0x1040, 2)
    context = cpu.context_save()
    cpu.reg_write(UC_ARM_REG_R0, GLOBAL_RECORD)
    cpu.reg_write(UC_ARM_REG_R6, read(cpu, 0xE45820, 4))
    execute(cpu, 0xE457C4, 0xE457DC)
    cpu.context_restore(context)
    guard = read(cpu, read(cpu, 0xE01C8C, 4))
    if guard != 1:
        raise AssertionError(("reload guard", guard))
    for second, active in enumerate((1, 0)):
        deliver_event(cpu, FIRST_ID, active)
        count = read(cpu, read(cpu, 0xE01808, 4) + 31)
        flags = read(cpu, GLOBAL_RECORD + FLAGS, 2)
        if (count, flags) != (active, 0x1040):
            raise AssertionError((count, flags))
        run.check_pass("reload guard", second, 86, (160, 160, 160, 0), [160])
    print("final event count zero, platform blowout remains active")


def check_between_passes(image: bytes, hold: bool) -> None:
    """Detect reuse of a pending decrease across an unobserved exception."""
    run = make_reaction_fixture(image, hold)
    run.check_pass("seed", 0, 93, (93, 93, 93, 0), [93])
    duty = 93 if hold else 86
    run.check_pass("pending before event", 1, 86, (86, duty, duty, 0), [duty])
    for active, flags in ((1, 0x1040), (0, 0x1000)):
        deliver_event(run.cpu, FIRST_ID, active)
        if read(run.cpu, GLOBAL_RECORD + FLAGS, 2) != flags:
            raise AssertionError(("between-pass flags", active))
    duty = 86 if hold else 84
    run.check_pass("after both event edges", 7, 84, (84, duty, duty, 0), [duty])
    run.check_pass("next request rises", 8, 105, (105, 105, 105, 0), [105])


def check_report_source(image: bytes) -> None:
    """Follow the channel-ID cache lookup through to the service reply byte."""
    run = make_reaction_fixture(image, False)
    cpu = run.cpu
    sensor = 0x24000
    state = read(cpu, 0xDF4CB4, 4)
    reply = 0x28000
    store(cpu, CHANNEL + 2, 39, 2)
    store(cpu, CHANNEL + CACHE, 93)
    store(cpu, REGISTER, 57)
    for identifier, mode, expected in ((39, 1, 93), (40, 1, 42), (39, 2, 0)):
        store(cpu, sensor + 0x84, identifier, 2)
        store(cpu, state + 2, mode)
        cpu.reg_write(UC_ARM_REG_R5, sensor)
        cpu.reg_write(UC_ARM_REG_R6, state)
        cpu.reg_write(UC_ARM_REG_R10, 42)
        execute(cpu, 0xDF4BE4, 0xDF4C70 if mode != 2 else 0xDF4C68)
        cpu.reg_write(UC_ARM_REG_R6, 0)
        cpu.reg_write(UC_ARM_REG_R5, reply)
        execute(cpu, 0xDFF920, 0xDFF930)
        observed = (read(cpu, sensor + 0x80, 2), read(cpu, state + 8, 4),
                    read(cpu, reply), read(cpu, REGISTER))
        if observed != (42, expected, expected, 57):
            raise AssertionError((identifier, mode, observed))
        print(f"report id={identifier} mode={mode} sample/state/reply/register={observed}")


def main() -> None:
    """Run the same event sequence through stock output and the shadow hold."""
    image = Path(sys.argv[1]).read_bytes()
    for hold in (False, True):
        print("hold" if hold else "stock")
        check_reactions(image, hold)
        check_reload_guard(image, hold)
        check_between_passes(image, hold)
    check_report_source(image)


if __name__ == "__main__":
    main()
