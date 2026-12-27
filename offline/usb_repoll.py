"""Bound three modeled peripheral reads after the timed fan retry."""

from unicorn import UC_MEM_READ_UNMAPPED
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from provider_rtc import RTC_SAMPLE
from retry_lookup import word

USB = 0x234B9000
MEDIA = 0x227D6000


def attach(cpu, guest, task, prefix, address, access, size, control, events):
    """Expose one read per mapping. Keep device samples distinct from kernel results."""
    local = address - prefix
    pc = guest.reg_read(UC_ARM_REG_PC)
    if task == MEDIA:
        assert (local, pc, size) == (0x1F10304, 0x1B9A4, 1)
        physical, sample = 0xC0000304, 2
    elif task == USB and local == 0x1F13014:
        assert pc == 0x1D3C8 and size == 4 and control.value == 0x800
        physical, sample = 0xC0010014, control.value
    else:
        assert (task, local, pc, size) == (USB, 0x1F02070, 0x3803C, 4)
        physical, sample = 0x80200070, RTC_SAMPLE
    page = address & ~4095
    descriptor = (physical & ~4095) | 0xFF2
    assert access == UC_MEM_READ_UNMAPPED and page_descriptor(cpu, page) == descriptor
    consumed = False

    def read(machine, offset, width, data):
        nonlocal consumed
        assert not consumed and word(cpu, 0x203B5B4C) == task
        assert page_descriptor(cpu, page) == descriptor and machine.reg_read(UC_ARM_REG_PC) == pc
        assert offset == physical % 4096 and page + offset == address and width == size
        consumed = True
        events.append(dict(event="modeled peripheral resample", task=task, pc=pc, local=local,
                           physical=physical, width=width, sample=sample))
        return sample

    def reject(*args):
        raise AssertionError("unexpected peripheral store on resample")

    guest.mmio_map(page, 4096, read, None, reject, None)
