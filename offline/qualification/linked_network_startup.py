"""Run the stock device constructors and follow UMAC's first configuration read."""

import hashlib
import struct
from collections.abc import Callable

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R12

from retry_lookup import word


def prepare_network_sram_aperture(cpu: Uc) -> None:
    """Run the native aperture selector with an unset, synthetic boot record.

    Args:
        cpu: Root machine with the modeled board control register accessible.
    """
    saved = cpu.context_save()
    cpu.mem_map(0x20000000, 4096, 1)
    cpu.reg_write(UC_ARM_REG_LR, 0x11000)
    cpu.emu_start(0x2001EFB4, 0x11000, count=10000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
    assert word(cpu, 0x20000018) == 0
    cpu.mem_unmap(0x20000000, 4096)
    cpu.context_restore(saved)


def initialize_linked_devices(cpu: Uc) -> list[tuple[int, str]]:
    """Build and check the circular driver list on the root boot machine.

    Args:
        cpu: Root machine after board-register and boot-clock setup.

    Returns:
        Registered device addresses and names in native list order.
    """
    for page in (*range(0x200F0000, 0x200F6000, 4096), 0x2011F000):
        cpu.mem_map(page, 4096, 3)
    assert (word(cpu, 0x203B5B08), word(cpu, 0x203B5B0C)) == (0, 0)
    cpu.emu_start(0x2009EC74, 0x2009EC78, count=200000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009EC78
    head, count = struct.unpack("<II", cpu.mem_read(0x203B5B08, 8))
    devices: list[tuple[int, str]] = []
    current = head
    assert count == 39
    for _ in range(count):
        name, length, following, previous = struct.unpack("<4I", cpu.mem_read(current + 0x40, 16))
        assert 0 < length < 32 and cpu.mem_read(name + length, 1) == b"\0"
        assert word(cpu, following + 0x4C) == current and word(cpu, previous + 0x48) == current
        devices.append((current, bytes(cpu.mem_read(name, length)).decode("ascii")))
        current = following
    assert current == head and len({address for address, _ in devices}) == count
    return devices


def check_linked_device_bindings(cpu: Uc, devices: list[tuple[int, str]], record: Callable[[int], int],
                                 first_slot: int) -> int:
    """Match the root's installed device records to every native constructor result.

    Args:
        cpu: Machine after stock root namespace construction.
        devices: Native circular driver list in registration order.
        record: Resolves a handle slot using the native page directory.
        first_slot: The first slot after the native regions and clocks.

    Returns:
        Location of the root-owned IODNETCFG object record.
    """
    for slot, (driver, _) in enumerate(devices, start=first_slot):
        address = record(slot)
        assert (word(cpu, address), word(cpu, address + 28)) == (slot << 6 | 8, driver)
    offset, = [index for index, (_, name) in enumerate(devices) if name == "IODNETCFG"]
    return record(first_slot + offset)


def check_linked_network_read(cpu: Uc, config_object: int, sram_fill: int | None,
                              events: list[dict[str, int | str]]) -> None:
    """Follow the installed I/O device into the native UMAC configuration read.

    Args:
        cpu: Root restored by the stock scheduler after the manager starts.
        config_object: Root IODNETCFG record tied to the linked driver.
        sram_fill: Synthetic byte value, or None to stop at the first read.
        events: Boot output to extend with observed reads and the final boundary.
    """
    for page in (0x20111000, 0x2012F000, 0x203B1000, 0x20125000):
        cpu.mem_map(page, 4096, 3)
    base, selector, _, _, length = struct.unpack("<5I", cpu.mem_read(0x206B6AB0, 20))
    assert (base, selector, length) == (0xD0008000, 0x40040000, 0x40000)
    events.append(dict(phase="synthetic boot record and native SRAM aperture",
                       board_selector=0, effective_selector=selector, base=base, length=length))

    accesses: list[tuple[int, int, int]] = []
    statuses: list[tuple[int, int]] = []
    destination = 0

    def track_read(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Record each native load from the synthetic storage page."""
        accesses.append((address, size, int.from_bytes(machine.mem_read(address, size), "little")))

    def observe(machine: Uc, pc: int, size: int, data: object) -> None:
        """Verify the native lookup, device dispatch and next UMAC callback."""
        nonlocal destination
        result = machine.reg_read(UC_ARM_REG_R0)
        if pc == 0x2002F6A0:
            name = machine.reg_read(UC_ARM_REG_R1)
            assert bytes(machine.mem_read(name, 10)) == b"IODNETCFG\0"
        elif pc == 0x2002F6A4:
            reference = word(machine, 0x20111D0C)
            assert result == 0 and word(machine, reference) & 63 == 1
            assert word(machine, reference + 32) == config_object
            events.append(dict(phase="UMAC resolves IODNETCFG", status=result,
                               reference=reference, target=config_object))
        elif pc == 0x2002F71C:
            assert result == word(machine, 0x20111D0C)
        elif pc == 0x2001D438:
            _, destination, length = struct.unpack("<3I", machine.mem_read(machine.reg_read(UC_ARM_REG_R3), 12))
            assert result == word(machine, config_object + 28) and length == 608
            events.append(dict(phase="native IODNETCFG read dispatched", device=result,
                               buffer=destination, length=length))
        elif pc in (0x2001D21C, 0x2002F720):
            statuses.append((pc, result))

    for address in (0x2002F6A0, 0x2002F6A4, 0x2002F71C, 0x2001D438, 0x2001D21C, 0x2002F720):
        cpu.hook_add(UC_HOOK_CODE, observe, begin=address, end=address)
    if sram_fill is not None:
        assert sram_fill in (0, 255)
        cpu.mem_map(base, 4096, 1)
        cpu.mem_write(base, bytes([sram_fill]) * 4096)
        cpu.hook_add(UC_HOOK_MEM_READ, track_read, begin=base, end=base + 4095)
    boundary = 0x2001CC18 if sram_fill is None else 0x20011F18
    cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), boundary, count=4000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == boundary and destination != 0
    if sram_fill is None:
        requested = cpu.reg_read(UC_ARM_REG_R5)
        assert requested == base + 0x400 and not accesses and not statuses
        events.append(dict(phase="first network configuration read requested", pc=boundary,
                           address=requested, size=4))
    else:
        sample = int.from_bytes(bytes([sram_fill]) * 4, "little")
        assert accesses == [(base + 0x400, 4, sample), (base + 0x660, 4, sample)]
        assert statuses == [(0x2001D21C, 3), (0x2002F720, 0)]
        assert cpu.mem_read(base, 4096) == bytes([sram_fill]) * 4096
        defaults = bytes(cpu.mem_read(0x200F1BC4, 608))
        assert cpu.mem_read(destination, len(defaults)) == defaults
        digest = hashlib.sha256(defaults).hexdigest()
        assert digest == "5350e125ee72d428c662160a351e74b44e665369e5bba834f040e63a79987279"
        events.extend(dict(phase="synthetic network configuration word read", address=address, size=size, value=value)
                      for address, size, value in accesses)
        events.append(dict(phase="native network configuration defaults returned", storage_status=3,
                           caller_status=0, bytes=len(defaults), sha256=digest))
        callback = cpu.reg_read(UC_ARM_REG_R12)
        record = cpu.reg_read(UC_ARM_REG_R5)
        assert (record, callback) == (0x200C1884, 0) and word(cpu, record + 0x144) == callback
        events.append(dict(phase="UMAC descriptor callback unresolved", pc=boundary,
                           record=record, callback=callback))
