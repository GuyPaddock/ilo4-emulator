"""Replay early iLO board setup and check how stock code installs UMAC callbacks."""

import argparse
import ctypes
import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP, UC_CPU_ARM_926

from board_record_producer import BoardHandoff, produce_board_page
from kernel_network_service import BoardCounter, check_kernel_network_service
from network_image_boot import check_network_application_boot
from pjfs_board_memory import initialize_cache_geometry
from retry_lookup import word
from verify_processor_query import load_kernel, make_service_machine


# The control cases differ by the presence of this stock-table PHY and the simulated EEPROM.
PHY_ID = 0x03625d10
SYNTHETIC_MACS = bytes.fromhex("000000001001000000001002")
MAC_RECORDS = (0x200c1884, 0x200c2110)


@dataclass
class PhyManagementRegisters:
    """The PHY ID scan uses the management command and result registers.

    Attributes:
        has_phy: Offer the stock-table identifier at synthetic bus address 1.
        reads: Completed address, register and value triples in firmware order.
    """

    has_phy: bool
    reads: list[tuple[int, int, int]] = field(default_factory=list)

    def complete_read(self, cpu: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Complete one stock ID read at the first poll of the busy bit.

        Args:
            cpu: Unicorn instance holding the simulated registers.
            access: Unicorn memory event type.
            address: Command register address.
            size: Access width in bytes.
            value: Unused value from the read hook.
            data: Unused hook context.
        """
        command = word(cpu, address)
        phy, register = (command >> 16) & 31, command & 31
        assert size == 4 and command == (phy << 16 | 0x300 | register) and register in (2, 3)
        result = (PHY_ID >> (16 * (3 - register))) & 0xffff if self.has_phy and phy == 1 else 0xffff
        self.reads.append((phy, register, result))
        cpu.mem_write(address, struct.pack("<II", command & ~0x200, result))


@dataclass
class BoardIdentityEeprom:
    """Supply synthetic board identities through the emulated I2C controller.

    Attributes:
        contents: Read-only byte contents offered to the guest.
        offsets: Completed random read offsets, one per eight-byte transaction.
        phase: Current controller transaction phase.
        cursor: EEPROM offset for the next byte in an active read.
        read_count: Bytes returned in the current transaction.
    """

    contents: bytes
    offsets: list[int] = field(default_factory=list)
    phase: str = "idle"
    cursor: int = 0
    read_count: int = 0

    def issue(self, cpu: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Advance a native random-read transaction on the I2C command register.

        Args:
            cpu: Unicorn instance holding the simulated I2C register bytes.
            access: Unicorn memory event type.
            address: Command register address.
            size: Access width in bytes.
            value: Guest I2C controller command.
            data: Unused hook context.
        """
        assert address == 0xc0000124 and size == 1
        tx = cpu.mem_read(0xc0000125, 1)[0]
        if value == 0x81:
            assert self.phase == "idle" and tx == 0xa0
            self.phase = "offset"
        elif value == 0x80:
            assert self.phase == "offset" and tx <= len(self.contents) - 8
            self.cursor = tx
            self.read_count = 0
            self.phase = "restart"
        elif value == 0x85:
            assert self.phase == "restart" and tx == 0xa0
            self.phase = "reading"
        elif value in (0x8c, 0x84):
            assert self.phase == "reading" and value == (0x84 if self.read_count == 7 else 0x8c)
            cpu.mem_write(0xc0000122, self.contents[self.cursor:self.cursor + 1])
            self.read_count += 1
            self.cursor += 1
            if value == 0x84:
                self.phase = "stop"
        else:
            assert value == 0x82 and self.phase == "stop" and self.read_count == 8
            self.offsets.append(self.cursor - self.read_count)
            self.phase = "idle"
        cpu.mem_write(0xc0000120, b"\x08\x10")


def map_boot_board(cpu: Uc, handoff: BoardHandoff, ram: ctypes.Array[ctypes.c_char],
                   has_application_bank: bool = False) -> None:
    """Back the declared boot RAM and the peripherals needed by this prefix.

    Args:
        cpu: Pinned ARM kernel mapped with a writable test stack.
        handoff: Boot-record writer output and read-only reference bank image.
        ram: Retained backing for root RAM and the DMA alias view.
        has_application_bank: Offer the stock reference at the alternate bank as a modeled input.
    """
    # make_service_machine already maps the intervening task-global page.
    cpu.mem_map(0x200c3000, 0x203b5000 - 0x200c3000, 3)
    cpu.mem_map(0x203b6000, 0x203d7000 - 0x203b6000, 3)
    cpu.mem_write(0x203b5000, bytes(4096))
    for base, size in ((0x206b6000, 0x6000), (0xa0004000, 0x4000), (0xa1000000, 0x2000),
                       (0xc0000000, 0x1000), (0x80f00000, 0x1000), (0xceff0000, 0x1000),
                       (0xc0004000, 0x2000), (0xd0008000, 0x40000), (0xd1000000, 0x1000)):
        cpu.mem_map(base, size, 3)
    cpu.mem_protect(0x200be000, 0x5000, 3)
    cpu.mem_map(0x20000000, 4096, 3 if has_application_bank else 1)
    if has_application_bank:
        cpu.mem_map(0x80200000, 4096, 3)
    cpu.mem_write(0x20000000, handoff.page)
    cpu.mem_write(0xc000000c, struct.pack("<H", 4))
    cpu.mem_write(0xc0000024, struct.pack("<I", 6))
    cpu.mem_write(0xd1000001, b"\xea")
    alternate_bank = handoff.flash if has_application_bank else b"\xff" * len(handoff.flash)
    for address, contents in ((0xf8000000, alternate_bank), (0xf9000000, handoff.flash)):
        cpu.mem_map(address, len(contents), 1)
        cpu.mem_write(address, contents)
    dram_base = 0x221bd000
    cpu.mem_map_ptr(dram_base, ctypes.sizeof(ram), 3, ctypes.addressof(ram))
    cpu.mem_map_ptr(0x67fe0000, 0x20000, 3, ctypes.addressof(ram) + 0x27fe0000 - dram_base)


def run_kernel_network_boot(kernel: bytes, handoff: BoardHandoff, scenario: str,
                            through_publication: bool = False,
                            through_application: bool = False,
                            finish_pjfs_clients: bool = False,
                            through_health_network: bool = False,
                            svcsilo_board_word: int | None = None) -> list[dict[str, int | str]]:
    """Compare the firmware's PHY and MAC outcomes through root construction.

    Args:
        kernel: Verified v2.77 kernel bytes.
        handoff: Verified stock bank and modeled hardware boot record.
        scenario: Which combination of a recognized PHY and EEPROM to supply.
        through_publication: Continue the EEPROM-only run through native service registration.
        through_application: Continue the same run through native application startup and PJFS registration.
        finish_pjfs_clients: Also complete the initial queued PJFS exchanges on modeled configuration SRAM.
        through_health_network: Continue through the native board lookups and HEALTH's platform wait.
        svcsilo_board_word: Use this experimental register sample and follow peer startup through BLACKBOX service worker activation.

    Returns:
        Deterministic trace of native calls, observed allocations and model inputs.
    """
    assert through_application or not finish_pjfs_clients
    assert finish_pjfs_clients or not through_health_network
    assert svcsilo_board_word is None or through_health_network and 0 <= svcsilo_board_word < 1 << 32
    cpu = make_service_machine(kernel, UC_CPU_ARM_926)
    initialize_cache_geometry(cpu)
    ram = ctypes.create_string_buffer(0x28000000 - 0x221bd000)
    map_boot_board(cpu, handoff, ram, has_application_bank=through_application)
    cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
    cpu.emu_start(0x200b2b98, 0x11000, count=30000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and word(cpu, 0xa0008468) == 128
    geometry = cpu.context_save()
    cpu.emu_start(0x2001f164, 0x2001f168, count=10000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2001f168 and word(cpu, 0x206b6ab0) == 0xd0008000
    cpu.context_restore(geometry)

    has_network_startup = through_publication or through_application
    assert not has_network_startup or scenario == "eeprom"
    counter = BoardCounter()
    events: list[dict[str, int | str]] = [dict(event="modeled board inputs", scenario=scenario,
        board_selector=234, board_attribute_word=0, board_revision=4, ram_mib=128, counter_step=100,
        sram_selector=word(cpu, 0x20000018))]
    if through_application:
        events.append(dict(event="modeled image boot inputs", alternate_bank=0xf8000000,
                           reference_bank=0xf9000000, board_register_page=0x80200000,
                           initial_register_fill=0))
    callbacks: list[tuple[int, bytes]] = []

    def observe_callback(machine: Uc, pc: int, size: int, data: object) -> None:
        """Record the original 68-byte tables before the stock installer copies them.

        Args:
            machine: Stock kernel machine.
            pc: Installer entry address.
            size: Size of the observed ARM instruction.
            data: Unused hook context.
        """
        destination = machine.reg_read(UC_ARM_REG_R0)
        source = machine.reg_read(UC_ARM_REG_R1)
        callbacks.append((destination, bytes(machine.mem_read(source, 68))))

    registers = PhyManagementRegisters(scenario in ("phy", "phy-eeprom"))
    cpu.hook_add(UC_HOOK_MEM_READ, registers.complete_read, begin=0xc0004080, end=0xc0004083)
    clock_hook = cpu.hook_add(UC_HOOK_CODE, counter.advance, begin=0x200043dc, end=0x200043dc)
    cpu.hook_add(UC_HOOK_CODE, observe_callback, begin=0x200131d4, end=0x200131d4)
    has_eeprom = scenario in ("eeprom", "phy-eeprom")
    contents = bytearray(256)
    contents[0x84:0x90] = SYNTHETIC_MACS
    struct.pack_into("<H", contents, 0xaa, sum(struct.unpack_from("<21H", contents, 0x80)) & 0xffff)
    eeprom = BoardIdentityEeprom(bytes(contents))
    if has_eeprom:
        cpu.hook_add(UC_HOOK_MEM_WRITE, eeprom.issue, begin=0xc0000124, end=0xc0000124)

    cpu.emu_start(0x2009ec4c, 0x2009ec98, count=4000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009ec98 and word(cpu, 0x203b5b14) == 2
    if not has_network_startup:
        cpu.hook_del(clock_hook)
    events.extend(check_network_init(cpu, registers, eeprom, has_eeprom, callbacks))
    cpu.emu_start(0x2009ec98, 0x2009ed6c, count=30000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009ed6c
    namespace = word(cpu, 0x203b5670)
    assert namespace == 0x221bd000
    devices = word(cpu, 0x203b5b0c)
    count = word(cpu, namespace + 0x38)
    assert (devices, count) == ((45, 186) if has_eeprom else (43, 184))
    events.append(dict(event="native root namespace constructed", pc=0x2009ed6c,
                       namespace=namespace, device_count=devices, slot_count=count))
    if has_network_startup:
        service = check_kernel_network_service(cpu, namespace, counter)
        events.extend(service.events)
        if through_application:
            endpoint = service.client_endpoint(cpu) if through_health_network else 0
            events.extend(check_network_application_boot(cpu, namespace, counter, clock_hook, ram, service.server_task,
                                                         finish_pjfs_clients=finish_pjfs_clients, tcpip_endpoint=endpoint,
                                                         svcsilo_board_word=svcsilo_board_word))
    return events


def check_network_init(cpu: Uc, phy: PhyManagementRegisters, eeprom: BoardIdentityEeprom, has_eeprom: bool,
                       callbacks: list[tuple[int, bytes]]) -> list[dict[str, int | str]]:
    """Verify discovered PHYs, accepted board MACs and the resulting driver state.

    Args:
        cpu: Kernel stopped at the end of its early board setup.
        phy: Virtual PHY management register model and command history.
        eeprom: Board EEPROM model and transaction history.
        has_eeprom: Whether the controller model answered EEPROM requests.
        callbacks: Native installer destinations and source tables in call order.

    Returns:
        Events recording stock guest behavior and explicit model responses.
    """
    mac_addresses = bytes(cpu.mem_read(0x200ee0e0, 6)) + bytes(cpu.mem_read(0x200ee40c, 6))
    assert mac_addresses == (SYNTHETIC_MACS if has_eeprom else bytes(12))
    assert eeprom.offsets == (list(range(0, 176, 8)) if has_eeprom else []) and eeprom.phase == "idle"
    flags = bytes(cpu.mem_read(0x20111840, 2))
    assert flags == (bytes(2) if has_eeprom else b"\x21\x21")
    assert [(address, register) for address, register, _ in phy.reads] == [
        (address, register) for address in range(32) for register in (3, 2)]
    found = word(cpu, 0x20111748)
    assert found == int(phy.has_phy)
    if phy.has_phy:
        assert word(cpu, 0x201116c8) == PHY_ID and word(cpu, 0x20111648) == 0x200c15dc

    lower, upper = struct.unpack("<II", cpu.mem_read(0x200c17f0, 8))
    assert (lower, upper, word(cpu, 0x200c180c)) == (0x27fea000, 0x27feffff, 1)
    assert tuple(address for address, _ in callbacks) == (MAC_RECORDS if has_eeprom else ())
    for address, table in callbacks:
        assert bytes(cpu.mem_read(address + 0x144, 68)) == table
    entries = tuple(word(cpu, address + 0x144) for address in MAC_RECORDS)
    if has_eeprom:
        assert entries == (0x200054dc if phy.has_phy else 0x2002f028, 0x200054dc)
    else:
        assert entries == (0, 0)

    events: list[dict[str, int | str]] = [
        dict(event="modeled I2C EEPROM block read", address=0x50, offset=offset,
             data=eeprom.contents[offset:offset + 8].hex()) for offset in eeprom.offsets]
    events.append(dict(event="native board MAC result", addresses=mac_addresses.hex(), flags=flags.hex()))
    events.extend(dict(event="modeled MDIO read completed", phy=address, register=register, value=value)
                  for address, register, value in phy.reads)
    events.append(dict(event="native PHY discovery and memory placement", recognized_phys=found,
                       mirror_start=lower, mirror_end=upper))
    events.extend(dict(event="native UMAC callback table copied", record=address, table=table.hex())
                  for address, table in callbacks)
    events.append(dict(event="native UMAC callback words", mac0=entries[0], mac1=entries[1], pc=0x2009ec98))
    return events


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("scenario", choices=("absent", "phy", "eeprom", "phy-eeprom"))
    limit = parser.add_mutually_exclusive_group()
    limit.add_argument("--through-publication", action="store_true",
                       help="continue the EEPROM-only case through native TCP/IP service registration")
    limit.add_argument("--through-application", action="store_true",
                       help="also follow the native image loader and run the application startup")
    limit.add_argument("--through-pjfs", action="store_true",
                       help="also complete the queued PJFS startup replies with modeled configuration SRAM")
    limit.add_argument("--through-health-network", action="store_true",
                       help="also follow native HEALTH board setup through the platform wait")
    parser.add_argument("--svcsilo-board-word", type=int, metavar="UINT32",
                        help="supply a synthetic decimal startup-register value and follow peer startup through BLACKBOX service worker activation")
    args = parser.parse_args()
    if args.svcsilo_board_word is not None and (not args.through_health_network or not 0 <= args.svcsilo_board_word < 1 << 32):
        parser.error("--svcsilo-board-word requires --through-health-network and an unsigned 32-bit value")
    finish_pjfs_clients = args.through_pjfs or args.through_health_network
    through_application = args.through_application or finish_pjfs_clients
    if (args.through_publication or through_application) and args.scenario != "eeprom":
        parser.error("the extended network boot requires the eeprom scenario")
    for event in run_kernel_network_boot(load_kernel(args.firmware), produce_board_page(args.firmware, 0x1b1c, 0),
                                         args.scenario, args.through_publication, through_application,
                                         finish_pjfs_clients=finish_pjfs_clients,
                                         through_health_network=args.through_health_network,
                                         svcsilo_board_word=args.svcsilo_board_word):
        print(json.dumps(event))
