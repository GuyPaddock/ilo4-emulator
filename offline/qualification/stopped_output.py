"""Check whether a stale command survives the stock stopped-mode clear and dispatch.

Both sides keep one emulated controller across an ordinary pass, an unsuccessful
write, and entry into mode 2. Only the preceding ordinary selection differs.
"""

import sys
from pathlib import Path

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1

from fault_reactions import make_reaction_fixture
from integration import CACHE, CHANNEL, FLAGS, GROUP, HISTORY, REGISTER, execute, read, store


def check_stopped_output(image: bytes, hold: bool, failure: bool, reissue: bool) -> None:
    """Compare stock stop behavior after an unissued ordinary command.

    Args:
        image: Digest-checked stock ELF.
        hold: Apply the existing optimistic model on ordinary selections.
        failure: Reject the descriptor at dispatch, or take a late native skip.
        reissue: Enable the platform condition for issuing the cleared cache.
    """
    run = make_reaction_fixture(image, hold)
    cpu = run.cpu
    run.check_pass("seed", 0, 93, (93, 93, 93, 0), [93])
    cache = 93 if hold else 86
    status = 8 if failure else 0
    if failure:
        store(cpu, CHANNEL + 0x33, 0)
    else:
        store(cpu, CHANNEL + FLAGS, 0x800, 2)
    run.check_pass("unissued", 1, 86, (86, cache, 93, status), [],
                   late_skip=not failure, expected_status=int(failure))
    # A usable descriptor and a distinct auxiliary command make both stop writes visible.
    store(cpu, CHANNEL + 0x33, 20)
    store(cpu, CHANNEL + 0x64, 57)
    store(cpu, CHANNEL + FLAGS, 0x2000, 2)
    store(cpu, 0xC0A7C, 2, 4)
    store(cpu, read(cpu, 0xE15320, 4), int(reissue), 4)
    cpu.mem_map(0x1F00000, 0x1000)
    run.writes.clear()
    observations: list[tuple[int, int]] = []
    scratch = read(cpu, 0xE0F44C, 4)
    cleared: list[bool] = []

    def observe_pass(machine: Uc, pc: int, size: int, data: object) -> None:
        """Observe the native scratch clear and cache reads after a synthetic wait."""
        if pc == 0xE15114:
            machine.reg_write(UC_ARM_REG_R0, 0)
            machine.reg_write(UC_ARM_REG_PC, pc + 4)
        elif pc == 0xE0F154:
            address = machine.reg_read(UC_ARM_REG_R0)
            if address != scratch or machine.reg_read(UC_ARM_REG_R1) != 5120:
                raise AssertionError("unexpected clear destination or length")
            if (machine.mem_read(scratch - 1, 1), machine.mem_read(scratch + 5120, 1)) != (before, after):
                raise AssertionError("scratch guards changed before the clear")
            machine.mem_write(scratch - 1, bytes([0xA5]) * 5122)
        elif pc == 0xE0F158:
            if machine.mem_read(scratch - 1, 5122) != b"\xa5" + bytes(5120) + b"\xa5":
                raise AssertionError("stopped worker did not clear exactly its scratch area")
            machine.mem_write(scratch - 1, before)
            machine.mem_write(scratch + 5120, after)
            cleared.append(True)
        elif machine.reg_read(UC_ARM_REG_R0) == CHANNEL:
            observations.append((pc, read(machine, CHANNEL + CACHE)))

    before = bytes(cpu.mem_read(scratch - 1, 1))
    after = bytes(cpu.mem_read(scratch + 5120, 1))
    for pc in (0xE15114, 0xE0F154, 0xE0F158, 0xE0F214, 0xE152B4):
        cpu.hook_add(UC_HOOK_CODE, observe_pass, begin=pc, end=pc)
    execute(cpu, 0xE150D0, 0xE152E8)
    expected_observations = [(0xE0F214, cache)]
    expected_writes = [57]
    if reissue:
        expected_observations.append((0xE152B4, 0))
        expected_writes.append(0)
    final = (read(cpu, CHANNEL + GROUP), read(cpu, CHANNEL + CACHE),
             read(cpu, HISTORY, 4), read(cpu, REGISTER), read(cpu, CHANNEL + 0x5A))
    if (cleared != [True] or observations != expected_observations or run.writes != expected_writes
            or final != (0, 0, 86, expected_writes[-1], status)):
        raise AssertionError((observations, run.writes, final))
    print(f"hold={hold} failure={failure} reissue={reissue} cache_before_clear={cache} "
          f"stop_writes={run.writes} group/cache/history/register/status={final}")


if __name__ == "__main__":
    reference = Path(sys.argv[1]).read_bytes()
    for held in (False, True):
        for failed in (False, True):
            for enabled in (False, True):
                check_stopped_output(reference, held, failed, enabled)
