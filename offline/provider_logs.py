"""Observe svcsILO log startup. Never supply a file descriptor or a service result."""

from dataclasses import dataclass
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP


@dataclass(frozen=True)
class LogOpen:
    path: bytes
    entry: int
    error: int
    seek: int
    size: int
    index: int

    @property
    def call(self):
        return self.entry + 32

    @property
    def record(self):
        return 0x5E578 + 28 * self.index


LOGS = (
    LogOpen(b"i:/vol0/logs/iml.log\0", 0x16150, 0x161AC, 0x161DC, 16384, 0),
    LogOpen(b"i:/vol0/logs/gel.log\0", 0x16230, 0x16294, 0x162C0, 16384, 1),
    LogOpen(b"i:/vol0/logs/ers.log\0", 0x16314, 0x16374, 0x163A4, 4096, 2),
)
PATHS = tuple(item.path for item in LOGS)
ARGUMENTS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)


def observe_log_opens(guest, prefix, task, events):
    def observe(machine, pc, size, item):
        assert size == 4
        r0, r1, r2, r3 = (machine.reg_read(reg) for reg in ARGUMENTS)
        row = dict(task=task, pc=pc, index=item.index, sp=machine.reg_read(UC_ARM_REG_SP))
        if pc == item.call:
            assert (r1, r2) == (0x202, 0x1FF)
            assert machine.mem_read(prefix + r0, len(item.path)) == item.path
            events.append(dict(event="log open arguments", **row, path=item.path[:-1].decode(),
                               pointer=r0, flags=r1, mode=r2))
        elif pc == item.call + 4:
            events.append(dict(event="log open result", **row, result=r0))
        else:
            raw = machine.mem_read(prefix + item.record, 28)
            index, saved, extent = struct.unpack_from("<IIH", raw)
            assert (index, saved, extent) == (item.index, r0, item.size)
            assert raw[25:28] == b"\x01\0\0"
            if pc == item.seek:
                assert r0 < 1 << 31 and (r1, r2, r3) == (extent - 1, 0, 0)
            else:
                assert pc == item.error and r0 >= 1 << 31
            events.append(dict(event="log open branch", **row, record=item.record,
                               saved=saved, extent=extent, branch="seek" if pc == item.seek else "error"))

    for item in LOGS:
        for pc in (item.call, item.call + 4, item.error, item.seek):
            guest.hook_add(UC_HOOK_CODE, observe, item, begin=pc, end=pc)
