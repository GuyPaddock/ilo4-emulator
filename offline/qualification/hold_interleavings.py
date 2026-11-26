"""Run two proposed hold-state protocols against the same stock ARM worker slices.

The scheduler explicitly switches stacks. Tokens and hold state live in the
host model. The ARM code and synthetic register sink come from the stock fixture.
"""

import sys
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R5,
    UC_ARM_REG_R6, UC_ARM_REG_SP,
)

from fault_reactions import (
    BLOWOUT_ACTION, FIRST_ID, SECOND_ID, deliver_event, make_reaction_fixture,
)
from integration import (
    CACHE, CHANNEL, FLAGS, GLOBAL_RECORD, GROUP, HISTORY, REGISTER, FanHold,
    execute, read, set_manual_duty, store,
)


@dataclass(frozen=True)
class Schedule:
    """A worker switch and its expected effect on two successive fan-4 stores.

    Attributes:
        point: Instruction boundary or host selection phase for the switch.
        event: Fan failure, optionally followed by recovery, or manual lock/unlock.
        generation: First two expected PWM bytes with generation checks.
        clear: First two expected PWM bytes with direct invalidation.
    """

    point: str
    event: str
    generation: tuple[int, int]
    clear: tuple[int, int]


class HoldExperiment:
    """The output worker owns a prepared result until the native dispatch finishes.

    The generation variant tags both prepared and accepted state. The direct
    clear variant models a writer clearing shared history and an output worker
    completing its private copy. Notifications come from visits to the selected
    writer sites in the emulated firmware.
    """

    def __init__(self, image: bytes, strategy: str, bits: int,
                 observe_manual: bool) -> None:
        """Start a clean synthetic fan and a counter immediately before wrap.

        Args:
            image: Digest-checked stock reference ELF.
            strategy: Stock, generation or clear.
            bits: Reduced to one only for the deliberate full-cycle test.
            observe_manual: Also observe the two manual branch bodies in this fixture.
        """
        self.run = make_reaction_fixture(image, False)
        self.policy = FanHold(5.0)
        self.strategy = strategy
        self.mask = (1 << bits) - 1
        self.generation = self.mask
        self.accepted_generation = self.generation
        self.visits = 0
        sites = [0xE01520]
        if observe_manual:
            sites.extend((0xE19FEC, 0xE1A038))
        for site in sites:
            self.run.cpu.hook_add(UC_HOOK_CODE, self.observe_writer, begin=site, end=site)

    def observe_writer(self, cpu: Uc, address: int, size: int, data: object) -> None:
        """Publish a model notification when the scheduled writer visits a covered site."""
        self.visits += 1
        if self.strategy == "generation":
            self.generation = (self.generation + 1) & self.mask
        elif self.strategy == "clear":
            self.policy.channels.clear()

    def switch_worker(self, event: str) -> None:
        """Run the selected native writer on its own synthetic stack and resume PWM.

        Args:
            event: Fault pair, persistent fault entry, or a local manual-mode pair.
        """
        cpu = self.run.cpu
        context = cpu.context_save()
        cpu.reg_write(UC_ARM_REG_SP, 0x90000)
        if event == "manual":
            set_manual_duty(cpu, CHANNEL, 180)
            if read(cpu, CHANNEL + FLAGS, 2) != 0x100:
                raise AssertionError("manual entry")
            store(cpu, 0x90000 + 0x90, CHANNEL, 4)
            cpu.reg_write(UC_ARM_REG_R0, 0)
            execute(cpu, 0xE1A01C, 0xE1A044)
            if read(cpu, CHANNEL + FLAGS, 2) != 0:
                raise AssertionError("manual release")
        else:
            deliver_event(cpu, FIRST_ID, 1)
            if read(cpu, GLOBAL_RECORD + FLAGS, 2) != 0x1040:
                raise AssertionError("fault entry")
            if event == "pair":
                deliver_event(cpu, FIRST_ID, 0)
                if read(cpu, GLOBAL_RECORD + FLAGS, 2) != 0x1000:
                    raise AssertionError("fault release")
        cpu.context_restore(context)

    def pass_pwm(self, second: int, demand: int, point: str = "", event: str = "") -> int:
        """Execute one fan pass and observe its single register write.

        Args:
            second: Synthetic monotonic time in seconds.
            demand: Upstream group PWM byte.
            point: Where to interleave the other worker.
            event: Which writer to execute at that point.

        Returns:
            The raw value stored by the native backend for this descriptor.
        """
        cpu = self.run.cpu
        if point == "between":
            self.switch_worker(event)
        stamp = self.generation
        if self.accepted_generation != stamp:
            self.policy.channels.clear()
        self.run.blocks.clear()
        self.run.writes.clear()
        store(cpu, CHANNEL + GROUP, demand)
        cpu.reg_write(UC_ARM_REG_R6, 3)
        execute(cpu, 0xE10004, 0xE107EC)
        native = read(cpu, HISTORY, 4)
        prepared = deepcopy(self.policy)
        ordinary = 0xE0FD1C not in self.run.blocks  # only the tested blowout path
        duty = native
        if self.strategy != "stock":
            duty = prepared.update(4, second, native, normal=ordinary)
        if point == "before-check":
            self.switch_worker(event)
        if stamp != self.generation:
            duty = native
        cpu.reg_write(UC_ARM_REG_R5, duty)
        if point == "after-check":
            self.switch_worker(event)
        execute(cpu, 0xE107EC, 0xDFCD90)
        if point == "before-store":
            self.switch_worker(event)
        execute(cpu, 0xDFCD90, 0xE10940)
        if point == "before-complete":
            self.switch_worker(event)
        if stamp == self.generation:
            self.policy = prepared
            self.accepted_generation = stamp
        else:
            self.policy.channels.clear()
        if point == "after-complete":
            self.switch_worker(event)
        observed = (read(cpu, CHANNEL + GROUP), read(cpu, CHANNEL + CACHE),
                    read(cpu, REGISTER), self.run.writes, read(cpu, HISTORY, 4))
        if observed != (demand, duty, duty, [duty], native):
            raise AssertionError((point, observed))
        return duty


def check_schedule(image: bytes, schedule: Schedule, bits: int = 32,
                   observe_manual: bool = False) -> None:
    """Compare two hypothetical integrations with stock under an identical schedule.

    Args:
        image: Stock reference application ELF.
        schedule: Writer and timing for the third output pass.
        bits: Generation width of the test model.
        observe_manual: Simulate coverage of both successful manual operations.
    """
    for strategy in ("stock", "generation", "clear"):
        run = HoldExperiment(image, strategy, bits, observe_manual)
        seed = (run.pass_pwm(0, 93), run.pass_pwm(1, 86))
        if seed != (93, 86 if strategy == "stock" else 93):
            raise AssertionError((strategy, seed))
        first = run.pass_pwm(7, 84, schedule.point, schedule.event)
        second = run.pass_pwm(8, 82)
        third = run.pass_pwm(9, 185)
        starts_in_fault = schedule.event == "entry" and schedule.point == "between"
        expected = (160 if starts_in_fault else 84, 160 if schedule.event == "entry" else 82)
        if strategy == "generation":
            expected = schedule.generation
        elif strategy == "clear":
            expected = schedule.clear
        visits = {"pair": 2, "entry": 1, "manual": 2 if observe_manual else 0}[schedule.event]
        if (first, second, third, run.visits) != (*expected, 185, visits):
            raise AssertionError((schedule, strategy, first, second, third, run.visits))
        writer = "manual+" if observe_manual else schedule.event
        print(f"{bits:2} {writer:7} {schedule.point:15} {strategy:10} "
              f"{first:3} {second:3} {third:3} {run.visits}")


def check_incomplete_publication(image: bytes) -> None:
    """A writer can publish its generation before native blowout becomes visible.

    Args:
        image: Stock reference application ELF.
    """
    run = HoldExperiment(image, "generation", 32, False)
    run.pass_pwm(0, 93)
    run.pass_pwm(1, 86)
    cpu = run.run.cpu
    output_context = cpu.context_save()
    cpu.reg_write(UC_ARM_REG_SP, 0x90000)
    cpu.reg_write(UC_ARM_REG_R0, SECOND_ID)
    cpu.reg_write(UC_ARM_REG_R1, BLOWOUT_ACTION)
    cpu.reg_write(UC_ARM_REG_R2, 1)
    cpu.reg_write(UC_ARM_REG_LR, 0x50000)
    execute(cpu, 0xE01520, 0xE01B48)
    reaction_context = cpu.context_save()
    cpu.context_restore(output_context)
    during = (run.generation, read(cpu, GLOBAL_RECORD + FLAGS, 2), run.pass_pwm(7, 84))
    output_context = cpu.context_save()
    cpu.context_restore(reaction_context)
    execute(cpu, 0xE01B48, 0x50000)
    cpu.context_restore(output_context)
    after = (run.generation, read(cpu, GLOBAL_RECORD + FLAGS, 2), run.pass_pwm(8, 82))
    if (during, after, run.visits) != ((0, 0x1000, 84), (0, 0x1040, 160), 1):
        raise AssertionError((during, after, run.visits))
    print(f"split writer (generation, flags, register): during={during} after={after}")


def check_direct_mode_requests(image: bytes) -> None:
    """Two mode requests can change live mode without ever visiting the mailbox consumer.

    Args:
        image: Stock reference application ELF.
    """
    run = make_reaction_fixture(image, False)
    cpu = run.cpu
    for request, expected in ((4, 4), (6, 3)):
        cpu.reg_write(UC_ARM_REG_R0, request)
        cpu.reg_write(UC_ARM_REG_LR, 0x50000)
        run.blocks.clear()
        execute(cpu, 0xE14DBC, 0x50000)
        observed = (read(cpu, 0xC0A7C, 4), read(cpu, 0xF431B), 0xE14CD4 in run.blocks)
        if observed != (expected, 0, False):
            raise AssertionError((request, observed))
        print(f"mode request={request} (mode, mailbox, consumer visited)={observed}")


def main() -> None:
    """Check paired events, in-flight completion, a missed writer and counter alias."""
    image = Path(sys.argv[1]).read_bytes()
    print("bits writer  switch          policy     pwm7 pwm8 pwm9 writer_visits")
    for schedule in (
        Schedule("between", "pair", (84, 84), (84, 84)),
        Schedule("before-check", "pair", (84, 82), (86, 86)),
        Schedule("after-check", "pair", (86, 82), (86, 86)),
        Schedule("before-store", "pair", (86, 82), (86, 86)),
        Schedule("before-complete", "pair", (86, 82), (86, 86)),
        Schedule("after-complete", "pair", (86, 82), (86, 82)),
        Schedule("between", "entry", (160, 160), (160, 160)),
        Schedule("before-check", "entry", (84, 160), (86, 160)),
        Schedule("before-store", "entry", (86, 160), (86, 160)),
        Schedule("between", "manual", (86, 86), (86, 86)),
    ):
        check_schedule(image, schedule)
    check_schedule(image, Schedule("between", "manual", (84, 84), (84, 84)),
                   observe_manual=True)
    check_schedule(image, Schedule("between", "pair", (86, 86), (84, 84)), bits=1)
    check_incomplete_publication(image)
    check_direct_mode_requests(image)


if __name__ == "__main__":
    main()
