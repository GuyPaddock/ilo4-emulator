"""Compare native fan actions under identical, explicitly scheduled worker switches.

Publication and policy decisions are host-side models. All channel history,
command-cache and register stores under observation execute original ARM code.
"""

import sys
from copy import deepcopy
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_SP

from hold_interleavings import HoldExperiment
from integration import (
    CACHE, CHANNEL, FLAGS, GROUP, HISTORY, REGISTER, FanHold, execute, read,
    set_manual_duty, store,
)


@dataclass
class WriterSlot:
    """An idealized single-owner publication slot, initially idle.

    Attributes:
        sequence: Even at rest, odd throughout an outer mutation.
        depth: Private nesting depth of this writer, with serialized entry and exit.
    """

    sequence: int = 0
    depth: int = 0

    def enter(self) -> None:
        """Publish busy before this owner's first native mutation."""
        if self.depth == 0:
            self.sequence += 1
        self.depth += 1

    def leave(self) -> None:
        """Publish quiescence only when this owner finishes its last mutation."""
        if self.depth == 0:
            raise ValueError("unbalanced writer exit")
        self.depth -= 1
        if self.depth == 0:
            self.sequence += 1


def snapshot(slots: tuple[WriterSlot, ...]) -> tuple[int, ...] | None:
    """Collect the modeled writer sequences once, declining an active writer."""
    values = tuple(slot.sequence for slot in slots)
    return None if any(value & 1 for value in values) else values


def check_overlapping_writers() -> None:
    """Every legal two-owner ordering stays busy until the final writer exits."""
    checked = 0
    for order in permutations(("A+", "A-", "B+", "B-")):
        if any(order.index(name + "+") > order.index(name + "-") for name in "AB"):
            continue
        slots = (WriterSlot(), WriterSlot())
        owners: set[str] = set()
        for name, edge in order:
            slot = slots["AB".index(name)]
            if edge == "+":
                owners.add(name)
                slot.enter()
            else:
                owners.remove(name)
                slot.leave()
            if (snapshot(slots) is None) != bool(owners):
                raise AssertionError(order)
        if snapshot(slots) != (2, 2):
            raise AssertionError(order)
        checked += 1
    slot = WriterSlot()
    slot.enter()
    slot.enter()
    slot.leave()
    if snapshot((slot,)) is not None:
        raise AssertionError("nested writer still active")
    slot.leave()
    if snapshot((slot,)) != (2,) or checked != 6:
        raise AssertionError("outermost exit")
    print("publication: six two-writer orderings and nested same-owner mutation passed")


@dataclass(frozen=True)
class Action:
    """Observations for one scheduled native pass and the subsequent policy probe."""

    history: int
    cache: int
    writes: tuple[int, ...]
    status: int
    result: int
    next_ordinary: int
    report_before_exit: int | None


def run_pass(image: bytes, event: str, point: int, strategy: str) -> Action:
    """Execute a matched pass with a writer on a chosen side of a stock observation.

    Args:
        image: Digest-checked reference ELF.
        event: Fault, manual lock, late skip, or uncertainty injected by the fixture.
        point: Native PC before whose instruction to interrupt, or zero for no switch.
        strategy: Stock, conservative (ownership unknown), or optimistic (assumed).

    Returns:
        Native history, cache, register stores, access status/result, and an isolated
        first ordinary selection at second 8 with request 82.
    """
    fixture = HoldExperiment(image, "stock", 32, False)
    cpu = fixture.run.cpu
    policy = FanHold(5.0)
    policy.update(4, 0, 93)
    policy.update(4, 1, 86)
    # Both machines start from the same observable bytes to isolate this pass.
    store(cpu, CHANNEL + GROUP, 84)
    store(cpu, HISTORY, 86, 4)
    store(cpu, CHANNEL + CACHE, 93)
    store(cpu, REGISTER, 93)
    if event == "skip":
        store(cpu, CHANNEL + FLAGS, 0x800, 2)
    if event == "error":
        store(cpu, CHANNEL + 0x33, 0)
    slot = WriterSlot()
    history_stamp = snapshot((slot,))
    if event == "busy":
        slot.enter()
    if event == "between":
        slot.enter()
        fixture.switch_worker("pair")
        slot.leave()
    start = snapshot((slot,))
    cpu.reg_write(UC_ARM_REG_R6, 3)
    result_slot = cpu.reg_read(UC_ARM_REG_SP) + 16
    store(cpu, result_slot, 0xBAD, 4)

    def run_writer() -> None:
        """Bracket the native fault or manual writer, or the synthetic mode change."""
        slot.enter()
        if event == "manual":
            set_manual_duty(cpu, CHANNEL, 77)
        elif event == "skip":
            store(cpu, 0xC0A7C, 0, 4)
        elif event == "late-error":
            store(cpu, CHANNEL + 0x33, 0)
        else:
            fixture.switch_worker(event)
        slot.leave()

    pc = 0xE10004
    split = 0xE107EC
    tail_points = (split, 0xE108AC, 0xE10908, 0xDFCD90)
    if point and point not in tail_points:
        execute(cpu, pc, point)
        run_writer()
        pc = point
    execute(cpu, pc, split)
    native = read(cpu, HISTORY, 4)
    exceptional = bool(fixture.run.blocks.intersection({0xE0FD1C, 0xE10560, 0xE105F4, 0xE10670}))
    descriptor = (read(cpu, CHANNEL + 0x32), read(cpu, CHANNEL + 0x33))
    eligible = (strategy == "optimistic" and not exceptional and start is not None
                and start == history_stamp == snapshot((slot,)) and descriptor == (12, 20))
    prepared = deepcopy(policy)
    if strategy != "stock":
        selected = prepared.update(4, 7, native, normal=eligible)
        cpu.reg_write(UC_ARM_REG_R5, selected)
    pc = split
    report_before_exit = None
    if point in tail_points:
        if point != split:
            execute(cpu, pc, point)
        run_writer()
        if event in ("skip", "late-error"):
            context = cpu.context_save()
            cpu.reg_write(UC_ARM_REG_SP, 0xA0000)
            cpu.reg_write(UC_ARM_REG_R7, 0x28000)
            cpu.reg_write(UC_ARM_REG_R6, 3)
            execute(cpu, 0xE04440, 0xE0446C)
            report_before_exit = read(cpu, 0x28000 + 4 + 3)
            cpu.context_restore(context)
        pc = point
    execute(cpu, pc, 0xE10940)
    writes = tuple(fixture.run.writes)
    result = read(cpu, result_slot, 4)
    if not eligible or snapshot((slot,)) != start or not writes or result:
        prepared.channels.clear()
    if writes and read(cpu, REGISTER) != writes[-1]:
        raise AssertionError("register did not retain issued byte")
    if not writes and read(cpu, REGISTER) != 93:
        raise AssertionError("register changed without dispatch")
    next_ordinary = 82 if strategy == "stock" else prepared.update(4, 8, 82)
    return Action(native, read(cpu, CHANNEL + CACHE), writes,
                  read(cpu, CHANNEL + 0x5A), result, next_ordinary, report_before_exit)


def check_differential(image: bytes) -> None:
    """Compare safe fallback and optimistic validation against the original ARM result."""
    print("event pc stock(history,cache,writes,status,result) optimistic(cache,writes,next)")
    for event, point, native, optimistic_cache in (
        ("ordinary", 0, 84, 86),
        ("busy", 0, 84, 84),
        ("between", 0, 84, 84),
        ("entry", 0xE0FEB8, 160, 160),
        ("entry", 0xE0FEBC, 84, 84),
        ("manual", 0xE104E4, 77, 77),
        ("manual", 0xE104E8, 84, 84),
        ("pair", 0xE107DC, 84, 84),
        ("pair", 0xE107EC, 84, 86),
        ("entry", 0xDFCD90, 84, 86),
        ("skip", 0xE108AC, 84, 86),
        ("error", 0, 84, 84),
        ("late-error", 0xE10908, 84, 86),
    ):
        stock, conservative, optimistic = (
            run_pass(image, event, point, strategy)
            for strategy in ("stock", "conservative", "optimistic")
        )
        writes = () if event in ("error", "late-error", "skip") else (native,)
        result = {"error": 1, "late-error": 1, "skip": 0xBAD}.get(event, 0)
        status = 8 if result == 1 else 0
        sampled = event in ("skip", "late-error")
        reference = Action(native, native, writes, status, result, 82, native if sampled else None)
        if stock != reference or conservative != stock:
            raise AssertionError((event, point, stock, conservative))
        issued = (optimistic_cache,) if writes else ()
        next_request = 86 if event == "ordinary" else 82
        expected = Action(native, optimistic_cache, issued, status, result, next_request,
                          optimistic_cache if sampled else None)
        if optimistic != expected:
            raise AssertionError((event, point, optimistic))
        print(f"{event:8} {point:#08x} {(native, native, writes, status, result)} "
              f"{(optimistic_cache, issued, next_request)}")
        if sampled:
            print(f"  concurrent report stock/fallback/optimistic: "
                  f"{stock.report_before_exit}/{conservative.report_before_exit}/"
                  f"{optimistic.report_before_exit}")


def check_earlier_selection(image: bytes) -> None:
    """An earlier ordinary value can overrule native fault arbitration or change feedback."""
    for boundary, inserted, expected in (
        (0xE10058, 180, 180), (0xE107DC, 180, 180), (0xE107EC, 180, 160),
    ):
        fixture = HoldExperiment(image, "stock", 32, False)
        fixture.switch_worker("entry")
        cpu = fixture.run.cpu
        store(cpu, CHANNEL + GROUP, 84)
        cpu.reg_write(UC_ARM_REG_R6, 3)
        execute(cpu, 0xE10004, boundary)
        cpu.reg_write(UC_ARM_REG_R5, inserted)
        execute(cpu, boundary, 0xE10940)
        observed = (read(cpu, CHANNEL + GROUP), read(cpu, HISTORY, 4),
                    read(cpu, CHANNEL + CACHE), tuple(fixture.run.writes))
        if observed != (84, expected, 180, (180,)):
            raise AssertionError((boundary, observed))
        print(f"unguarded substitution {boundary:#x}: group/history/cache/writes={observed}")
    policy = FanHold(5.0)
    rebound = tuple(policy.update(4, t, n) for t, n in enumerate((93, 86, 90)))
    if rebound != (93, 93, 93):
        raise AssertionError(rebound)
    print(f"partial rebound: native=(93, 86, 90) existing hold={rebound}")


def main() -> None:
    """Run the bounded publication checks and the differential ARM experiments."""
    image = Path(sys.argv[1]).read_bytes()
    check_overlapping_writers()
    check_differential(image)
    check_earlier_selection(image)


if __name__ == "__main__":
    main()
