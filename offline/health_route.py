"""Observe HEALTH's platform gate and its caller stack at a real iLOService wait."""

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R11, UC_ARM_REG_SP
from initial_task_services import page_descriptor
from retry_lookup import word


def observe_route(guest, task, prefix):
    def record(cpu, pc, width, _):
        print("HEALTH_ROUTE", hex(task), hex(pc), hex(cpu.reg_read(UC_ARM_REG_R0)),
              hex(cpu.reg_read(UC_ARM_REG_SP)), flush=True)

        if pc == 0x7faa4:
            payload = cpu.reg_read(UC_ARM_REG_R1)
            assert cpu.reg_read(UC_ARM_REG_R0) == 0x7f930 and cpu.reg_read(UC_ARM_REG_R2) == 268
            assert payload == cpu.reg_read(UC_ARM_REG_SP) + 272
            print("HEALTH_SERVICE_ARGUMENTS", hex(task), hex(payload),
                  *(int.from_bytes(cpu.mem_read(prefix + payload + offset, 4), "little")
                    for offset in (0, 4)), flush=True)

    for address in (0x7faa4, 0x15444, 0x15480, 0x15484, 0x1548c, 0x15570, 0x15574, 0x15578, 0x1557c, 0x15580, 0x64460, 0x155ec,
                    0x155f0, 0x15798, 0x1579c, 0x157a8, 0x3efac, 0x3f010, 0x3f018):
        guest.hook_add(UC_HOOK_CODE, record, begin=address, end=address)


def stack_words(cpu, task, prefix, fp):
    """Walk saved APCS frames only within this task's stack, using translated words."""
    lower, upper = word(cpu, task + 0x1ec), word(cpu, task + 0x1f0)
    frames = []
    while lower + 12 <= fp <= upper - 4 and len(frames) < 24:
        assert fp % 4 == 0
        record = []
        for offset in (-12, -8, -4, 0):
            address = prefix + fp + offset
            pte = page_descriptor(cpu, address & ~4095)
            assert pte & 4095 == 0xffe, (hex(address), hex(pte))
            record.append(word(cpu, (pte & ~4095) + address % 4096))
        parent, sp, lr, saved_pc = record
        frames.append((fp, sp, lr, saved_pc))
        if not parent:
            break
        assert parent > fp
        fp = parent
    return frames


def record_lookup(cpu, guest, task, prefix):
    frames = stack_words(cpu, task, prefix, guest.reg_read(UC_ARM_REG_R11))
    print("HEALTH_LOOKUP_FRAMES", hex(task), *(hex(row[2]) for row in frames), flush=True)
