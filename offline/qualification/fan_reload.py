"""Run the stock platform startup and reload transaction with a modeled counter binding."""

import struct

from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R5, UC_ARM_REG_R7

from fan_sleep import return_task_service, word
from initial_task_services import page_descriptor


def check_fan_reload(cpu: Uc, guest: Uc, buffers: dict[int, tuple[int, int]]) -> list[dict[str, int | str]]:
    """Verify native semaphore publication and reload ownership through the platform loader."""
    events: list[dict[str, int | str]] = []
    task = word(cpu, 0x203b5b4c)
    table = word(cpu, word(cpu, task + 0x78) + 0x3c)
    guest.emu_start(0x64408, 0, count=20000)
    slots = (0xc2eac, 0xc2e94, 0xc8a6c)
    for caller, slot in zip((0x64420, 0x64448, 0x64468), slots, strict=True):
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (1, 93)
        assert guest.reg_read(UC_ARM_REG_R2) == caller and word(guest, slot) == 0
        status, handle = return_task_service(cpu, guest, buffers, 93)
        assert status == 0 and word(guest, slot) == handle
        events.append(dict(event="reload semaphore allocated", caller=caller, slot=slot, handle=handle))
    assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (11, 7)
    status, base = return_task_service(cpu, guest, buffers, 7, 0x9b848)
    assert status == 0 and base == word(guest, 0xd63f4) == 0x18f000
    assert guest.reg_read(UC_ARM_REG_PC) == 0x9b848
    board = word(cpu, 0x203b5674)
    flags, _, lower, upper, name = struct.unpack("<5I", cpu.mem_read(board + 88 * 20, 20))
    assert bytes(cpu.mem_read(name, 8)) == b"MRC0000\0" and (flags, lower, upper) == (0x507, 0xc0000000, 0xc0000fff)
    local = 0x1f10000
    assert guest.reg_read(UC_ARM_REG_R2) == local + 0x98 and page_descriptor(cpu, 0xa000000 + local) == 0
    # Freeze a distinctive board-counter sample for the duration of this synchronous call.
    cpu.mem_write(lower + 0x98, struct.pack("<II", 123456, 5))
    offsets: list[int] = []

    def read_counter(machine: Uc, offset: int, size: int, data: object) -> int:
        """Expose only the two observed counter words from the board fixture."""
        assert offset in (0x98, 0x9c) and size == 4
        offsets.append(offset)
        return word(cpu, lower + offset)

    def reject_write(machine: Uc, offset: int, size: int, value: int, data: object) -> None:
        """Fail the control on any unexpected peripheral write."""
        raise AssertionError(f"Unexpected clock write at offset {offset:#x}")

    guest.mmio_map(local, 4096, read_counter, None, reject_write, None)
    guest.emu_start(0x9b848, 0x64484, count=2000)
    assert guest.reg_read(UC_ARM_REG_PC) == 0x64484 and offsets == [0x98, 0x9c]
    assert word(guest, 0xd894c) == 123456 and bytes(guest.mem_read(0x1503b8, 1)) == b"\x01"
    events.append(dict(event="platform ready with modeled clock binding", physical=lower, local=local,
                       low=123456, high=5, stored=word(guest, 0xd894c), platform_base=base))
    guest.emu_start(0x64484, 0, count=20000)
    for _ in range(3):
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (5, 152)
        status, _ = return_task_service(cpu, guest, buffers, 152)
        assert status == 12
        events.append(dict(event="reload service returned", target=5, operation=152, status=status))
    for slot, caller in zip((slots[0], slots[2], slots[1]), (0x695a4, 0x695d8, 0x69604), strict=True):
        handle = word(guest, slot)
        assert (guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)) == (handle, 153)
        assert guest.reg_read(UC_ARM_REG_R2) == caller
        record = table + (handle - 1) * 64
        assert word(cpu, record + 32) == 0
        status, _ = return_task_service(cpu, guest, buffers, 153, 0x6973c if slot == slots[1] else 0)
        assert status == 0 and word(cpu, record + 32) == task
        events.append(dict(event="reload lock acquired", slot=slot, handle=handle, owner=task))
    assert guest.reg_read(UC_ARM_REG_PC) == 0x6973c
    guest.emu_start(0x6973c, 0x17ac7c4, count=30000)
    assert guest.reg_read(UC_ARM_REG_PC) == 0x17ac7c4
    path = bytes(guest.mem_read(guest.reg_read(UC_ARM_REG_R5), 6))
    assert path == b"fan.z\0" and guest.reg_read(UC_ARM_REG_R7) == 0
    assert word(guest, 0x17ac7c4) == 0xe5972024  # ldr r2, [r7, #0x24]
    for slot in slots:
        assert word(cpu, table + (word(guest, slot) - 1) * 64 + 32) == task
    events.append(dict(event="platform loader reached library dependency", pc=0x17ac7c4, locks_owned=3,
                       path=path[:-1].decode("ascii"), dispatch_base=0, read_address=0x24))
    return events
