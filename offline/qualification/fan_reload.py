"""Run the stock platform startup and reload transaction with a modeled counter binding."""

import struct

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R7, UC_ARM_REG_SP

from child_association import enter_task_supervisor
from fan_sleep import return_task_service, word
from initial_task_services import page_descriptor, publish_current_request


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


def check_path_registration(cpu: Uc, guest: Uc, buffers: dict[int, tuple[int, int]], has_broker: bool) -> list[dict[str, int | str]]:
    """Check how HEALTH initializes pathname dispatch with and without the root endpoint binding."""
    relative_slot, absolute_slot = 0x17d8adc, 0x17d8ae8
    assert word(guest, 0x17d8298) == 0xbcdd8
    assert word(guest, relative_slot) == word(guest, absolute_slot) == 0
    guest.emu_start(0x76cb0, 0x76cb8, count=1000)
    assert guest.reg_read(UC_ARM_REG_PC) == 0x76cb8
    fallback = word(guest, relative_slot)
    assert fallback == word(guest, absolute_slot) == 0x17d400c
    guest.emu_start(0x76cb8, 0, count=100000)
    obj, op = guest.reg_read(UC_ARM_REG_R0), guest.reg_read(UC_ARM_REG_R1)
    assert (obj, op) == (5, 152)
    directory = word(guest, 0x17d8ae0)
    provider = word(guest, relative_slot)
    assert directory == 0xbcf08 and provider == word(guest, absolute_slot)
    assert provider == word(guest, word(guest, directory)) == 0xc2d5c
    request = guest.reg_read(UC_ARM_REG_R3)
    kind, source, size, progress = struct.unpack("<4I", guest.mem_read(request, 16))
    assert (kind, size, progress) == (65, 57, 0)
    # Retain the service name only. The broker envelope also contains a credential field.
    command, service, _ = bytes(guest.mem_read(source, size)).split(b" ", 2)
    assert (command, service) == (b"procure", b"name=PJFSClientConnection")
    task = word(cpu, 0x203b5b4c)
    namespace = word(cpu, task + 0x78)
    handle_table = word(cpu, namespace + 0x3c)
    record = handle_table + (obj - 1) * 64
    events = [dict(event="pathname fallback installed", relative=fallback, absolute=fallback),
              dict(event="provider initializing", directory=directory, relative=provider, absolute=provider,
                   preferred=word(guest, 0x17d8298))]
    if has_broker:
        peer, endpoint = struct.unpack("<II", cpu.mem_read(0x203b33a0, 8))
        assert word(cpu, record + 32) == endpoint and word(cpu, record) == (obj << 6) | 1
        assert word(cpu, peer + 12) == 0 and word(cpu, task + 0x158) == 0
        request_record = word(cpu, task + 0x118)
        assert request_record != 0
        publish_current_request(cpu, task)
        owner, _, _, _, _ = enter_task_supervisor(cpu, guest)
        assert owner == task
        cpu.emu_start(0x20001008, 0x200b0a00, count=20000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b0a00
        assert word(cpu, peer + 12) == request_record and word(cpu, task + 0x118) == 0
        assert word(cpu, task + 0x158) == 21
        events.append(dict(event="provider broker request queued", service="PJFSClientConnection", operation=op,
                           handle=obj, target=endpoint, peer=peer, request=request_record, owner=task, owner_state=21))
        selected = word(cpu, word(cpu, 0x203b5b48))
        entry = word(cpu, selected + 28)
        assert entry == 0x2009d6e0 and word(cpu, selected + 0xac) == 255

        def stop_root(machine: Uc, address: int, size: int, data: object) -> None:
            """Stop before root repeats initialization after the explicit HEALTH selection."""
            machine.emu_stop()

        hook = cpu.hook_add(UC_HOOK_CODE, stop_root, begin=entry, end=entry)
        try:
            cpu.emu_start(0x200b0a00, entry, count=30000)
        finally:
            cpu.hook_del(hook)
        assert cpu.reg_read(UC_ARM_REG_PC) == entry and word(cpu, 0x203b5b4c) == selected
        assert cpu.reg_read(UC_ARM_REG_SP) == word(cpu, selected + 24)
        assert word(cpu, peer + 12) == request_record and word(cpu, task + 0x158) == 21
        events.append(dict(event="root selected with HEALTH request pending", entry=entry, task=selected,
                           priority=255, peer=peer, request=request_record))
        return events
    assert word(cpu, record) == (obj << 6) | 9
    status, _ = return_task_service(cpu, guest, buffers, op, 0x17a3ee0)
    assert status == 12 and guest.reg_read(UC_ARM_REG_PC) == 0x17a3ee0
    assert word(guest, 0x17a3ee0) == 0xe7ffffff
    assert word(guest, relative_slot) == provider and word(cpu, record) & 63 == 9
    events.append(dict(event="provider broker request rejected", service="PJFSClientConnection", operation=op,
                       handle=obj, object_class=9, status=status, owner=task))
    events.append(dict(event="provider startup stopped", pc=0x17a3ee0, relative=provider))
    return events
