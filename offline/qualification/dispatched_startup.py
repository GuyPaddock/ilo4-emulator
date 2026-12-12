"""Follow stock startup through queued service replies and HEALTH error-handler dispatch."""

import ctypes
import hashlib
import struct
from dataclasses import dataclass, replace

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_UNMAPPED, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED, UC_ERR_READ_UNMAPPED, UC_MODE_ARM, Uc, UcError
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R11, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8,
                               UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_SP, UC_ARM_REG_SPSR, UC_CPU_ARM_926)

from cold_i2c_startup import BOARD_LOCAL, I2C_DEVICE_NAMES, I2C_WORKER_ENTRY, ColdI2cStartup
from cold_startup_peers import (
    SVCSILO_BOARD_COUNTER_READS, SVCSILO_PLATFORM_VIEWS, BlackboxNotification, GpioStartupProbe,
    SvcsIloStartupRegisters, peer_wait,
)
from health_device_readings import (
    HEALTH_ILO_SERVICE, READINGS_BMC_SEMAPHORE, READINGS_MUTEX, DeviceReadingsProbe,
    ReadingsSemaphoreRegistration, resume_mutex_registrant,
)
from i2c_board_sample import check_board_sample
from initial_task_services import page_descriptor
from posix_startup import PosixStartup
from pjfs_receive import ClientSend, ServiceReceive, ServiceReply, WaitingReceive
from pjfs_fyi import FyiRegion
from pjfs_sram import PjfsConfigurationStartup, SyntheticSram, check_sram_copy
from retry_lookup import RetryLookups, local_slot, namespace_slots
from root_timer import check_retry_deadline, resume_from_idle, run_platform_retry_clock
from runtime_lookup import CLIENT_SERVICE, RuntimeLookup, launch_filenames
from runtime_retry_bound import RetryWitness
from startup_region import SenderPacket, StartupRegion
from xeplat_receive import HealthStartupBoundary, PlatformReceive, PlatformReply, PlatformReplyReceipt, PlatformSend


COLD_DEVICE_VIEWS = {
    24: {26: (0x1f10000, 0xc0000000, "MRC0000")},
    25: {10: (0x1f00000, 0x80000000, "MR80000"), 14: (0x1f02000, 0x80200000, "MR80200"),
         15: (0x1f03000, 0x802f0000, "MR802F0")},
    40: {26: (0x1f10000, 0xc0000000, "MRC0000")},
}
BMC_BOARD_READS = {0x6fd68: (12, 2), 0x6fdc4: (0x98, 4), 0x6fdc8: (0x9c, 4),
                   0x6fdd8: (0x98, 4), 0x6fddc: (0x9c, 4)}
BLACKBOX_CLOCK_READS = {0x50f5c: (0x98, 4), 0x50f60: (0x9c, 4), 0x50f70: (0x98, 4), 0x50f74: (0x9c, 4)}
BLACKBOX_SERVICE_CLOCK_READS = {0x50f40: (0x98, 4), 0x50f44: (0x9c, 4)}
NETWORK_CHILD_ENTRIES = {b"netibios": 0x13238, b"ddns4": 0x17df4, b"ddns6": 0x185a8}
FUM_FIXUP_ENTRY = 0x1225c
BLACKBOX_HANDLER_ENTRY = 0x1780a70
VRD_DISABLE_ENTRY = 0x10070
UEFI_API_ENTRY = 0x10070
I2C_FEEDER_ENTRY = 0x1d88c
PJFS_RUNTIME_CLIENTS = {6: "svcsILO", 8: "backup", 18: "romchf", 20: "stackvas"}
BOARD_REVISION_LOADS = {3: 0x30e1c, 8: 0x9b808, 9: 0x37624, 22: 0x30d54, 23: 0x3f640,
                        27: 0x808b4, 34: 0x50f00, 40: 0x50930, 41: 0xcfb84, 46: 0x14690}


@dataclass
class XeplatAttributeSelection:
    """Track the synthetic selector register and completed attribute reads."""

    group: int = 0
    reads: int = 0


@dataclass(frozen=True)
class PendingReply:
    """Stack descriptor captured from a sender before the native scheduler leaves its blocked call."""

    task: int
    namespace: int
    request: int
    peer_request: int
    local: int
    physical: int
    resume: int
    contents: bytes
    reply_offset: int


def check_dispatched_startup(cpu: Uc, image: bytes, partitions: int, tasks: int, dram_base: int,
                             dram: ctypes.Array[ctypes.c_char], hold_retry_clock: bool = False, sram_fill: int | None = None,
                             i2c_inputs: tuple[int, int] | None = None, dhcp_counter: int | None = None,
                             xeplat_selector: int | None = None, inet_server: int = 0,
                             explore_health_to: HealthStartupBoundary | None = None) -> list[dict[str, int | str]]:
    """Check the initial tasks, queued replies and scheduler-driven HEALTH parent/child exchange."""
    def initial_task(partition: int) -> int:
        """Resolve the task through the partition’s boot record and its object owner."""
        record = tasks + (partition - 1) * 64
        assert cpu.mem_read(record, 4) == struct.pack("<I", partition)
        owner, = struct.unpack("<I", cpu.mem_read(record + 40, 4))
        return int.from_bytes(cpu.mem_read(owner + 16, 4), "little")

    events: list[dict[str, int | str]] = []
    cpu.mem_map(0xa0003000, 4096, 3)
    pending: dict[int, PendingReply] = {}
    for partition in range(1, 50):
        task = int.from_bytes(cpu.mem_read(0x203b5b4c, 4), "little")
        assert initial_task(partition) == task
        events.extend(check_initial_partition(cpu, image, partitions, partition, dram_base, dram, pending))
    partition = 1
    while pending:
        assert initial_task(partition) == int.from_bytes(cpu.mem_read(0x203b5b4c, 4), "little")
        events.extend(check_initial_partition(cpu, image, partitions, partition, dram_base, dram, pending, resumed=True))
        partition = int(events[-1]["next_partition"])
    health_parent = initial_task(8)
    parent = health_parent
    child, = [int(row["child"]) for row in events if row["event"] == "HEALTH startup wait"]
    last_sender = initial_task(partition)
    for active_partition, outgoing, incoming in ((partition, last_sender, child), (8, child, parent), (8, parent, child)):
        current, = struct.unpack("<I", cpu.mem_read(0x203b5b4c, 4))
        assert current == outgoing
        events.extend(check_initial_partition(cpu, image, partitions, active_partition, dram_base, dram,
                                              pending, resumed=True, task_pair=(parent, child)))
        assert events[-1]["next_task"] == incoming
    events.extend(check_initial_partition(cpu, image, partitions, 8, dram_base, dram,
                                          pending, resumed=True, task_pair=(parent, child)))
    assert cpu.mem_read(parent + 0x158, 4) == cpu.mem_read(child + 0x158, 4) == struct.pack("<I", 21)
    for partition in (11, 15, 27, 34):
        parent = initial_task(partition)
        namespace, = struct.unpack("<I", cpu.mem_read(parent + 0x78, 4))
        created, = [row for row in events if row.get("event") == "initial task supervisor reply"
                    and row["partition"] == partition and row["operation"] == 24 and row["status"] == 0]
        slot = int(created["r3"])
        inline, count = struct.unpack("<II", cpu.mem_read(namespace + 0x3c, 8))
        assert 0 < slot <= count
        child, = struct.unpack("<I", cpu.mem_read(inline + (slot - 1) * 64 + 16, 4))
        assert cpu.mem_read(child + 0x78, 4) == struct.pack("<I", namespace)
        for outgoing in (child, parent, child):
            assert events[-1]["next_task"] == outgoing
            events.extend(check_initial_partition(cpu, image, partitions, partition, dram_base, dram,
                                                  pending, resumed=True, task_pair=(parent, child)))
        assert cpu.mem_read(parent + 0x158, 4) == cpu.mem_read(child + 0x158, 4) == struct.pack("<I", 21)
    assert initial_task(3) == events[-1]["next_task"]
    initial_partitions = {int(row["task"]): int(row["partition"]) for row in events
                          if row["event"] == "dispatched entry mapping"}
    waiters = {int(row["task"]): struct.unpack("<II", cpu.mem_read(int(row["task"]) + 24, 8))
               for row in events if row["event"] == "native task switch" and row["operation"] == 153}
    if hold_retry_clock:
        names: list[str] = []
        expected_names = ["__args_pjfs.elf", "__env_pjfs.elf", "__fds_pjfs.elf", "MRSRAM_CFG", "PJFSServerConnection"]
        runnable_tasks = initial_partitions.copy()
        registered = False
        while not registered:
            selected = int.from_bytes(cpu.mem_read(0x203b5b4c, 4), "little")
            partition = runnable_tasks[selected]
            turn = check_initial_partition(cpu, image, partitions, partition, dram_base, dram, pending,
                                           resumed=True, ready_tasks=runnable_tasks, inet_server=inet_server)
            events.extend(turn)
            registered = any(row["event"] == "PJFS registration reply" for row in turn)
            for row in turn:
                if row["event"] == "PJFS child activated":
                    runnable_tasks[int(row["child"])] = 12
            incoming = turn[-1]["next_task"]
            if incoming not in initial_partitions:
                activation, = [row for row in events if row["event"] == "PJFS child activated"
                               and row["child"] == incoming]
                assert turn[-1]["pc"] == activation["entry"]
                events.append(dict(event="PJFS worker selected", name=activation["name"], child=incoming,
                                   entry=activation["entry"], stack=turn[-1]["sp"]))
            names.extend(str(row["name"]) for row in turn if row["event"] == "PJFS resource lookup")
            assert len(events) < 6000
        assert names == expected_names
        media, asynchronous = [row for row in events if row["event"] == "PJFS worker selected"]
        assert (media["name"], asynchronous["name"]) == ("uiod_embmedia", "uiod_async_io")
        for worker, expected in ((media, (1, 56)), (asynchronous, (61, 153))):
            switch, = [row for row in events if row["event"] == "native task switch" and row["task"] == worker["child"]]
            assert (switch["handle"], switch["operation"]) == expected and switch["state"] == 21
        if inet_server:
            clients = {row["partition"] for row in events if row["event"] == "native InetServer transfer unpaired"}
            assert {3, 5} <= clients
            return events
    assert health_parent in waiters
    health_timer, = [row for row in events if row["event"] == "parent timer at wait" and row["partition"] == 8]
    interval, = [row for row in events if row["event"] == "parent retry interval" and row["partition"] == 8]
    remaining = int(health_timer["remaining_q32"])
    assert remaining == (int(interval["seconds"]) << 32) + int(interval["fraction"])
    interrupted = initial_partitions[int(events[-1]["next_task"])]
    events.extend(check_retry_deadline(cpu, waiters, remaining))
    assert interrupted == (14 if hold_retry_clock else 3)
    events.extend(check_initial_partition(cpu, image, partitions, interrupted, dram_base, dram, pending,
                                          resumed=True, timer_waiters=waiters))
    assert cpu.mem_read(0x203b5b54, 4) == bytes(4)
    runnable = [task for task in waiters if cpu.mem_read(task + 0x158, 4) == bytes(4)]
    assert health_parent in runnable and events[-1]["next_task"] in runnable
    events.append(dict(event="retry timers processed", waiting_before=len(waiters), runnable_after=len(runnable),
                       health_parent=health_parent, health_state=0, selected=events[-1]["next_task"]))
    selected = int(events[-1]["selected"])
    visited: set[int] = set()
    lookups = None
    if hold_retry_clock:
        registration, = [row for row in events if row["event"] == "PJFS registration reply"]
        lookups = RetryLookups(health_parent, int(registration["transferred"]))
    while health_parent not in visited:
        assert selected in waiters and selected not in visited
        visited.add(selected)
        partition = initial_partitions[selected]
        events.extend(check_initial_partition(cpu, image, partitions, partition, dram_base, dram, pending,
                                              resumed=True, timer_waiters=waiters, lookups=lookups))
        selected = int(events[-1]["next_task"])
    assert events[-1]["state"] == 21
    if hold_retry_clock:
        assert lookups is not None
        retained, transferred = int(registration["retained"]), int(registration["transferred"])
        assert cpu.mem_read(retained + 16, 4) == struct.pack("<I", transferred)
        assert cpu.mem_read(transferred + 16, 4) == struct.pack("<I", retained)
        assert events[-1]["task"] == health_parent and events[-1]["operation"] == 152
        request = int.from_bytes(cpu.mem_read(health_parent + 0x124, 4), "little")
        assert request and cpu.mem_read(health_parent + 0x118, 4) == bytes(4)
        assert (int.from_bytes(cpu.mem_read(request + 32, 4), "little") << 9) & 0xffffffff == health_parent
        events.append(dict(event="HEALTH lookup queued after PJFS registration", task=health_parent,
                           request=request, retained=retained, transferred=transferred))
        client_sent = False
        for _ in range(2 * len(waiters)):
            assert selected in waiters
            turn = check_initial_partition(cpu, image, partitions, initial_partitions[selected], dram_base,
                                           dram, pending, resumed=True, lookups=lookups)
            events.extend(turn)
            if selected == health_parent:
                assert lookups.health_handle and turn[-1]["handle"] == lookups.health_handle
                assert turn[-1]["operation"] == 152 and turn[-1]["state"] == 21
                client_sent = True
            selected = int(turn[-1]["next_task"])
            if selected not in waiters:
                break
        else:
            raise AssertionError("Retry waiters did not finish sending")
        assert client_sent and not lookups.requests
        events.extend(check_server_registration(cpu, image, partitions, dram_base, dram, runnable_tasks,
                                                pending, health_parent, transferred, retained, sram_fill, lookups.client_sends, i2c_inputs, dhcp_counter, xeplat_selector,
                                                explore_health_to=explore_health_to))
    return events


def check_server_registration(cpu: Uc, image: bytes, partitions: int, dram_base: int,
                              dram: ctypes.Array[ctypes.c_char], tasks: dict[int, int],
                              pending: dict[int, PendingReply], health: int,
                              client: int, original_peer: int, sram_fill: int | None = None,
                              client_sends: list[ClientSend] | None = None,
                              i2c_inputs: tuple[int, int] | None = None, dhcp_counter: int | None = None,
                              xeplat_selector: int | None = None, has_shared_boot_fyi: bool = False,
                              explore_health_to: HealthStartupBoundary | None = None,
                              finish_cold_pjfs: bool = False, inet_server: int = 0,
                              tcpip_endpoint: int = 0,
                              svcsilo_board_word: int | None = None) -> list[dict[str, int | str]]:
    """Follow the native scheduler while HEALTH waits for the server endpoint."""
    def word(address: int) -> int:
        return int.from_bytes(cpu.mem_read(address, 4), "little")

    request = word(health + 0x124)
    cursor = word(request + 36)
    assert request and word(client + 16) == original_peer and word(original_peer + 16) == client
    queue = word(original_peer + 12)
    assert queue
    events: list[dict[str, int | str]] = []
    server = 0
    sram = SyntheticSram(sram_fill) if sram_fill is not None else None
    configuration_startup = PjfsConfigurationStartup() if finish_cold_pjfs else None
    activation: dict[str, int | str] | None = None

    def complete_client_startup(activation: dict[str, int | str]) -> list[dict[str, int | str]]:
        """Run the selected worker through the original startup sends and replies."""
        assert sram is not None
        worker = int(activation["child"])
        assert word(0x203b5b4c) == worker and cpu.reg_read(UC_ARM_REG_PC) == activation["entry"] == 0x14630
        assert client_sends is not None and len(client_sends) == 39
        tasks[worker] = 12
        worker_request = 0
        second_sends: list[ClientSend] = []
        third_sends: list[ClientSend] = []
        health_reprioritized = False
        for command, batch, submissions in ((1, client_sends, second_sends), (2, second_sends, third_sends),
                                            (3, third_sends, None)):
            for queued in batch:
                assert int.from_bytes(queued.header[:4], "little") == command
                assert word(0x203b5b4c) == worker and word(queued.task + 0x124) == queued.request
                worker_turn = check_initial_partition(cpu, image, partitions, 12, dram_base, dram, pending,
                                                      resumed=True, ready_tasks=tasks, after_client_retries=True,
                                                      published_server=server, synthetic_sram=sram,
                                                      queued_client=queued, worker_request=worker_request)
                received, = [item for item in worker_turn if item["event"] == "PJFS worker received queued header"]
                worker_request = int(received["receive_request"])
                assert worker_turn[-1]["event"] == "PJFS client reply completed"
                worker_turn[-1]["client_partition"] = tasks[queued.task]
                if command >= 2:
                    worker_turn[-1]["command"] = command
                events.extend(worker_turn)
                if health_reprioritized or queued.task == health:
                    assert word(health + 0x118) == request and word(health + 0x158) == 0
                else:
                    assert word(health + 0x124) == request and word(health + 0x158) == 21
                posix = PosixStartup(queued.task, worker) if command == 3 else None
                turn = check_initial_partition(cpu, image, partitions, tasks[queued.task], dram_base, dram,
                                               pending, resumed=True, ready_tasks=tasks, after_client_retries=True,
                                               published_server=server, waiting_worker=worker,
                                               collect_sends=submissions, posix=posix,
                                               previous_command=command)
                events.extend(turn)
                if posix is not None and posix.child:
                    for outgoing, incoming in ((posix.child, posix.parent), (posix.parent, posix.child),
                                               (posix.child, worker)):
                        assert word(0x203b5b4c) == outgoing
                        turn = check_initial_partition(cpu, image, partitions, tasks[queued.task], dram_base, dram, pending,
                                                       resumed=True, ready_tasks=tasks, after_client_retries=True,
                                                       waiting_worker=worker, posix=posix, previous_command=3)
                        events.extend(turn)
                        assert turn[-1]["next_task"] == incoming
                if command == 3 and queued.task == health:
                    assert turn[-1]["operation"] == 33 and turn[-1]["next_task"] == worker
                    health_reprioritized = True
            if submissions is not None:
                assert [s.task for s in submissions] == [s.task for s in client_sends]
        assert health_reprioritized and word(0x203b5b4c) == worker
        waiting_receives: list[WaitingReceive] = []
        turn = check_initial_partition(cpu, image, partitions, 12, dram_base, dram, pending, resumed=True,
                                       ready_tasks=tasks, after_client_retries=True, published_server=server,
                                       synthetic_sram=sram, waiting_receives=waiting_receives)
        assert any(e.get("operation") == 59 and e.get("handle") == 89 and e.get("status") == 0 for e in turn)
        assert turn[-1]["operation"] == 56 and turn[-1]["state"] == 21
        assert turn[-1]["next_task"] == int(activation["parent"])
        events.extend(turn)
        parent = int(activation["parent"])
        turn = check_initial_partition(cpu, image, partitions, 12, dram_base, dram, pending, resumed=True,
                                       ready_tasks=tasks, after_client_retries=True, published_server=server)
        assert turn[-1]["task"] == parent and turn[-1]["operation"] == 153 and turn[-1]["state"] == 21
        timer = turn[-1]["handle"]
        assert any(e.get("operation") == 67 and e.get("r3") == timer and e.get("status") == 0 for e in turn)
        assert any(e.get("operation") == 70 and e.get("handle") == timer and e.get("status") == 0 for e in turn)
        events.extend(turn)
        waiting_receive, = waiting_receives
        assert waiting_receive.worker == worker and waiting_receive.request == worker_request
        if configuration_startup is not None:
            events.append(dict(event="native cold PJFS startup clients completed", worker=worker, parent=parent,
                               health=health, clients=len(client_sends), reply_batches=3,
                               receive_request=waiting_receive.request, next_task=word(0x203b5b4c)))
            if tcpip_endpoint:
                events.extend(check_cold_network_clients(cpu, image, partitions, dram_base, dram, tasks, pending,
                                                         health, parent, client, waiting_receive, sram, i2c_inputs,
                                                         inet_server, tcpip_endpoint, svcsilo_board_word))
            return events
        events.extend(check_runtime_retries(cpu, image, partitions, dram_base, dram, tasks, pending,
                                            client_sends, health, parent, client, waiting_receive, sram, i2c_inputs, dhcp_counter, xeplat_selector,
                                            explore_health_to=explore_health_to))
        return events

    for _ in range(len(tasks)):
        selected = word(0x203b5b4c)
        if activation is not None and selected == activation["child"]:
            return complete_client_startup(activation)
        turn = check_initial_partition(cpu, image, partitions, tasks[selected], dram_base, dram, pending,
                                       resumed=True, ready_tasks=tasks, after_client_retries=True, published_server=server,
                                       synthetic_sram=sram, has_shared_boot_fyi=has_shared_boot_fyi,
                                       configuration_startup=configuration_startup,
                                       i2c_inputs=i2c_inputs if finish_cold_pjfs else None,
                                       dhcp_counter=dhcp_counter if finish_cold_pjfs else None)
        events.extend(turn)
        assert word(health + 0x158) == 21 and word(health + 0x124) == request
        assert word(request + 36) == cursor and word(health + 0x118) == 0
        for row in turn:
            if row["event"] == "PJFS registration reply":
                assert row["name"] == "PJFSServerConnection" and row["retained"] == client
                server = int(row["transferred"])
                assert word(server + 12) == queue and word(client + 16) == server
                events.append(dict(event="server registration with pending clients", client=client,
                                   server=server, old_server=original_peer, queue=queue, health=health,
                                   request=request, cursor=cursor))
            if sram is not None and row["event"] == "PJFS child activated" and row["name"] == "Worker_0_0":
                if configuration_startup is None:
                    assert turn[-1]["next_task"] == row["child"]
                    return complete_client_startup(row)
                assert activation is None and row["child"] == configuration_startup.worker
                activation = row
            if sram is None and row["event"] == "PJFS configuration SRAM read requested":
                assert server and word(server + 12) == queue
                creation, = [item for item in turn if item.get("operation") == 24 and item["status"] == 0]
                parent = int(row["task"])
                namespace = word(parent + 0x78)
                handle = int(creation["r3"])
                record = local_slot(cpu, namespace, handle)
                worker = word(record + 16)
                assert word(record) == (handle << 6) | 6 and word(worker + 0x78) == namespace
                name = bytes(cpu.mem_read(word(worker + 0xc4), word(worker + 0xc8))).decode("ascii")
                entry, state, priority = word(worker + 28), word(worker + 0x158), word(worker + 0x90)
                assert (name, entry, state, priority) == ("Worker_0_0", 0x14630, 4, 127)
                events.append(dict(event="PJFS service worker at first SRAM read", name=name,
                                   parent=parent, worker=worker, handle=handle, entry=entry,
                                   state=state, priority=priority))
                return events
    raise AssertionError("PJFS did not reach its first configuration SRAM read")


def check_cold_network_clients(cpu: Uc, image: bytes, partitions: int, dram_base: int,
                               dram: ctypes.Array[ctypes.c_char], tasks: dict[int, int],
                               pending: dict[int, PendingReply], health: int, pjfs_parent: int,
                               pjfs_client: int, waiting_receive: WaitingReceive, sram: SyntheticSram,
                               i2c_inputs: tuple[int, int] | None, inet_server: int,
                               tcpip_endpoint: int,
                               svcsilo_board_word: int | None) -> list[dict[str, int | str]]:
    """Follow native application startup into board setup and platform task activation."""
    filenames = launch_filenames(image)
    provider, = (task for task, partition in tasks.items() if filenames[partition] == "svcsILO.elf")
    targets = {health, provider}
    assert filenames[tasks[health]] == "health.elf" and inet_server and tcpip_endpoint
    events: list[dict[str, int | str]] = []
    pending_retries: dict[int, dict[str, int | str]] = {}
    lookups: set[int] = set()
    transfers = {task: 0 for task in targets}
    launch_lookups: dict[int, list[str]] = {task: [] for task in targets}
    launch_kinds = ["args", "env", "fds"]
    launch_reported = False
    entered: set[int] = set()
    board_references: dict[int, int] = {}
    board_lookup_reported = False
    health_selector_bound = False
    health_selector_reference = 0
    platform_child = 0
    platform_activation_reported = False
    platform_first_lookup_reported = False
    platform_second_lookup_reported = False
    platform_board_regions_acquired = False
    stackvas_pjfs_replied = False
    health_wait_reported = False
    platform_registers_read = False
    platform_attributes = XeplatAttributeSelection()
    platform_queue_registered = False
    platform_receives: list[PlatformReceive] = []
    platform_endpoint = 0
    platform_reporter = 0
    health_retry_timer = 0
    health_platform_handle = 0
    health_platform_request = 0
    health_platform_reply: PlatformReplyReceipt | None = None
    cold_i2c: ColdI2cStartup | None = None
    after_rdp_reply = False
    svcsilo_platform_registers = SvcsIloStartupRegisters()
    asm_sram: ctypes.Array[ctypes.c_char] | None = None
    svcsilo_mr802f0 = 0
    retry_intervals = {"NetworkService": 1 << 29, "iLOEvents": 5 << 32, "xeplat_service": 1 << 29,
                       "uefi_api": 1 << 29, "__ghs_VFSClientConnection": 1 << 29}
    backup_sends: list[ClientSend] = []
    runtime_filesystem_sends: list[ClientSend] = []
    fyi_views: dict[int, FyiRegion] = {}
    for _ in range(16 * len(tasks)):
        active = int.from_bytes(cpu.mem_read(0x203b5b4c, 4), "little")
        partition = tasks[active]
        worker_selected = active == waiting_receive.worker
        paired_client = None
        if worker_selected:
            peer = int.from_bytes(cpu.mem_read(waiting_receive.request + 40, 4), "little")
            if peer:
                paired_client = next(send for send in reversed(backup_sends + runtime_filesystem_sends)
                                     if send.request == peer)
        reposted: list[WaitingReceive] | None = [] if worker_selected and paired_client is None else None
        prior = pending_retries.pop(active, None)
        if cold_i2c is not None and prior and prior["name"] == "debug_fyi" and active not in (platform_child, provider):
            prior = None
        address = int(prior["descriptor"]) + 20 if prior else 0
        interval = retry_intervals[str(prior["name"])] if prior else 1 << 29
        if partition == 10 and len(backup_sends) == 2 and active == backup_sends[-1].task:
            interval = 60 << 32
        # Reuse the bytes already supplied to the early boot board model.
        platform_selector = None
        if health_wait_reported and active == platform_child:
            platform_selector = int.from_bytes(cpu.mem_read(0xd1000001, 2), "little")
        is_exploratory_provider = health_wait_reported and active == provider
        turn = check_initial_partition(cpu, image, partitions, partition, dram_base, dram, pending, resumed=True,
                                       ready_tasks=tasks, after_client_retries=True, after_filesystem=True,
                                       filename=filenames[partition], has_shared_boot_fyi=True, pjfs_parent=pjfs_parent,
                                       pjfs_client=pjfs_client, waiting_receive=waiting_receive, i2c_inputs=i2c_inputs,
                                       inet_server=inet_server, tcpip_endpoint=tcpip_endpoint,
                                       reply_address=address, interval_q32=interval, fyi_views=fyi_views,
                                       backup_sends=backup_sends, runtime_filesystem_sends=runtime_filesystem_sends,
                                       paired_client=paired_client,
                                       waiting_receives=reposted,
                                       synthetic_sram=sram if worker_selected or is_exploratory_provider else None,
                                       health_platform=board_lookup_reported and active == health,
                                       svcsilo_board_word=svcsilo_board_word if is_exploratory_provider else None,
                                       asm_sram=asm_sram if is_exploratory_provider else None,
                                       xeplat_selector=platform_selector, platform_task=platform_child,
                                       platform_attributes=platform_attributes if platform_selector is not None else None,
                                       platform_receives=platform_receives if platform_queue_registered else None,
                                       xeplat_endpoint=platform_endpoint, root_switch_expected=active == platform_reporter,
                                       health_platform_reply=health_platform_reply if active == health else None,
                                       cold_i2c=cold_i2c if partition == 9 else None,
                                       after_health_platform_reply=cold_i2c is not None,
                                       after_rdp_reply=after_rdp_reply,
                                       svcsilo_platform_registers=svcsilo_platform_registers if active == provider and cold_i2c else None)
        events.extend(turn)
        if reposted is not None:
            replacement, = reposted
            assert (replacement.request, replacement.worker) == (waiting_receive.request, waiting_receive.worker)
            waiting_receive = replacement
        for row in turn:
            event = row["event"]
            if event == "svcsHost child activated" and row["name"] == "xeplat_service":
                assert not platform_child
                platform_child = int(row["child"])
            if event == "HEALTH MRD1000 mapping":
                assert active == health and row["physical"] == 0xd1000000
                health_selector_bound = True
            if event == "initial task entered submitted frame" and active in targets:
                assert launch_lookups[active] == launch_kinds and row["task"] == active and active not in entered
                entered.add(active)
            if event == "native InetServer transfer unpaired" and active in targets:
                assert row["task"] == active and row["server"] == inet_server and active in lookups
                transfers[active] += 1
            if event == "PJFS client reply completed" and paired_client in runtime_filesystem_sends:
                assert paired_client is not None and row["task"] == paired_client.task
                if tasks[paired_client.task] == 2:
                    assert (row["first_bytes"], row["second_bytes"]) == (16, 128)
                    stackvas_pjfs_replied = True
                if tasks[paired_client.task] == 28:
                    assert cold_i2c is not None and (row["first_bytes"], row["second_bytes"]) == (16, 0)
                    if after_rdp_reply:
                        assert any(e["event"] == "PJFS repost delivered queued RDP request"
                                   and e["client"] == paired_client.task and e["descriptor"] == paired_client.descriptor
                                   for e in events)
                        events.append(dict(event="cold RDP received reply to queued request",
                                           task=paired_client.task, worker=active, descriptor=paired_client.descriptor))
                        continue
                    cold_i2c.check_startup()
                    events.append(dict(event="cold RDP received PJFS reply after I2C startup",
                                       task=paired_client.task, worker=active))
                    after_rdp_reply = True
            if event == "cold BLACKBOX service child activated":
                assert after_rdp_reply and partition == 34 and active == row["parent"]
                compression, = (e for e in events if e["event"] == "cold BLACKBOX compression child activated")
                assert compression["parent"] == active and compression["child"] != row["child"]
                assert any(e["event"] == "runtime resource lookup reply" and e["task"] == compression["child"]
                           and e["name"] == "MRFYIRAM" and e["response_word"] == 0 for e in events)
            if event == "svcsILO filesystem header and path delivered":
                assert after_rdp_reply and active == provider and row["worker"] == waiting_receive.worker
                assert any(e["event"] == "cold BLACKBOX service child activated" for e in events)
                return events
            if event == "native BLACKBOX startup notice delivered" and cold_i2c is not None:
                samples = [entry for entry in turn if entry["event"] == "BLACKBOX boot clock sample"]
                assert active == row["task"] and partition == 34 and len(samples) == 4
                assert [(entry["pc"], entry["physical"]) for entry in samples] == [
                    (pc, 0xc0000000 + offset) for pc, (offset, _) in BLACKBOX_CLOCK_READS.items()]
                ticks = int.from_bytes(cpu.mem_read(0xc0000098, 8), "little")
                assert [entry["value"] for entry in samples] == [ticks & 0xffffffff, ticks >> 32] * 2
                compression, = (entry for entry in turn if entry["event"] == "cold BLACKBOX compression child activated")
                rdp, = (send for send in runtime_filesystem_sends if tasks[send.task] == 28)
                assert any(entry["event"] == "rdp filesystem header and path delivered" and entry["client"] == rdp.task
                           for entry in events)
                cold_i2c.check_startup()
                events.append(dict(event="cold BLACKBOX reached second startup handoff after board clock read",
                                   task=active, handler=row["handler"], compression=compression["child"],
                                   rdp_request=rdp.request, board_counter=ticks))
            if event == "xeplat queue registration reply":
                assert active == platform_child and platform_registers_read and row["response_word"] == 0
                assert platform_attributes.group == platform_attributes.reads == 3
                events.append(dict(event="exploratory cold platform queue registered", task=platform_child,
                                   attributes=platform_attributes.reads, cursor=row["cursor"]))
                platform_queue_registered = True
            if event == "xeplat registration reply":
                assert active == platform_child and platform_queue_registered and not platform_endpoint
                assert row["response_word"] == 0
                platform_endpoint = int(row["target"])
            if event == "xeplat listener waiting with reporter selected":
                assert platform_endpoint and len(platform_receives) == 1
                platform_reporter = int(row["selected"])
            if event == "PJFS reporter yielded to kernel root":
                assert active == platform_reporter and platform_endpoint and health_retry_timer
                events.extend(run_platform_retry_clock(cpu, int(row["selected"]), inet_server,
                                                       health, health_retry_timer, set(tasks)))
            if event == "xeplat request queued" and active == health:
                assert health_platform_handle and not health_platform_request and row["task"] == health
                listener, = platform_receives
                assert row["request"] in listener.waiting and row["receiver"] == listener.request
                assert row["payload_hex"] == struct.pack("<3I", 0, 0x507, 0x3043524d).hex()
                assert turn[-2]["handle"] == health_platform_handle and turn[-2]["state"] == 21
                events.append(dict(event="cold HEALTH first platform request blocked on native queue", task=health,
                                   request=row["request"], receiver=row["receiver"], queued=row["queue_depth"]))
                health_platform_request = int(row["request"])
            if event == "xeplat native platform reply copied" and row["task"] == health:
                assert health_platform_reply is None
                assert active == platform_child and row["request"] == health_platform_request
                listener, = platform_receives
                health_platform_reply = listener.last_reply
                assert health_platform_reply is not None and health_platform_reply.client == health
                events.append(dict(event="cold HEALTH made runnable after native platform reply", task=health,
                                   request=health_platform_request, worker=platform_child, resume=row["resume"]))
            if event == "xeplat listener waiting after draining requests":
                assert active == platform_child and health_platform_reply is not None
            if event != "runtime resource lookup reply":
                continue
            name, status = row["name"], row["response_word"]
            if active == health and name == "BLACKBOX" and health_platform_reply is not None:
                reads = [entry["offset"] for entry in turn if entry["event"] == "native HEALTH platform reply word read"]
                assert reads == [0, 4, 8, 12, 16] and status == 138
                events.append(dict(event="cold HEALTH consumed native platform reply and looked up BLACKBOX",
                                   task=health, request=health_platform_request, words=len(reads), status=status))
                health_platform_reply = None
                retry_intervals["BLACKBOX"] = 1 << 29
                i2c_parent, = (task for task, owner in tasks.items() if filenames[owner] == "i2c.elf")
                cold_i2c = ColdI2cStartup(i2c_parent)
            if active == health and name == "xeplat_service" and status == 0:
                assert platform_endpoint and row["target"] == platform_endpoint
                listener, = platform_receives
                assert int.from_bytes(cpu.mem_read(platform_endpoint + 16, 4), "little") == listener.server
                assert int.from_bytes(cpu.mem_read(listener.worker + 0x158, 4), "little") == 21
                events.append(dict(event="cold HEALTH acquired published platform endpoint", task=health,
                                   handle=row["handle"], target=platform_endpoint, listener=listener.worker,
                                   board_counter=int.from_bytes(cpu.mem_read(0xc0000098, 8), "little")))
                assert not health_platform_handle
                health_platform_handle = int(row["handle"])
            if active == platform_child and name == "MRD1000":
                assert platform_activation_reported and not platform_first_lookup_reported and turn[0]["entry"] == 0x1125c
                assert status == 0 and row["target"] == health_selector_reference
                events.append(dict(event="cold platform task dispatched and acquired board region",
                                   task=platform_child, entry=turn[0]["entry"], handle=row["handle"],
                                   target=health_selector_reference))
                platform_first_lookup_reported = True
            if active == platform_child and name == "MR800F0":
                assert platform_first_lookup_reported and not platform_second_lookup_reported and status == 0
                events.append(dict(event="cold platform task acquired second board region",
                                   task=platform_child, name=name, handle=row["handle"], target=row["target"]))
                platform_second_lookup_reported = True
            if active == platform_child and name == "MRC0000":
                assert platform_second_lookup_reported and not platform_board_regions_acquired and status == 0
                events.append(dict(event="cold platform task acquired third board region",
                                   task=platform_child, name=name, handle=row["handle"], target=row["target"]))
                platform_board_regions_acquired = True
            if active == platform_child and name == "debug_fyi" and not platform_registers_read:
                assert health_wait_reported and platform_board_regions_acquired and status == 138
                reads = [entry["physical"] for entry in turn if entry["event"] == "synthetic xeplat register read"]
                assert reads == [0xd1000002, 0xd1000001, 0x800f0008, 0xc00000a0]
                platform_registers_read = True
            if active == provider and name == "MRSRAM_ASM":
                assert platform_registers_read and status == 0 and svcsilo_board_word is not None
                semaphore, = (entry for entry in turn if entry["event"] == "native svcsILO semaphore acquire")
                events.append(dict(event="exploratory cold platform board reads completed", task=platform_child,
                                   svcsilo=provider, sram_target=row["target"], semaphore=semaphore["handle"]))
            if name in retry_intervals and status == 138 and (active != platform_child or row is turn[-1]):
                pending_retries[active] = row
            if active in targets and name == CLIENT_SERVICE:
                assert status == 0 and row["target"] == tcpip_endpoint and active not in lookups
                lookups.add(active)
            if active not in targets:
                continue
            if name == "MR80000":
                assert active in entered and status == 0 and active not in board_references
                board_references[active] = int(row["target"])
            if name == "MR802F0" and active == provider:
                assert status == 0 and not svcsilo_mr802f0
                svcsilo_mr802f0 = int(row["target"])
            if name == "MRD1000" and active == health:
                assert status == 0 and not health_selector_reference
                health_selector_reference = int(row["target"])
            for kind in launch_kinds:
                if name == f"__{kind}_{filenames[partition]}":
                    assert status == 138 and transfers[active] == 3
                    observed = launch_lookups[active]
                    assert kind == launch_kinds[len(observed)]
                    observed.append(kind)
                    break
        if not launch_reported and all(observed == launch_kinds for observed in launch_lookups.values()):
            events.append(dict(event="cold HEALTH and svcsILO launch resource lookups complete", health=health,
                               svcsilo=provider, inet_server=inet_server, endpoint=tcpip_endpoint,
                               health_transfers=transfers[health], svcsilo_transfers=transfers[provider]))
            launch_reported = True
        if not board_lookup_reported and board_references.keys() == targets:
            assert board_references[health] == board_references[provider]
            events.append(dict(event="cold HEALTH and svcsILO reached first board resource", health=health,
                               svcsilo=provider, resource="MR80000", target=board_references[health]))
            board_lookup_reported = True
        if not platform_activation_reported and health_selector_bound and platform_child and svcsilo_mr802f0:
            events.append(dict(event="cold platform task activated during board setup", health=health, svcsilo=provider,
                               platform_child=platform_child, svcsilo_mr802f0=svcsilo_mr802f0))
            platform_activation_reported = True
        if not health_wait_reported and platform_board_regions_acquired and stackvas_pjfs_replied and active == health and prior:
            assert prior["name"] == "xeplat_service"
            switch = turn[-1]
            assert switch["event"] == "native task switch" and (switch["operation"], switch["state"]) == (153, 21)
            events.append(dict(event="cold HEALTH waiting for platform service after board lookups",
                               task=health, platform_child=platform_child, next_task=switch["next_task"],
                               timer=switch["handle"], remaining_q32=interval))
            if svcsilo_board_word is None:
                return events
            health_wait_reported = True
            health_namespace = int.from_bytes(cpu.mem_read(health + 0x78, 4), "little")
            health_retry_timer = local_slot(cpu, health_namespace, int(switch["handle"]))
            assert int.from_bytes(cpu.mem_read(health_retry_timer, 4), "little") == int(switch["handle"]) << 6 | 7
            asm_sram = ctypes.create_string_buffer(0x8000)
            retry_intervals["debug_fyi"] = 1 << 29
            events.append(dict(event="exploratory svcsILO startup register input",
                               physical=0x802f002c, value=svcsilo_board_word))
    raise AssertionError(f"Cold startup did not deliver the svcsILO directory request. Last event was {events[-1]!r}")


def check_runtime_retries(cpu: Uc, image: bytes, partitions: int, dram_base: int,
                          dram: ctypes.Array[ctypes.c_char], tasks: dict[int, int],
                          pending: dict[int, PendingReply], clients: list[ClientSend],
                          health: int, pjfs_parent: int, pjfs_client: int,
                          waiting_receive: WaitingReceive, sram: SyntheticSram,
                          i2c_inputs: tuple[int, int] | None, dhcp_counter: int | None = None, xeplat_selector: int | None = None,
                          explore_health_to: HealthStartupBoundary | None = None) -> list[dict[str, int | str]]:
    """Follow the scheduled clients through their lookups, deadlines and HEALTH's repeated request."""
    def word(address: int) -> int:
        return int.from_bytes(cpu.mem_read(address, 4), "little")

    filenames = launch_filenames(image)
    timeout_complete = False
    platform_started = False
    backup_sends: list[ClientSend] = []
    rom_sends: list[ClientSend] = []
    fyi_views: dict[int, FyiRegion] = {}
    xeplat_endpoint = 0
    platform_receives: list[PlatformReceive] = []

    def run(task: int, reply_address: int = 0, counter: int = 10067500,
            observe_tcpip_retry: bool = False, vsp_timeout: bool = False, expect_idle: bool = False, platform_retry: bool = False, reposted: list[WaitingReceive] | None = None,
            armed_handle: int = 0, interval_q32: int = 1 << 29, collect_sends: list[ClientSend] | None = None,
            readings_lookup: tuple[str, int, int] | None = None,
            register_readings_bmc: bool = False,
            lookup_health_service: bool = False) -> list[dict[str, int | str]]:
        assert task == word(0x203b5b4c)
        paired_client = None
        if task == waiting_receive.worker:
            peer = word(waiting_receive.request + 40)
            paired_client = next((send for send in reversed(backup_sends + rom_sends) if send.request == peer), None)
        return check_initial_partition(cpu, image, partitions, tasks[task], dram_base, dram, pending,
                                       resumed=True, ready_tasks=tasks, after_client_retries=True,
                                       after_filesystem=True, filename=filenames[tasks[task]], waiting_receive=waiting_receive, waiting_receives=reposted, i2c_inputs=i2c_inputs, dhcp_counter=dhcp_counter, xeplat_selector=xeplat_selector, xeplat_endpoint=xeplat_endpoint,
                                       platform_receives=platform_receives,
                                       fyi_views=fyi_views, paired_client=paired_client, collect_sends=collect_sends,
                                       backup_sends=backup_sends, synthetic_sram=sram if task == waiting_receive.worker else None,
                                       pjfs_parent=pjfs_parent, pjfs_client=pjfs_client, reply_address=reply_address,
                                       runtime_counter=counter, observe_tcpip_retry=observe_tcpip_retry, vsp_timeout=vsp_timeout, expect_idle=expect_idle, armed_handle=armed_handle, health_platform=platform_started and task == health,
                                       retry_witness=witness if task == health and not timeout_complete else None, platform_retry=platform_retry,
                                       interval_q32=interval_q32,
                                       explore_health_to=explore_health_to if task == health else None,
                                       readings_lookup=readings_lookup, register_readings_bmc=register_readings_bmc,
                                       lookup_health_service=lookup_health_service)

    def health_queue_position(expected_ahead: int, expected_runnable: int = 48) -> dict[str, int | str]:
        """Walk the native priority-127 queue from the selected task to the recorded tail."""
        queue = word(0x203b5b48)
        assert queue == word(0x200c2e24) + 127 * 16
        current = word(queue)
        assert current == word(0x203b5b4c) and word(current + 0xa0) == queue
        ordered: list[int] = []
        previous = 0
        while current:
            assert current in tasks and current not in ordered and word(current + 0xa8) == previous
            assert word(current + 0x158) == 0 and word(current + 0xac) == 127
            ordered.append(current)
            previous, current = current, word(current + 0xa4)
        assert previous == word(queue + 4) and len(ordered) == expected_runnable and ordered.index(health) == expected_ahead
        return dict(event="HEALTH ready queue position", queue=queue, health=health, selected=ordered[0],
                    tail=previous, priority=127, runnable=len(ordered), ahead=expected_ahead)

    events: list[dict[str, int | str]] = []
    witness = RetryWitness()
    replies: dict[int, int] = {}
    waiters: dict[int, tuple[int, int]] = {}
    for client in clients:
        turn = run(client.task)
        reply = turn[-1]
        assert reply["event"] == "runtime resource lookup reply" and reply["response_word"] == 138
        if reply["name"] == CLIENT_SERVICE:
            replies[client.task] = int(reply["descriptor"]) + 20
        else:
            assert reply["name"] == f"__args_{filenames[tasks[client.task]]}"
        events.extend(turn)
    for client in clients:
        turn = run(client.task, replies.get(client.task, 0))
        if client.task in replies:
            assert turn[-1]["operation"] == 153 and turn[-1]["state"] == 21
            waiters[client.task] = struct.unpack("<II", cpu.mem_read(client.task + 24, 8))
        else:
            assert turn[-1]["name"] == f"__env_{filenames[tasks[client.task]]}"
        events.extend(turn)
    assert len(waiters) == 34 and health in waiters
    # The earlier deferred event must be processed before the clients' 125 ms deadline.
    for elapsed in (62500, 125000):
        events.extend(check_retry_deadline(cpu, waiters, 1 << 28))
        task = word(0x203b5b4c)
        turn = run(task, counter=10067500 + elapsed)
        events.extend(turn)
        assert word(0x203b5b54) == 0
        runnable = sum(word(owner + 0x158) == 0 for owner in waiters)
        assert runnable == (0 if elapsed == 62500 else len(waiters))
        events.append(dict(event="runtime timer processing", elapsed_us=elapsed, runnable=runnable,
                           health=health, health_state=word(health + 0x158)))
    for _ in range(len(tasks)):
        task = word(0x203b5b4c)
        turn = run(task, counter=10192500)
        events.extend(turn)
        if task == health:
            assert turn[-1]["name"] == CLIENT_SERVICE and turn[-1]["descriptor"] + 20 == replies[health]
            assert [row["lookup_status"] for row in witness.controls] == [138, 5, 138, 138]
            break
    else:
        raise AssertionError("scheduler did not resume HEALTH after its runtime timer")
    for _ in range(len(tasks)):
        task = word(0x203b5b4c)
        turn = run(task, counter=10192500)
        events.extend(turn)
        if turn[-1]["event"] == "FSS registration reply":
            break
        assert turn[-1]["event"] == "runtime resource lookup reply"
    else:
        raise AssertionError("scheduler did not reach the FSS registration")
    service_waiters: set[int] = set()
    health_blocked = False
    i2c_reference = 0
    backup_delivered = False
    backup_replied = False
    def answer_backup() -> int:
        """Complete the latest paired request and wait for another PJFS client."""
        nonlocal waiting_receive
        worker = waiting_receive.worker
        turn = run(worker, counter=10192500)
        assert turn[-1]["event"] == "PJFS client reply completed" and turn[-1]["task"] == backup_sends[-1].task
        events.extend(turn)
        assert word(0x203b5b4c) == worker
        reposted: list[WaitingReceive] = []
        turn = run(worker, counter=10192500, reposted=reposted)
        next_receive, = reposted
        assert (next_receive.request, next_receive.worker) == (waiting_receive.request, worker)
        waiting_receive = next_receive
        assert (turn[-1]["operation"], turn[-1]["state"]) == (56, 21)
        assert any(row.get("operation") == 59 and row.get("handle") == 89 and row["status"] == 0 for row in turn)
        events.extend(turn)
        return word(0x203b5b4c)

    for _ in range(len(tasks) * 2):
        task = word(0x203b5b4c)
        if task == waiting_receive.worker:
            assert i2c_inputs is not None and backup_delivered and len(backup_sends) == 1 and not backup_replied
            selected = answer_backup()
            assert tasks[selected] == 13
            backup_replied = True
            continue
        previous = next(row for row in reversed(events) if row.get("task") == task and
                        row["event"] in ("runtime resource lookup reply", "native task switch"))
        name = previous.get("name")
        reads_reply = name in (CLIENT_SERVICE, "xeplat_service", "uefi_api", "iLOEvents", "debug_fyi")
        address = int(previous["descriptor"]) + 20 if reads_reply else 0
        turn = run(task, address, counter=10192500, platform_retry=tasks[task] == 14 and name == "xeplat_service",
                   interval_q32=(5 << 32) if name == "iLOEvents" else (1 << 29))
        events.extend(turn)
        if task == health:
            assert address == replies[health] and turn[-1]["event"] == "native task switch"
            assert (turn[-1]["handle"], turn[-1]["operation"], turn[-1]["state"]) == (66, 153, 21)
            assert struct.unpack("<II", cpu.mem_read(health + 24, 8)) == waiters[health]
            assert witness.attempts == [80, 79]
            health_blocked = True
        if name in ("xeplat_service", "uefi_api"):
            partition = tasks[task]
            assert (partition, name) in ((4, "xeplat_service"), (14, "xeplat_service"), (18, "uefi_api"),
                                         (38, "xeplat_service"), (9, "xeplat_service"))
            assert (turn[-1]["event"], turn[-1]["state"], turn[-1]["operation"]) == ("native task switch", 21, 153)
            armed, = [row for row in turn if row["event"] == "runtime lookup timer armed"]
            assert armed["handle"] == turn[-1]["handle"] and armed["remaining_q32"] == 1 << 29
            service_waiters.add(partition)
        if turn[-1].get("name") == "MR80200":
            assert (tasks[task], name) in ((22, "MRFYIRAM"), (9, "MR80000")) and turn[-1]["response_word"] == 0
        if turn[-1].get("name") == "MRC0000":
            assert turn[-1]["response_word"] == 0
            namespace = word(task + 0x78)
            if tasks[task] == 9:
                assert name == "MR800F0" and tasks[word(0x203b5b4c)] == 10
                i2c_reference = word(local_slot(cpu, namespace, 50) + 32)
            else:
                assert tasks[task] == 22 and name == "MR80200" and i2c_reference
                assert word(local_slot(cpu, namespace, 51) + 32) == i2c_reference
                events.append(dict(event="shared MRC0000 object", task=task, handle=51, object=i2c_reference))
        if turn[-1]["event"] == "backup filesystem header and path delivered":
            assert tasks[task] == 10 and health_blocked
            if not backup_delivered:
                assert name == "MRFYIRAM" and service_waiters == {4, 14, 18}
            else:
                assert backup_replied and len(backup_sends) == 2
            backup_delivered = True
        if turn[-1].get("name") in ("iLOEvents", "debug_fyi"):
            assert backup_replied and turn[-1]["response_word"] == 138
        fss_wait = name == "iLOEvents"
        if fss_wait:
            assert backup_replied and tasks[task] == 13 and len(backup_sends) == 2
            assert (turn[-1]["operation"], turn[-1]["handle"], turn[-1]["state"]) == (153, 47, 21)
            assert tasks[word(0x203b5b4c)] == 22
        rom_started = name == "debug_fyi"
        if rom_started:
            assert fyi_views[task].reads == [(32, 4, 0)] and not fyi_views[task].writes
            assert [r["name"] for r in turn if r["event"] == "romchf child activated"] == [
                "romchf_daemon", "romchf_service_TASK", "romchf_service_MON"]
            assert (turn[-1]["handle"], turn[-1]["operation"], turn[-1]["state"]) == (4, 98, 5)
            assert i2c_inputs is not None
            if i2c_inputs[1] <= 5:
                i2c_task = word(0x203b5b4c)
                assert tasks[i2c_task] == 9
                following = run(i2c_task, counter=10192500)
                assert (following[-1]["name"], following[-1]["response_word"]) == ("xeplat_service", 138)
                events.extend(following)
            assert word(0x203b5b4c) == waiting_receive.worker and len(backup_sends) == 2
            selected = answer_backup()
            activations = [row for row in turn if row["event"] == "romchf child activated"]
            for child, resource in zip(activations, ("debug_fyi", "debug_fyi", "iLOEvents"), strict=True):
                assert selected == child["child"] and tasks[selected] == 22
                assert word(selected + 28) == child["entry"] and word(selected + 0x78) == word(task + 0x78)
                # All three children share the parent's mapping. Track each child's accesses separately.
                fyi_views[selected] = replace(fyi_views[task], reads=[], writes=[], last_lookup=None)
                child_turn = run(selected, counter=10192500)
                reply = child_turn[-1]
                assert (reply["event"], reply["task"], reply["name"], reply["response_word"]) == (
                    "runtime resource lookup reply", selected, resource, 138)
                events.extend(child_turn)
                selected = word(0x203b5b4c)
            if i2c_inputs[1] <= 5:
                assert selected == i2c_task and health_blocked
                fss, = [owner for owner, partition in tasks.items() if partition == 13]
                wake = next(r for r in reversed(events) if r["event"] == "runtime lookup timer armed" and r["task"] == health)
                later = next(r for r in reversed(events) if r["event"] == "runtime lookup timer armed" and r["task"] == fss)

                def time_q32(address: int) -> int:
                    seconds, fraction = struct.unpack("<II", cpu.mem_read(address, 8))
                    return (seconds << 32) + fraction

                now = time_q32(0x200ef3dc)
                deadline = time_q32(int(wake["record"]) + 32)
                fss_deadline = time_q32(int(later["record"]) + 32)
                assert deadline - now == 1 << 29 and fss_deadline - now == 5 << 32
                events.extend(check_retry_deadline(cpu, {health: waiters[health]}, deadline - now))
                resume = run(i2c_task, int(following[-1]["descriptor"]) + 20, counter=10317500)
                events.extend(resume)
                assert (resume[-1]["operation"], resume[-1]["handle"], resume[-1]["state"]) == (70, 47, 0)
                next_task = word(0x203b5b4c)
                assert tasks[next_task] == 10 and time_q32(0x200ef3dc) == deadline
                assert word(0x203b5b54) == 0 and word(health + 0x158) == 0 and word(fss + 0x158) == 21
                assert struct.unpack("<II", cpu.mem_read(health + 24, 8)) == waiters[health]
                assert witness.attempts == [80, 79]
                events.append(dict(event="second HEALTH retry deadline processed", health=health, timer=wake["record"],
                                   health_state=0, selected=next_task, fss_state=21, fss_remaining_q32=fss_deadline - deadline))
                events.append(health_queue_position(23))
                backup_turn = run(next_task, counter=10317500, interval_q32=60 << 32)
                assert (backup_turn[-1]["operation"], backup_turn[-1]["handle"], backup_turn[-1]["state"]) == (153, 47, 21)
                assert [r["offset"] for r in backup_turn if r["event"] == "backup filesystem reply read"] == [0, 8]
                assert [r["name"] for r in backup_turn if r["event"] == "backup child activated"] == ["backup_service"]
                assert fyi_views[next_task].reads == [(48, 4, 0)] and not fyi_views[next_task].writes
                events.extend(backup_turn)
                events.append(health_queue_position(22))
                daemon = int(activations[0]["child"])
                assert word(0x203b5b4c) == daemon
                lookup = next(r for r in reversed(events) if r["event"] == "runtime resource lookup reply" and r["task"] == daemon)
                assert lookup["name"] == "debug_fyi"
                daemon_turn = run(daemon, int(lookup["descriptor"]) + 20, counter=10317500, collect_sends=rom_sends)
                assert daemon_turn[-1]["event"] == "romchf filesystem header and path delivered"
                assert daemon_turn[-1]["selected"] == activations[1]["child"] and word(health + 0x158) == 0
                events.extend(daemon_turn)
                events.append(health_queue_position(21))
                service = int(activations[1]["child"])
                lookup = next(r for r in reversed(events) if r["event"] == "runtime resource lookup reply" and r["task"] == service)
                service_turn = run(service, int(lookup["descriptor"]) + 20, counter=10317500)
                assert service_turn[-1]["event"] == "romchf queue registration reply" and lookup["name"] == "debug_fyi"
                events.extend(service_turn)
                events.append(health_queue_position(20))
                monitor = int(activations[2]["child"])
                assert word(0x203b5b4c) == monitor
                lookup = next(r for r in reversed(events) if r["event"] == "runtime resource lookup reply" and r["task"] == monitor)
                assert lookup["name"] == "iLOEvents"
                monitor_turn = run(monitor, int(lookup["descriptor"]) + 20, counter=10317500)
                assert (monitor_turn[-1]["operation"], monitor_turn[-1]["handle"], monitor_turn[-1]["state"]) == (153, 87, 21)
                timer_record = local_slot(cpu, word(monitor + 0x78), 87)
                assert time_q32(timer_record + 32) - time_q32(0x200ef3dc) == 5 << 32
                events.extend(monitor_turn)
                events.append(health_queue_position(19, 47))
                peers = set()
                for _ in range(19):
                    peer = word(0x203b5b4c)
                    assert peer != health and peer not in peers
                    peers.add(peer)
                    peer_turn = run(peer, counter=10317500)
                    if peer == i2c_task:
                        assert (peer_turn[-1]["operation"], peer_turn[-1]["handle"], peer_turn[-1]["state"]) == (153, 47, 21)
                    else:
                        assert peer_turn[-1]["event"] == "runtime resource lookup reply" and peer_turn[-1]["response_word"] == 138
                    events.extend(peer_turn)
                assert i2c_task in peers and word(0x203b5b4c) == health
                assert (cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_PC)) == waiters[health]
                events.append(health_queue_position(0, 46))
                retry = run(health, counter=10317500)
                assert retry[-1]["event"] == "runtime resource lookup reply" and retry[-1]["name"] == CLIENT_SERVICE
                assert retry[-1]["response_word"] == 138 and witness.attempts == [80, 79, 78]
                events.extend(retry)
                events.append(dict(event="third HEALTH lookup completed", task=health, counter=witness.attempts[-1],
                                   board_counter=word(0xc0000098), descriptor=retry[-1]["descriptor"], response_word=138))
                backup_child, = [row for row in backup_turn if row["event"] == "backup child activated"]
                clients = set()
                while word(0x203b5b4c) != backup_child["child"]:
                    client = word(0x203b5b4c)
                    assert client != health and client not in clients and len(clients) < 24
                    clients.add(client)
                    client_turn = run(client, counter=10317500)
                    result = client_turn[-1]
                    assert (result["event"], result["name"], result["response_word"]) == (
                        "runtime resource lookup reply", CLIENT_SERVICE, 138)
                    events.extend(client_turn)
                assert len(clients) == 24 and cpu.reg_read(UC_ARM_REG_PC) == backup_child["entry"]
                registration = run(int(backup_child["child"]), counter=10317500)
                assert registration[-1]["event"] == "backup queue registration reply"
                events.extend(registration)
                assert word(0x203b5b4c) == waiting_receive.worker and len(rom_sends) == 1
                response = run(waiting_receive.worker, counter=10317500)
                prepared, = [row for row in response if row["event"] == "romchf filesystem reply prepared"]
                assert [prepared[key] for key in ("first", "second", "third", "fourth")] == [0xffffffff, 0xffffffff, 2, 28]
                result = response[-1]
                assert (result["event"], result["task"], result["second_bytes"]) == ("PJFS client reply completed", daemon, 28)
                events.extend(response)
                reposted = []
                sleep = run(waiting_receive.worker, counter=10317500, reposted=reposted)
                next_receive, = reposted
                assert (next_receive.worker, next_receive.request) == (waiting_receive.worker, waiting_receive.request)
                assert (sleep[-1]["operation"], sleep[-1]["state"]) == (56, 21)
                assert sleep[-1]["next_task"] == service and word(0x203b5b4c) == service
                events.extend(sleep)
                removal = run(service, counter=10317500)
                assert removal[-1]["event"] == "service name removal reply"
                events.extend(removal)
                lookups = {row["task"]: row for row in events if row["event"] == "runtime resource lookup reply"}
                sleepers = set()
                while health not in sleepers:
                    owner = word(0x203b5b4c)
                    assert owner not in sleepers and len(sleepers) < 19
                    sleepers.add(owner)
                    lookup = lookups[owner]
                    assert lookup["response_word"] == 138
                    assert lookup["name"] in (CLIENT_SERVICE, "xeplat_service", "uefi_api")
                    waited = run(owner, int(lookup["descriptor"]) + 20, counter=10317500)
                    assert (waited[-1]["operation"], waited[-1]["state"]) == (153, 21)
                    assert waited[-2]["event"] == "runtime lookup timer armed" and waited[-2]["remaining_q32"] == 1 << 29
                    events.extend(waited)
                assert len(sleepers) == 19 and waited[-2]["record"] == wake["record"]
                saved = struct.unpack("<II", cpu.mem_read(health + 24, 8))
                assert saved == waiters[health]
                events.extend(check_retry_deadline(cpu, {health: saved}, 1 << 29))
                owner = word(0x203b5b4c)
                resumed = run(owner, int(lookups[owner]["descriptor"]) + 20, counter=10442500)
                assert resumed[-1]["operation"] == 70 and word(0x203b5b54) == 0
                assert word(health + 0x158) == 0 and struct.unpack("<II", cpu.mem_read(health + 24, 8)) == saved
                events.extend(resumed)
                events.append(dict(event="third HEALTH retry deadline processed", health=health, timer=wake["record"],
                                   health_state=0, board_counter=word(0xc0000098), selected=word(0x203b5b4c)))
                remaining_clients = clients - {owner}
                while remaining_clients:
                    peer = word(0x203b5b4c)
                    assert peer in remaining_clients
                    remaining_clients.remove(peer)
                    waited = run(peer, int(lookups[peer]["descriptor"]) + 20, counter=10442500)
                    assert (waited[-1]["operation"], waited[-1]["state"]) == (153, 21)
                    events.extend(waited)
                assert word(0x203b5b4c) == backup_child["child"]
                removal = run(int(backup_child["child"]), counter=10442500)
                assert (removal[-1]["name"], removal[-1]["selected"]) == ("backup_service", daemon)
                events.extend(removal)
                filesystem = run(daemon, counter=10442500)
                result = filesystem[-1]
                assert (result["name"], result["response_word"]) == ("__ghs_VFSClientConnection", 138)
                assert word(0x203b5b4c) == service and word(health + 0x158) == 0
                events.extend(filesystem)
                published = run(service, counter=10442500)
                assert published[-1]["event"] == "ROM service registration reply" and published[-1]["response_word"] == 0
                events.extend(published)
                for expected_name in ("xeplat_service", CLIENT_SERVICE):
                    peer = word(0x203b5b4c)
                    assert peer in sleepers and peer != health
                    peer_turn = run(peer, counter=10442500)
                    assert (peer_turn[-1]["name"], peer_turn[-1]["response_word"]) == (expected_name, 138)
                    events.extend(peer_turn)
                assert word(0x203b5b4c) == health and (cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_PC)) == saved
                fourth = run(health, counter=10442500)
                assert (fourth[-1]["name"], fourth[-1]["response_word"]) == (CLIENT_SERVICE, 138)
                assert witness.attempts == [80, 79, 78, 77]
                events.extend(fourth)
                events.append(dict(event="fourth HEALTH lookup completed", task=health, counter=witness.attempts[-1],
                                   descriptor=fourth[-1]["descriptor"], response_word=138, board_counter=word(0xc0000098)))
                replies = {row["task"]: row for row in events if row["event"] == "runtime resource lookup reply"}
                visited = set()
                arm = resumed[-1]
                while word(0x203b5b4c) != backup_child["child"]:
                    peer = word(0x203b5b4c)
                    assert peer not in visited and len(visited) < 18
                    visited.add(peer)
                    if peer == owner:
                        assert cpu.reg_read(UC_ARM_REG_PC) == arm["resume"]
                        handle = int(arm["handle"])
                        timer = local_slot(cpu, word(peer + 0x78), handle)
                        due = time_q32(timer + 32)
                        assert due - time_q32(0x200ef3dc) == 1 << 29
                        peer_turn = run(peer, counter=10442500, armed_handle=handle)
                        assert peer_turn[-2]["record"] == timer and time_q32(timer + 32) == due
                        events.append(dict(event="preempted timer resumed", task=peer, handle=handle,
                                           record=timer, deadline_q32=due, resume=arm["resume"]))
                    else:
                        peer_turn = run(peer, counter=10442500)
                        result = peer_turn[-1]
                        assert result["event"] == "runtime resource lookup reply" and result["response_word"] == 138
                        replies[peer] = result
                    events.extend(peer_turn)
                assert owner in visited and len(visited) == 18
                publication = run(int(backup_child["child"]), counter=10442500)
                assert publication[-1]["event"] == "backup service registration reply" and publication[-1]["response_word"] == 0
                events.extend(publication)
                daemon_wait = run(daemon, int(replies[daemon]["descriptor"]) + 20, counter=10442500)
                assert daemon_wait[-2]["remaining_q32"] == 1 << 29
                assert (daemon_wait[-1]["handle"], daemon_wait[-1]["operation"], daemon_wait[-1]["state"]) == (78, 153, 21)
                events.extend(daemon_wait)
                posted = run(service, counter=10442500)
                assert (posted[-1]["operation"], posted[-1]["state"]) == (56, 21)
                events.extend(posted)
                for expected in ("xeplat_service", CLIENT_SERVICE, CLIENT_SERVICE):
                    peer = word(0x203b5b4c)
                    assert replies[peer]["name"] == expected
                    peer_wait = run(peer, int(replies[peer]["descriptor"]) + 20, counter=10442500)
                    assert peer_wait[-2]["remaining_q32"] == 1 << 29
                    assert (peer_wait[-1]["operation"], peer_wait[-1]["state"]) == (153, 21)
                    events.extend(peer_wait)
                assert peer == health and peer_wait[-2]["record"] == wake["record"]
                assert struct.unpack("<II", cpu.mem_read(health + 24, 8)) == saved
                parent_frame = struct.unpack("<II", cpu.mem_read(pjfs_parent + 24, 8))
                parent_timer = local_slot(cpu, word(pjfs_parent + 0x78), 90)
                parent_deadline = time_q32(parent_timer + 32)
                assert word(pjfs_parent + 0x158) == 21 and parent_deadline > time_q32(0x200ef3dc)
                latest = {row["task"]: row for row in events
                          if row["event"] in ("runtime resource lookup reply", "native task switch")}
                counter = 10442500
                parent_resumed = False
                armed_deadlines: dict[int, tuple[int, int]] = {}
                launch_requests: list[str] = []
                for turns in range(5500):
                    if peer == health and latest[health].get("operation") == 153:
                        assert time_q32(int(wake["record"]) + 32) - time_q32(0x200ef3dc) == 1 << 29
                        events.extend(check_retry_deadline(cpu, {health: saved}, 1 << 29))
                        counter += 125000
                    peer = word(0x203b5b4c)
                    if peer == pjfs_parent and not parent_resumed:
                        assert witness.attempts == list(range(80, 39, -1))
                        assert counter == 15067500 and time_q32(0x200ef3dc) == parent_deadline
                        assert word(pjfs_parent + 0x158) == 0
                        assert (cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_PC)) == parent_frame
                        events.append(dict(event="PJFS parent resumed during HEALTH retries", task=pjfs_parent,
                                           handle=90, deadline_q32=parent_deadline, board_counter=counter,
                                           scheduled_turns=turns, health_lookups=len(witness.attempts)))
                        parent_resumed = True
                        address, armed, interval = 0, 0, 1 << 29
                    else:
                        prior = latest[peer]
                        address = 0
                        if prior["event"] == "runtime resource lookup reply" and prior["name"] in (
                                CLIENT_SERVICE, "iLOEvents", "__ghs_VFSClientConnection", "xeplat_service", "uefi_api"):
                            address = int(prior["descriptor"]) + 20
                        armed = int(prior["handle"]) if prior.get("operation") == 70 else 0
                        interval = 5 << 32 if prior.get("name") == "iLOEvents" else 1 << 29
                    if armed:
                        assert cpu.reg_read(UC_ARM_REG_PC) == prior["resume"]
                        record, deadline = armed_deadlines.pop(peer)
                        assert record == local_slot(cpu, word(peer + 0x78), armed) and time_q32(record + 32) == deadline
                    scheduled = run(peer, address, counter=counter, armed_handle=armed, interval_q32=interval)
                    result = scheduled[-1]
                    if result["event"] == "runtime resource lookup reply":
                        if result["name"] == "MR80000":
                            assert timeout_complete and peer == health and result["response_word"] == 0
                        else:
                            assert result["response_word"] == 138
                    else:
                        assert result["event"] == "native task switch" and result["operation"] in (56, 70, 153)
                        assert result["state"] == (0 if result["operation"] == 70 else 21)
                        if result["operation"] == 70:
                            record = local_slot(cpu, word(peer + 0x78), int(result["handle"]))
                            assert word(record + 48) == 0x200ef33c
                            armed_deadlines[peer] = (record, time_q32(record + 32))
                    latest[peer] = result
                    events.extend(scheduled)
                    if peer == health and result.get("name") == "__args_health.elf":
                        assert parent_resumed and witness.attempts == list(range(80, 0, -1))
                        assert counter == 20067500
                        lengths = [row["length"] for row in scheduled if row["event"] == "HEALTH timeout diagnostic"]
                        assert lengths == [71, 34, 24, 1]
                        services = [(row["operation"], row["status"]) for row in scheduled
                                    if row["event"] == "initial task supervisor reply"]
                        assert services == [(162, 0)] * 4 + [(94, 0)]
                        events.append(dict(event="HEALTH continued after native TCP/IP timeout", task=health,
                                           board_counter=counter, health_lookups=len(witness.attempts),
                                           scheduled_turns=turns + 1, next_resource=result["name"]))
                        timeout_complete = True
                    if timeout_complete and peer == health and not platform_started:
                        launch_requests.append(str(result["name"]))
                    if peer == health and result.get("name") == "MR80000":
                        assert launch_requests == ["__args_health.elf", "__env_health.elf", "__fds_health.elf", "MR80000"]
                        frame, = [row for row in scheduled if row["event"] == "initial task entered submitted frame"]
                        assert frame["entry"] == 0x15444 and frame["stack"] == 0x157000
                        events.append(dict(event="HEALTH startup acquired platform reference", task=health,
                                           name=result["name"], handle=68, entry=frame["entry"], board_counter=counter))
                        platform_started = True
                    elif platform_started and peer == health:
                        assert (result["handle"], result["operation"], result["state"]) == (66, 153, 21)
                        assert [(row["name"], row["response_word"]) for row in scheduled
                                if row["event"] == "runtime resource lookup reply"] == [
                            ("MRD1000", 0), ("MR80200", 0), ("MRC0000", 0), ("xeplat_service", 138)]
                        assert [row["sample"] for row in scheduled if row["event"] == "synthetic i2c register input"] == [i2c_inputs[0]]
                        assert time_q32(int(wake["record"]) + 32) - time_q32(0x200ef3dc) == 1 << 29
                        reporter = int(result["next_task"])
                        slot = local_slot(cpu, word(pjfs_parent + 0x78), 87)
                        assert word(slot + 16) == reporter and word(reporter + 0x78) == word(pjfs_parent + 0x78)
                        events.append(dict(event="HEALTH platform wait selected PJFS reporter", task=health,
                                           timer=66, next_task=reporter, entry=result["pc"], priority=word(reporter + 0x90)))
                        health_frame = struct.unpack("<II", cpu.mem_read(health + 24, 8))
                        report_wait = run(reporter, counter=counter)
                        assert report_wait[-1]["event"] == "PJFS reporter entered Idle"
                        events.extend(report_wait)
                        report_timer = local_slot(cpu, word(pjfs_parent + 0x78), 91)
                        assert time_q32(report_timer + 32) - time_q32(0x200ef3dc) == 20 << 32
                        assert time_q32(int(wake["record"]) + 32) - time_q32(0x200ef3dc) == 1 << 29
                        counter += 125000
                        events.append(resume_from_idle(cpu, health, reporter, counter))
                        resumed_replies: dict[int, dict[str, int | str]] = {}
                        for expected in (CLIENT_SERVICE, CLIENT_SERVICE, CLIENT_SERVICE, "xeplat_service"):
                            selected = word(0x203b5b4c)
                            assert (selected == health) == (expected == "xeplat_service")
                            if selected == health:
                                assert (cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_PC)) == health_frame
                            after_idle = run(selected, counter=counter)
                            assert (after_idle[-1]["name"], after_idle[-1]["response_word"]) == (expected, 138)
                            resumed_replies[selected] = after_idle[-1]
                            events.extend(after_idle)
                        events.append(dict(event="HEALTH repeated platform lookup after Idle", task=health,
                                           name="xeplat_service", board_counter=counter, response_word=138))
                        while (selected := word(0x203b5b4c)) not in resumed_replies:
                            assert selected in tasks and selected != reporter
                            lookup = run(selected, counter=counter)
                            result = lookup[-1]
                            assert result["event"] == "runtime resource lookup reply" and result["response_word"] == 138
                            resumed_replies[selected] = result
                            events.extend(lookup)
                        for selected, lookup_reply in resumed_replies.items():
                            assert selected == word(0x203b5b4c)
                            interval = (5 << 32) if lookup_reply["name"] == "iLOEvents" else (1 << 29)
                            parent_wait = selected == pjfs_parent
                            assert parent_wait == (lookup_reply["name"] == "iLOEvents")
                            wait = run(selected, int(lookup_reply["descriptor"]) + 20, counter=counter,
                                       interval_q32=interval, expect_idle=parent_wait)
                            assert wait[-2]["remaining_q32"] == interval
                            if parent_wait:
                                assert wait[-1]["event"] == "PJFS parent entered Idle" and wait[-1]["timer"] == 90
                            else:
                                assert (wait[-1]["operation"], wait[-1]["state"]) == (153, 21)
                            events.extend(wait)
                            if selected == health:
                                assert wait[-1]["handle"] == 66 and wait[-2]["record"] == wake["record"]
                                assert time_q32(int(wake["record"]) + 32) - time_q32(0x200ef3dc) == 1 << 29
                                events.append(dict(event="HEALTH rearmed platform retry after Idle", task=health,
                                                   timer=66, board_counter=counter, responding_tasks=len(resumed_replies)))
                        assert selected == pjfs_parent and word(health + 0x158) == 21
                        assert time_q32(int(wake["record"]) + 32) - time_q32(0x200ef3dc) == 1 << 29
                        assert time_q32(parent_timer + 32) - time_q32(0x200ef3dc) == 5 << 32
                        counter += 125000
                        events.append(resume_from_idle(cpu, health, reporter, counter))
                        events.append(dict(event="second Idle wake during HEALTH platform retry", task=health,
                                           parent=pjfs_parent, reporter=reporter, board_counter=counter))
                        previous_attempt: int | None = None
                        def advance_platform_retries(deadline: int) -> None:
                            """Run complete native lookup and wait rounds up to a measured callback boundary."""
                            nonlocal counter, previous_attempt
                            while counter < deadline:
                                lookups: dict[int, dict[str, int | str]] = {}
                                while (selected := word(0x203b5b4c)) not in lookups:
                                    assert selected in tasks and word(selected + 0x90) == 127
                                    if selected == health:
                                        assert (cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_PC)) == health_frame
                                    round_turn = run(selected, counter=counter, observe_tcpip_retry=tasks[selected] == 17)
                                    if tasks[selected] == 17:
                                        attempt, = [r for r in round_turn if r["event"] == "svcsHost TCP/IP retry counter"]
                                        remaining_attempts = int(attempt["remaining"])
                                        assert 1 <= remaining_attempts <= 80
                                        assert previous_attempt is None or remaining_attempts == previous_attempt - 1
                                        previous_attempt = remaining_attempts
                                    reply = round_turn[-1]
                                    assert reply["event"] == "runtime resource lookup reply" and reply["response_word"] == 138
                                    lookups[selected] = reply
                                    events.extend(round_turn)
                                assert lookups[health]["name"] == "xeplat_service"
                                provider, = [task for task in lookups if tasks[task] == 17]
                                assert lookups[provider]["name"] == CLIENT_SERVICE
                                for selected, reply in lookups.items():
                                    assert selected == word(0x203b5b4c)
                                    interval = (5 << 32) if reply["name"] == "iLOEvents" else (1 << 29)
                                    last_runnable = word(selected + 0xa4) == 0 and word(selected + 0xa8) == 0
                                    round_turn = run(selected, int(reply["descriptor"]) + 20, counter=counter,
                                               interval_q32=interval, expect_idle=last_runnable)
                                    terminal = round_turn[-1]
                                    timer_handle = int(terminal["timer"] if last_runnable else terminal["handle"])
                                    timer_slot = local_slot(cpu, word(selected + 0x78), timer_handle)
                                    assert word(timer_slot) == (timer_handle << 6) | 7 and word(timer_slot + 48) == 0x200ef33c
                                    assert time_q32(timer_slot + 32) - time_q32(0x200ef3dc) == interval, (counter, tasks[selected], terminal)
                                    if last_runnable:
                                        assert round_turn[-1]["event"] == "timer waiter entered Idle"
                                    else:
                                        assert (round_turn[-1]["operation"], round_turn[-1]["state"]) == (153, 21)
                                    events.extend(round_turn)
                                assert last_runnable and word(health + 0x158) == 21
                                assert time_q32(int(wake["record"]) + 32) - time_q32(0x200ef3dc) == 1 << 29
                                counter += 125000
                                events.append(resume_from_idle(cpu, health, reporter, counter))
                                events.append(dict(event="platform retry round through Idle", task=health,
                                                   responding_tasks=len(lookups), last_waiter=selected, provider=provider, board_counter=counter))

                        advance_platform_retries(22567500)
                        prior_turns = {r["task"]: r for r in events if r["event"] in (
                            "runtime resource lookup reply", "native task switch", "timer waiter entered Idle",
                            "PJFS parent entered Idle", "PJFS reporter entered Idle")}
                        vsp_requests: list[str] = []
                        for _ in range(2 * len(tasks) + 16):
                            selected = word(0x203b5b4c)
                            prior = prior_turns[selected]
                            address = 0
                            if prior.get("name") in (CLIENT_SERVICE, "xeplat_service", "__ghs_VFSClientConnection", "uefi_api", "iLOEvents"):
                                address = int(prior["descriptor"]) + 20
                            interval = (5 << 32) if prior.get("name") == "iLOEvents" else (1 << 29)
                            solitary = word(selected + 0xa4) == 0 and word(selected + 0xa8) == 0
                            scheduled = run(selected, address, counter=counter, interval_q32=interval, expect_idle=solitary,
                                            vsp_timeout=tasks[selected] == 16 and not vsp_requests,
                                            observe_tcpip_retry=tasks[selected] == 17)
                            events.extend(scheduled)
                            terminal = scheduled[-1]
                            prior_turns[selected] = terminal
                            if tasks[selected] == 17 and terminal.get("name") == CLIENT_SERVICE:
                                attempt, = [r for r in scheduled if r["event"] == "svcsHost TCP/IP retry counter"]
                                assert previous_attempt is not None and attempt["remaining"] == previous_attempt - 1
                                previous_attempt = int(attempt["remaining"])
                            if tasks[selected] == 16:
                                vsp_requests.extend(str(r["name"]) for r in scheduled if r["event"] == "runtime resource lookup reply")
                            if terminal["event"] == "timer waiter entered Idle":
                                assert tasks[selected] == 16 and solitary
                                assert vsp_requests == ["__args_vsp.elf", "__env_vsp.elf", "__fds_vsp.elf", "MRFYIRAM", "iLOEvents"]
                                assert word(selected + 0x158) == word(health + 0x158) == 21
                                timer = local_slot(cpu, word(selected + 0x78), int(terminal["timer"]))
                                assert time_q32(timer + 32) - time_q32(0x200ef3dc) == 5 << 32
                                assert time_q32(int(wake["record"]) + 32) - time_q32(0x200ef3dc) == 1 << 29
                                counter += 125000
                                events.append(resume_from_idle(cpu, health, reporter, counter))
                                assert word(selected + 0x158) == 21
                                events.append(dict(event="HEALTH runnable after VSP FYI scan", task=health, vsp=selected,
                                                   vsp_timer=terminal["timer"], board_counter=counter))
                                break
                        else:
                            raise AssertionError("VSP did not complete FYI initialization within the scheduler budget")
                        advance_platform_retries(23942500)
                        latest = {r["task"]: r for r in events if r["event"] in (
                            "runtime resource lookup reply", "native task switch", "timer waiter entered Idle")}
                        for _ in range(16 * len(tasks)):
                            owner = word(0x203b5b4c)
                            before = latest.get(owner, {})
                            interval = (5 << 32) if before.get("name") in ("iLOEvents", "TM_SVC") else (1 << 29)
                            address = 0
                            if before.get("response_word") == 138 and before.get("name") in (
                                    CLIENT_SERVICE, "xeplat_service", "__ghs_VFSClientConnection",
                                    "NetworkService", "uefi_api", "iLOEvents", "TM_SVC"):
                                address = int(before["descriptor"]) + 20
                            solitary = word(owner + 0xa4) == 0 and word(owner + 0xa8) == 0
                            scheduled = run(owner, address, counter=counter, interval_q32=interval,
                                            expect_idle=solitary, observe_tcpip_retry=tasks[owner] == 17)
                            events.extend(scheduled)
                            result = scheduled[-1]
                            latest[owner] = result
                            if explore_health_to == "blackbox" and owner == health and result.get("name") == "BLACKBOX":
                                assert result["event"] == "runtime resource lookup reply" and result["response_word"] == 138
                                return events + witness.controls
                            if explore_health_to == "device-readings" and result["event"] == "native HEALTH device readings initialized":
                                assert owner == health
                                return events + witness.controls
                            if explore_health_to in ("device-mutex", "device-mutex-lookup", "ilo-service") and result["event"] == "native HEALTH device-readings mutex registration reply":
                                assert owner == health
                                if explore_health_to != "device-mutex":
                                    prefix, = [int(row["prefix"]) for row in scheduled if row["event"] == "partition resumed with verified initial mapping"]
                                    events.append(resume_mutex_registrant(cpu, health, prefix))
                                    followup = run(health, counter=counter, readings_lookup=(READINGS_MUTEX, int(result["broker_record"]), 69))
                                    assert followup[-1]["name"] == READINGS_MUTEX and followup[-1]["target"] == result["broker_record"]
                                    events.extend(followup)
                                    if explore_health_to == "ilo-service":
                                        events.append(resume_mutex_registrant(cpu, health, prefix))
                                        registration = run(health, counter=counter, register_readings_bmc=True)
                                        assert registration[-1]["event"] == "native HEALTH device-readings BMC semaphore registration reply"
                                        events.extend(registration)
                                        target = int(registration[-1]["broker_record"])
                                        events.append(resume_mutex_registrant(cpu, health, prefix))
                                        acquired = run(health, counter=counter, readings_lookup=(READINGS_BMC_SEMAPHORE, target, 71))
                                        assert acquired[-1]["name"] == READINGS_BMC_SEMAPHORE and acquired[-1]["target"] == target
                                        events.extend(acquired)
                                        events.append(resume_mutex_registrant(cpu, health, prefix))
                                        service = run(health, counter=counter, lookup_health_service=True)
                                        assert service[-1]["name"] == HEALTH_ILO_SERVICE and service[-1]["response_word"] == 138
                                        events.extend(service)
                                        events.append(resume_mutex_registrant(cpu, health, prefix))
                                        response = int(service[-1]["descriptor"]) + 20
                                        events.extend(run(health, reply_address=response, counter=counter))
                                return events + witness.controls
                            if tasks[owner] == 17 and result.get("name") == CLIENT_SERVICE:
                                attempt, = [r for r in scheduled if r["event"] == "svcsHost TCP/IP retry counter"]
                                assert previous_attempt is not None and attempt["remaining"] == previous_attempt - 1
                                previous_attempt = int(attempt["remaining"])
                            if result["event"] == "timer waiter entered Idle":
                                assert solitary and word(health + 0x158) == 21
                                assert time_q32(int(wake["record"]) + 32) - time_q32(0x200ef3dc) == 1 << 29
                                counter += 125000
                                events.append(resume_from_idle(cpu, health, reporter, counter))
                            if tasks[owner] == 23 and result.get("name") == "MRC0000":
                                assert result["response_word"] == 0 and previous_attempt == 4
                                events.append(dict(event="platform provider pending during peer initialization", task=health,
                                                   peer=owner, provider_remaining=previous_attempt, board_counter=counter))
                            if tasks[owner] == 23 and result.get("name") == "CONGKIMG":
                                assert result["response_word"] == 0
                                parent = word(0x203b5b4c)
                                assert tasks[parent] == 3 and latest[parent].get("name") == "MRC0000"
                                activation = run(parent, counter=counter)
                                child, = [row for row in activation if row["event"] == "DHCPv6 child activated"]
                                switch = activation[-1]
                                assert switch["next_task"] == owner and switch["state"] == 5 and child["parent"] == parent
                                events.extend(activation)
                                platform = run(owner, counter=counter)
                                assert (platform[-1]["name"], platform[-1]["response_word"]) == ("xeplat_service", 138)
                                assert word(0x203b5b4c) == child["child"]
                                events.extend(platform)
                                startup = run(int(child["child"]), counter=counter)
                                events.extend(startup)
                                if dhcp_counter is None:
                                    assert startup[-1]["event"] == "DHCPv6 child board input pending"
                                    break
                                wait = startup[-1]
                                assert wait["event"] == "DHCPv6 client timer wait" and wait["selected"] == owner
                                assert wait["remaining_q32"] == 1 << 32
                                platform_wait = run(owner, int(platform[-1]["descriptor"]) + 20, counter=counter)
                                assert platform_wait[-2]["remaining_q32"] == 1 << 29
                                control_task = int(wait["control_task"])
                                assert platform_wait[-1]["next_task"] == control_task and word(0x203b5b4c) == control_task
                                events.extend(platform_wait)
                                control = run(control_task, counter=counter, expect_idle=True)
                                assert control[-1]["event"] == "timer waiter entered Idle"
                                control_reply, = [row for row in control if row["event"] == "runtime resource lookup reply"]
                                assert (control_reply["name"], control_reply["response_word"]) == ("iLOEvents", 138)
                                events.extend(control)
                                latest.update({parent: switch, int(child["child"]): wait, owner: platform_wait[-1],
                                               control_task: control[-1]})
                                assert word(health + 0x158) == 21
                                assert time_q32(int(wake["record"]) + 32) - time_q32(0x200ef3dc) == 1 << 29
                                counter += 125000
                                events.append(resume_from_idle(cpu, health, reporter, counter))
                            if tasks[owner] == 1 and result.get("name") == "MRFYIRAM":
                                assert dhcp_counter is not None and previous_attempt == 3 and result["response_word"] == 0
                                frame, = [row for row in scheduled if row["event"] == "initial task entered submitted frame"]
                                events.append(dict(event="DVI entered application and acquired FYI", task=owner,
                                                   entry=frame["entry"], provider_remaining=previous_attempt, board_counter=counter))
                            if result["event"] in ("xeplat board input pending", "xeplat queue registration reply"):
                                assert (xeplat_selector is None) == (result["event"] == "xeplat board input pending")
                                assert dhcp_counter is not None and previous_attempt == 1
                                start, = [row for row in events if row["event"] == "svcsHost child activated"]
                                assert start["child"] == owner
                                worker_resources = [row["name"] for row in events if row.get("task") == owner
                                                    and row["event"] == "runtime resource lookup reply"]
                                expected_resources = ["MRD1000", "MR800F0", "MRC0000"]
                                if xeplat_selector is None:
                                    assert worker_resources == expected_resources
                                    break
                                assert worker_resources == expected_resources + ["debug_fyi"] * 5
                                publication = run(owner, counter=counter, expect_idle=solitary)
                                reply, = [row for row in publication if row["event"] == "xeplat registration reply"]
                                assert publication[-1]["event"] == "xeplat listener entered Idle"
                                xeplat_endpoint = int(reply["target"])
                                server = int(reply["server"])
                                assert word(server + 16) == xeplat_endpoint and word(xeplat_endpoint + 16) == server
                                events.extend(publication)
                                latest[owner] = publication[-1]
                                assert time_q32(int(wake["record"]) + 32) - time_q32(0x200ef3dc) == 1 << 29
                                counter += 125000
                                events.append(resume_from_idle(cpu, health, reporter, counter))
                            if owner == health and result.get("name") == "xeplat_service" and result["response_word"] == 0:
                                assert xeplat_endpoint and result["target"] == xeplat_endpoint
                                assert word(server + 16) == xeplat_endpoint and word(xeplat_endpoint + 16) == server
                                assert word(int(reply["task"]) + 0x158) == 21
                                events.append(dict(event="HEALTH acquired published xeplat endpoint", task=owner,
                                                   handle=result["handle"], target=xeplat_endpoint, server=server,
                                                   board_counter=counter))
                            if owner == health and result["event"] == "xeplat request queued":
                                platform, = platform_receives
                                partitions_in_order = [tasks[int(row["task"])] for row in events
                                                       if row["event"] in ("xeplat received request", "xeplat request queued")]
                                assert partitions_in_order == [47, 4, 23, 27, 49, 8]
                                assert len(platform.waiting) == 5 and word(platform.worker + 0x158) == 0
                                events.append(dict(event="HEALTH blocked on first xeplat request", task=health,
                                                   request=result["request"], receiver=platform.request,
                                                   board_counter=counter))
                                break
                        else:
                            raise AssertionError("Peer did not reach its named endpoint lookup")
                        break
                else:
                    raise AssertionError("HEALTH did not reach its platform resource lookup within the scheduler budget")
        if turn[-1]["event"] == "isolated i2c board sample" or rom_started:
            assert backup_delivered and {4, 14, 18, 38} <= service_waiters
            assert rom_started or (tasks[task] == 9 and name == "MRC0000")
            events.append(dict(event="observed HEALTH lookup counters", task=health, pc=0x1c25e08,
                               first=witness.attempts[0], second=witness.attempts[1]))
            return events + witness.controls
    raise AssertionError("scheduler did not reach the i2c board register read")


def check_initial_partition(cpu: Uc, image: bytes, partitions: int, partition: int, dram_base: int,
                            dram: ctypes.Array[ctypes.c_char],
                            pending: dict[int, PendingReply], resumed: bool = False,
                            task_pair: tuple[int, int] | None = None,
                            timer_waiters: dict[int, tuple[int, int]] | None = None,
                            ready_tasks: dict[int, int] | None = None,
                            lookups: RetryLookups | None = None,
                            after_client_retries: bool = False, published_server: int = 0,
                            synthetic_sram: SyntheticSram | None = None, queued_client: ClientSend | None = None,
                            worker_request: int = 0, waiting_worker: int = 0,
                            collect_sends: list[ClientSend] | None = None, previous_command: int = 0,
                            posix: PosixStartup | None = None, after_filesystem: bool = False, filename: str = "",
                            reply_address: int = 0, runtime_counter: int = 10067500,
                            retry_witness: RetryWitness | None = None, pjfs_parent: int = 0, pjfs_client: int = 0,
                            waiting_receives: list[WaitingReceive] | None = None,
                            waiting_receive: WaitingReceive | None = None, platform_retry: bool = False,
                            paired_client: ClientSend | None = None, armed_handle: int = 0, health_platform: bool = False, expect_idle: bool = False, observe_tcpip_retry: bool = False, vsp_timeout: bool = False,
                            i2c_inputs: tuple[int, int] | None = None, backup_sends: list[ClientSend] | None = None,
                            fyi_views: dict[int, FyiRegion] | None = None, interval_q32: int = 1 << 29, dhcp_counter: int | None = None, xeplat_selector: int | None = None,
                            xeplat_endpoint: int = 0, platform_receives: list[PlatformReceive] | None = None,
                            inet_server: int = 0, retry_waiter_priorities: dict[int, int] | None = None,
                            tcpip_endpoint: int = 0,
                            has_shared_boot_fyi: bool = False,
                            configuration_startup: PjfsConfigurationStartup | None = None,
                            explore_health_to: HealthStartupBoundary | None = None,
                            readings_lookup: tuple[str, int, int] | None = None,
                            register_readings_bmc: bool = False,
                            lookup_health_service: bool = False,
                            runtime_filesystem_sends: list[ClientSend] | None = None,
                            svcsilo_board_word: int | None = None,
                            platform_task: int = 0,
                            platform_attributes: XeplatAttributeSelection | None = None,
                            asm_sram: ctypes.Array[ctypes.c_char] | None = None,
                            root_switch_expected: bool = False,
                            health_platform_reply: PlatformReplyReceipt | None = None,
                            cold_i2c: ColdI2cStartup | None = None,
                            after_health_platform_reply: bool = False,
                            after_rdp_reply: bool = False,
                            svcsilo_platform_registers: SvcsIloStartupRegisters | None = None) -> list[dict[str, int | str]]:
    """Execute a dispatched task on its translated pages and follow synchronous supervisor calls."""
    def word(address: int) -> int:
        return int.from_bytes(cpu.mem_read(address, 4), "little")

    def object_record(handle: int) -> int:
        """Resolve a local handle through the running task's inline or paged table."""
        return local_slot(cpu, word(task + 0x78), handle)

    timer_slice = resumed and lookups is None and ready_tasks is None and timer_waiters is None and (task_pair is None or partition == 49)
    expects_reply = (partition == 49 and not resumed) or (timer_slice and bool(pending))
    # The task inherits the clock of the boot path that scheduled it.
    dispatch_counter = int.from_bytes(cpu.mem_read(0xc0000098, 8), "little")
    guest = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    guest.ctl_set_cpu_model(UC_CPU_ARM_926)
    guest.context_restore(cpu.context_save())
    task = word(0x203b5b4c)
    is_cold_platform_task = platform_attributes is not None
    assert not is_cold_platform_task or tcpip_endpoint and task == platform_task
    prefix = cpu.cpr_read(15, 0, 13, 0, 0, 0, False)
    assert prefix == word(0x200c2ec0) and prefix and prefix & 0x1ffffff == 0
    entry = guest.reg_read(UC_ARM_REG_PC)
    is_cold_uefi_task = after_health_platform_reply and partition == 46 and entry == UEFI_API_ENTRY
    is_vrd_service = after_rdp_reply and partition == 5 and entry == 0x1337c
    gpio = GpioStartupProbe() if after_rdp_reply and partition == 14 else None
    mapped_entry = 0x10000 if resumed else entry
    if resumed:
        assert entry == word(task + 28)
    regions = word(partitions + partition * 64 + 8)
    region_count = word(partitions + partition * 64 + 4)
    segment, = [word(regions + index * 32 + 16) for index in range(region_count)
                if word(regions + index * 32) == 1 and word(regions + index * 32 + 8) == mapped_entry]
    headers = struct.unpack_from("<I", image, 28)[0]
    stride = struct.unpack_from("<H", image, 42)[0]
    source = struct.unpack_from("<I", image, headers + stride * segment + 4)[0]
    descriptor = page_descriptor(cpu, prefix + mapped_entry)
    physical = descriptor & ~4095
    entry_page = bytes(cpu.mem_read(physical, 4096))
    assert descriptor & 4095 == 0xaae and entry_page == image[source:source + 4096]
    events: list[dict[str, int | str]] = [
        dict(event="partition resumed with verified initial mapping" if resumed else "dispatched entry mapping", partition=partition, task=task, prefix=prefix, entry=entry,
             physical=physical, sha256=hashlib.sha256(entry_page).hexdigest())
    ]
    if health_platform_reply is not None:
        assert partition == 8 and tcpip_endpoint
        health_platform_reply.observe_reads(cpu, guest, prefix, task, events)
    if observe_tcpip_retry:
        assert partition == 17 and resumed
        def record_attempt(machine: Uc, pc: int, size: int, data: object) -> None:
            """Read the provider task's remaining attempts at the native lookup call."""
            events.append(dict(event="svcsHost TCP/IP retry counter", task=task, pc=pc,
                               remaining=machine.reg_read(UC_ARM_REG_R6), board_counter=runtime_counter))

        guest.hook_add(UC_HOOK_CODE, record_attempt, begin=0x1c25e08, end=0x1c25e08)
    if retry_witness is not None:
        assert partition == 8
        retry_witness.observe(cpu, guest, prefix, dram_base, dram_base + ctypes.sizeof(dram))
    rom_startup = partition == 22 and bool(reply_address) and word(word(object_record(4) + 32) + 16) == task
    backup_startup = partition == 10 and bool(backup_sends) and len(backup_sends) == 2 and task == backup_sends[-1].task
    created_children: dict[int, int] = {}
    if reply_address:
        def read_result(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Identify the stock load of the exact completed reply word."""
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert pc == 0x17a3544 and size == 4 and address == prefix + reply_address
            assert machine.mem_read(address, size) == struct.pack("<I", 138)
            if partition == 22 or is_cold_platform_task:
                machine.hook_del(result_hook)
            events.append(dict(event="runtime lookup result read", task=task, pc=pc,
                               local=reply_address, response_word=138))

        result_hook = guest.hook_add(UC_HOOK_MEM_READ, read_result, begin=prefix + reply_address, end=prefix + reply_address + 3)
        if platform_retry:
            assert partition == 14

            def check_platform_retry(machine: Uc, pc: int, size: int, data: object) -> None:
                """Verify the native equality branch from the platform reply into its sleep path."""
                if pc == 0x18818c4:
                    assert events[-1]["event"] == "runtime lookup result read"
                    assert machine.mem_read(prefix + pc - 4, 8) == struct.pack("<II", 0xe35a008a, 0x0affffe4)
                    assert machine.reg_read(UC_ARM_REG_R10) == 138
                    assert machine.reg_read(UC_ARM_REG_CPSR) & (1 << 30)
                else:
                    assert pc == 0x188185c and machine.reg_read(UC_ARM_REG_R0) == 138
                events.append(dict(event="platform lookup retry branch", task=task, pc=pc))

            for pc in (0x18818c4, 0x188185c):
                guest.hook_add(UC_HOOK_CODE, check_platform_retry, begin=pc, end=pc)
    pages: dict[int, int] = {}
    kernel_pages: list[int] = []

    region: StartupRegion | None = None
    first_write: bytearray | None = None
    first_verified = False
    sender_packet: SenderPacket | None = None
    registration_page: bytearray | None = None
    copy_destination = 0
    copied = False
    copy_source_hook = None
    copy_hook = None

    def after_first_store(machine: Uc, pc: int, size: int, data: object) -> None:
        """Compare all physical bytes with the pre-store snapshot plus the observed word."""
        nonlocal first_verified
        if first_write is not None and not first_verified:
            assert region is not None and cpu.mem_read(region.physical, 4096) == first_write
            assert machine.mem_read(region.page, 4096) == first_write
            first_verified = True
            events.append(dict(event="first region store completed", pc=pc, physical=region.physical))

    filesystem_path = b""
    repost_client: ClientSend | None = None
    repost_path = b""
    configuration_resume = configuration_startup is not None and task == configuration_startup.parent
    prior_fyi_reference = configuration_startup.fyi_reference if configuration_resume else 0
    early_dhcp_board = configuration_startup is not None and partition == 3
    sram_read = bool(prior_fyi_reference)
    if configuration_resume:
        assert resumed and sram_read and cpu.reg_read(UC_ARM_REG_R0) == 0 and cpu.reg_read(UC_ARM_REG_PC) == 0x1780a28
        assert configuration_startup.result_written
        events.append(dict(event="native PJFS configuration resume", task=task, fyi_reference=prior_fyi_reference,
                           pc=cpu.reg_read(UC_ARM_REG_PC), status=0))
    fyi = fyi_views.get(task) if fyi_views is not None else None
    if fyi is not None:
        fyi.check_mapping(cpu, prefix)
        if partition == 22 and fyi.writes and fyi.labels[-1] == b"backup":
            assert fyi_views is not None and bytes(cpu.mem_read(word(task + 0xc4), word(task + 0xc8))) == b"romchf_daemon"
            fyi.verify_append(cpu, b"zlib")
            for view in fyi_views.values():
                if view.physical_record == fyi.physical_record:
                    view.labels = fyi.labels
            events.append(dict(event="ROM daemon FYI append", task=task, label="zlib", offset=68))
        if rom_startup:
            assert backup_sends is not None and len(backup_sends) == 2 and fyi_views is not None
            writer = fyi_views[backup_sends[-1].task]
            assert writer.physical_record == fyi.physical_record and writer.labels == fyi.labels + (b"backup",)
            fyi.labels = writer.labels
        if tcpip_endpoint:
            fyi.refresh_entries(cpu)
        else:
            fyi.check_labels(cpu)
    if partition == 10 and backup_sends and task == backup_sends[-1].task:
        prior = backup_sends[-1]
        assert prior.task == task and guest.reg_read(UC_ARM_REG_PC) == prior.resume
        reply_local = struct.unpack_from("<I", prior.page, prior.descriptor % 4096 + 68)[0]
        def read_backup_reply(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Record the two native loads before later stack reuse."""
            pc = machine.reg_read(UC_ARM_REG_PC)
            if pc in (0x2152c, 0x21540):
                offset, expected = (0, 0xffffffff) if pc == 0x2152c else (8, 2)
                assert address == prefix + reply_local + offset and size == 4 and machine.mem_read(address, 4) == struct.pack("<I", expected)
                events.append(dict(event="backup filesystem reply read", task=task, pc=pc, offset=offset, value=expected))
        guest.hook_add(UC_HOOK_MEM_READ, read_backup_reply, begin=prefix + reply_local, end=prefix + reply_local + 15)

    receive: ServiceReceive | None = None
    reply: ServiceReply | None = None

    def read_i2c_sample(machine: Uc, offset: int, size: int, register: int) -> int:
        """Return the explicit sample at the observed guest load from this register."""
        assert i2c_inputs is not None
        pc = machine.reg_read(UC_ARM_REG_PC)
        expected_pc, expected_offset, expected_size, physical = (
            (BOARD_REVISION_LOADS[partition], 12, 2, 0xc000000c), (0x16500, 8, 1, 0x800f0008))[register]
        assert (pc, offset, size) == (expected_pc, expected_offset, expected_size)
        events.append(dict(event="synthetic i2c register input", task=task, pc=pc, physical=physical,
                           size=size, sample=i2c_inputs[register]))
        return i2c_inputs[register]

    counter_reads: list[int] = []
    counter_state_checked = False

    def read_dhcp_counter(machine: Uc, offset: int, size: int, data: object) -> int:
        """Present one explicitly supplied sample as the two reads of the raw accessor."""
        assert dhcp_counter is not None and len(counter_reads) < 2
        index = len(counter_reads)
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert (offset, size, pc) == (0x88 + 4 * index, 4, 0x30f5c + 4 * index)
        assert machine.reg_read(UC_ARM_REG_LR) == 0x1017c
        value = (dhcp_counter >> (32 * index)) & 0xffffffff
        counter_reads.append(value)
        events.append(dict(event="synthetic DHCPv6 counter word", task=task, pc=pc,
                           physical=0xc0000000 + offset, size=size, value=value))
        return value

    def reject_i2c_write(machine: Uc, offset: int, size: int, value: int, register: int) -> None:
        """The two modeled registers support only the observed startup reads."""
        raise AssertionError(f"Unexpected i2c register write at offset {offset:#x}")

    def read_boot_board(machine: Uc, offset: int, size: int, data: object) -> int:
        """Serve the already modeled board revision and clock to a verified native reader."""
        pc = machine.reg_read(UC_ARM_REG_PC)
        accesses, label = ((BMC_BOARD_READS, "BMC boot board input") if partition == 24 else
                           (BLACKBOX_CLOCK_READS, "BLACKBOX boot clock sample"))
        if partition == 34 and pc in BLACKBOX_SERVICE_CLOCK_READS:
            accesses, label = BLACKBOX_SERVICE_CLOCK_READS, "BLACKBOX service clock sample"
        assert (offset, size) == accesses[pc]
        address = 0xc0000000 + offset
        value = int.from_bytes(cpu.mem_read(address, size), "little")
        events.append(dict(event=label, task=task, pc=pc, physical=address, size=size, value=value))
        return value

    attribute_selection = platform_attributes if platform_attributes is not None else XeplatAttributeSelection()

    def read_xeplat_board(machine: Uc, offset: int, size: int, data: object) -> int:
        """Supply the test selector bytes and the selected attribute word."""
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert xeplat_selector is not None
        if offset in (1, 2):
            assert size == 1 and pc == 0x112a8 + 4 * (2 - offset)
            value = (xeplat_selector >> (8 * (offset - 1))) & 0xff
        else:
            assert (pc, offset, size) == (0x10e3c, 0x30, 4)
            assert attribute_selection.group == attribute_selection.reads + 1
            attribute_selection.reads += 1
            value = 0
        events.append(dict(event="synthetic xeplat register read", task=task, pc=pc,
                           physical=0xd1000000 + offset, size=size, value=value))
        return value

    def select_xeplat_attributes(machine: Uc, offset: int, size: int, value: int, data: object) -> None:
        """Accept a selector store and leave the next attribute word for the paired read."""
        pc = machine.reg_read(UC_ARM_REG_PC)
        assert (pc, offset, size) == (0x10e38, 0x34, 1)
        assert value == attribute_selection.reads + 1 == attribute_selection.group + 1 and value <= 3
        attribute_selection.group = value
        events.append(dict(event="synthetic xeplat register write", task=task, pc=pc,
                           physical=0xd1000000 + offset, size=size, value=value))

    def read_xeplat_peer(machine: Uc, offset: int, size: int, physical: int) -> int:
        """Reuse the existing board inputs at the two additional proved access sites."""
        assert i2c_inputs is not None
        pc = machine.reg_read(UC_ARM_REG_PC)
        if physical == 0x800f0000:
            assert (pc, offset, size) == (0x112e4, 8, 1)
            value = i2c_inputs[1]
        else:
            assert physical == 0xc0000000 and (pc, offset, size) == (0x112ec, 0xa0, 4)
            value = word(physical + offset)
        events.append(dict(event="synthetic xeplat register read", task=task, pc=pc,
                           physical=physical + offset, size=size, value=value))
        return value

    def read_svcsilo_board(machine: Uc, offset: int, size: int, physical: int) -> int:
        """Supply the boot revision and the explicit exploratory register sample."""
        pc = machine.reg_read(UC_ARM_REG_PC)
        if physical == 0xc0000000:
            if svcsilo_platform_registers is not None and pc in SVCSILO_BOARD_COUNTER_READS:
                assert (offset, size) == (SVCSILO_BOARD_COUNTER_READS[pc], 4)
            else:
                assert (pc, offset, size) in ((0x4564c, 0xc, 2), (0x10f6c, 4, 4))
            value = int.from_bytes(cpu.mem_read(physical + offset, size), "little")
        else:
            assert physical == 0x802f0000 and (pc, offset, size) == (0x10f34, 0x2c, 4)
            assert svcsilo_board_word is not None
            value = svcsilo_board_word
        events.append(dict(event="exploratory svcsILO board read", task=task, pc=pc,
                           physical=physical + offset, size=size, value=value))
        return value

    def observe_svcsilo_board_write(machine: Uc, offset: int, size: int, value: int, physical: int) -> None:
        """Record the native store without simulating physical peripheral effects."""
        pc = machine.reg_read(UC_ARM_REG_PC)
        if physical == 0xc0000000:
            assert (pc, offset, size, value) == (0x10f74, 4, 4, 0x80000000)
        else:
            assert physical == 0x802f0000 and (pc, offset, size) == (0x10f44, 0x2c, 4)
            assert svcsilo_board_word is not None and value == 0x33810000 | (svcsilo_board_word & 0xffff)
        events.append(dict(event="exploratory svcsILO board write", task=task, pc=pc,
                           physical=physical + offset, size=size, value=value))

    platform_send: PlatformSend | None = None
    platform_reply: PlatformReply | None = None
    platform_rearming = False
    blackbox_notice: BlackboxNotification | None = None
    server = 0
    readings_probe: DeviceReadingsProbe | None = None
    readings_registration: ReadingsSemaphoreRegistration | None = None

    inet_request = 0
    shared_fyi = FyiRegion.board_bounds(cpu) if has_shared_boot_fyi else None

    def map_page(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> bool:
        """Expose an observed small-page translation using the constructor's physical DRAM."""
        nonlocal first_write, copy_destination, sram_read, inet_request
        nonlocal repost_client, repost_path
        page = address & ~4095
        current = word(0x203b5b4c)
        if gpio is not None and machine is guest and address == prefix + 0x1f000b8:
            assert current == task and access == UC_MEM_WRITE_UNMAPPED and (size, value) == (2, 0)
            gpio.map_view(cpu, guest, page)
            return True
        if cold_i2c is not None and machine is guest and page == prefix + BOARD_LOCAL:
            cold_i2c.map_register_page(cpu, guest, task, page, events)
            return True
        if svcsilo_platform_registers is not None and machine is guest and page - prefix in SVCSILO_PLATFORM_VIEWS:
            assert partition == 25 and access == UC_MEM_READ_UNMAPPED
            svcsilo_platform_registers.map_view(cpu, guest, task, page, SVCSILO_PLATFORM_VIEWS[page - prefix], events)
            return True
        if machine is guest and shared_fyi is not None and not (fyi is not None and (configuration_resume or tcpip_endpoint)):
            descriptor = page_descriptor(cpu, page)
            physical = descriptor & ~4095
            if shared_fyi[0] <= physical <= shared_fyi[1]:
                assert current == task and descriptor & 4095 == 0xff2 and access == UC_MEM_READ_UNMAPPED
                ram = physical - 0x40000000
                assert dram_base <= ram <= dram_base + ctypes.sizeof(dram) - 4096
                assert cpu.mem_read(physical, 4096) == cpu.mem_read(ram, 4096)
                guest.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + ram - dram_base)
                pages[page] = descriptor
                events.append(dict(event="shared boot FYI page mapped", task=task, partition=partition,
                                   local=page - prefix, physical=physical, first_read=address - page))
                return True
        if after_filesystem and partition == 17 and page == prefix + 0x1f14000:
            pc = machine.reg_read(UC_ARM_REG_PC)
            worker = platform_task if tcpip_endpoint else word(object_record(56) + 16)
            assert machine is guest and current == task == worker
            if is_cold_platform_task and address - page == 0x34:
                assert (access, size, pc) == (UC_MEM_WRITE_UNMAPPED, 1, 0x10e38)
                assert value == attribute_selection.group + 1
            else:
                assert (access, size, pc, address - page) == (UC_MEM_READ_UNMAPPED, 1, 0x112a8, 2)
                assert machine.reg_read(UC_ARM_REG_R5) == address - prefix
                assert machine.mem_read(prefix + pc, 4) == struct.pack("<I", 0xe5d50000)
            view = word(object_record(30) + 32)
            board_region = word(view + 48)
            assert word(view + 20) == word(task + 0x78) and word(view + 60) == 1
            assert word(view + 24) == 0x1f14000 and word(board_region) & 63 == 4
            assert struct.unpack("<2I", cpu.mem_read(board_region + 24, 8)) == (0xd1000000, 0xd1000fff)
            assert page_descriptor(cpu, page) == 0xd1000ff2
            if xeplat_selector is not None:
                guest.mmio_map(page, 4096, read_xeplat_board, None, select_xeplat_attributes, None)
                return True
            events.append(dict(event="xeplat board input pending", task=task, pc=pc, local=address - prefix,
                               physical=0xd1000002, size=size, board_counter=runtime_counter))
            return False
        if after_filesystem and partition == 17 and xeplat_selector is not None and machine is guest and (
                address in (prefix + 0x1f01008, prefix + 0x1f100a0)):
            physical = 0x800f0000 if address - page == 8 else 0xc0000000
            worker = platform_task if tcpip_endpoint else word(object_record(56) + 16)
            assert current == task == worker
            assert access == UC_MEM_READ_UNMAPPED and page_descriptor(cpu, page) == physical | 0xff2
            guest.mmio_map(page, 4096, read_xeplat_peer, physical, reject_i2c_write, 0)
            return True
        if svcsilo_board_word is not None and machine is guest:
            assert synthetic_sram is not None and synthetic_sram.filled and asm_sram is not None
            views = ((0x1000, 0xd0000000, ctypes.sizeof(asm_sram), asm_sram, "synthetic ASM SRAM"),
                     (0x8d000, 0xd000a000, synthetic_sram.size, synthetic_sram.buffer, "shared configuration SRAM"))
            for local_base, physical, length, buffer, label in views:
                if prefix + local_base <= page < prefix + local_base + length:
                    offset = page - prefix - local_base
                    descriptor = page_descriptor(cpu, page)
                    if descriptor != (physical + offset) | 0xff2:
                        continue
                    assert current == task and partition == 25
                    guest.mem_map_ptr(page, 4096, 3, ctypes.addressof(buffer) + offset)
                    pages[page] = descriptor
                    events.append(dict(event=f"exploratory svcsILO {label} page mapped", task=task,
                                       pc=machine.reg_read(UC_ARM_REG_PC), physical=physical + offset,
                                       local=local_base + offset))
                    return True
        if svcsilo_board_word is not None and machine is guest and page in (prefix + 0x1f03000, prefix + 0x1f10000):
            physical = 0x802f0000 if page == prefix + 0x1f03000 else 0xc0000000
            assert current == task and partition == 25 and access == UC_MEM_READ_UNMAPPED
            assert page_descriptor(cpu, page) == physical | 0xff2
            guest.mmio_map(page, 4096, read_svcsilo_board, physical, observe_svcsilo_board_write, physical)
            return True
        if (tcpip_endpoint and (partition in (24, 34, 40, 46) or after_rdp_reply and partition in (27, 41))
                and machine is guest and page == prefix + 0x1f10000):
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert current == task and access == UC_MEM_READ_UNMAPPED
            assert page_descriptor(cpu, page) == 0xc0000ff2
            if partition == 34 and after_health_platform_reply and (
                    pc in BLACKBOX_CLOCK_READS or pc in BLACKBOX_SERVICE_CLOCK_READS):
                assert (address - page, size) == (BLACKBOX_CLOCK_READS | BLACKBOX_SERVICE_CLOCK_READS)[pc]
                reader = read_boot_board
            else:
                first_read = 0x6fd68 if partition == 24 else BOARD_REVISION_LOADS[partition]
                assert (pc, address - page, size) == (first_read, 12, 2)
                reader = read_boot_board if partition == 24 else read_i2c_sample
            guest.mmio_map(page, 4096, reader, 0, reject_i2c_write, 0)
            return True
        if ((after_filesystem or early_dhcp_board) and (health_platform or partition in (3, 9, 22, 23))
                and page == prefix + 0x1f10000):
            pc = machine.reg_read(UC_ARM_REG_PC)
            if partition == 3 and pc == 0x30f5c:
                dhcp_client = configuration_startup.dhcp_client if early_dhcp_board else word(object_record(57) + 16)
                assert machine is guest and current == task == dhcp_client
                assert access == UC_MEM_READ_UNMAPPED and size == 4 and address == page + 0x88
                assert machine.reg_read(UC_ARM_REG_R2) == address - prefix
                assert machine.mem_read(prefix + pc, 4) == struct.pack("<I", 0xe5920000)
                view = word(object_record(26) + 32)
                physical = word(view + 48)
                assert word(view + 20) == word(task + 0x78) and word(view + 60) == 1
                assert word(physical) & 63 == 4 and word(view + 24) == 0x1f10000
                assert struct.unpack("<2I", cpu.mem_read(physical + 24, 8)) == (0xc0000000, 0xc0000fff)
                assert page_descriptor(cpu, page) == 0xc0000ff2
                if not early_dhcp_board:
                    assert fyi is not None and fyi.reads == [(32, 4, 0)] and not fyi.writes
                    fyi.check_labels(cpu)
                events.append(dict(event="DHCPv6 child board input pending", task=task, pc=pc,
                                   local=address - prefix, physical=0xc0000088, size=size))
                if dhcp_counter is None:
                    return False
                guest.mmio_map(page, 4096, read_dhcp_counter, None, reject_i2c_write, None)
                return True
            assert machine is guest and current == task and pc == {8: 0x9b808, 9: 0x37624, 22: 0x30d54, 23: 0x3f640, 3: 0x30e1c}[partition]
            assert access == UC_MEM_READ_UNMAPPED and size == 2 and address == page + 12
            assert machine.reg_read(UC_ARM_REG_R5) == address - prefix
            assert guest.mem_read(prefix + pc, 4) == struct.pack("<I", 0xe1d500b0)
            assert page_descriptor(cpu, page) == 0xc0000ff2
            assert word(device_view + 48) == device_region and word(device_view + 60) == 1
            events.append(dict(event={8: "HEALTH board register read requested", 9: "i2c board register read requested", 22: "romchf board register read requested", 23: "FUM board register read requested", 3: "DHCPv6 board register read requested"}[partition], task=task, pc=pc, local=address - prefix,
                               physical=0xc000000c, size=size))
            if i2c_inputs is None:
                return False
            guest.mmio_map(page, 4096, read_i2c_sample, 0, reject_i2c_write, 0)
            return True
        if i2c_inputs is not None and partition == 9 and page == prefix + 0x1f01000:
            assert machine is guest and current == task and access == UC_MEM_READ_UNMAPPED
            assert address == page + 8 and size == 1 and page_descriptor(cpu, page) == 0x800f0ff2
            guest.mmio_map(page, 4096, read_i2c_sample, 1, reject_i2c_write, 1)
            return True
        if (machine is cpu and (platform_send is not None or platform_reply is not None or platform_rearming)
                and machine.reg_read(UC_ARM_REG_PC) in (0x200a38a0, 0x200a38a8)):
            assert platform_receives is not None and access == UC_MEM_READ_UNMAPPED and size == 4
            platform, = platform_receives
            if platform_reply is not None:
                physical = platform_reply.backing(cpu, address)
            elif platform_rearming:
                sender = machine.reg_read(UC_ARM_REG_R7)
                assert sender in platform.waiting
                physical = platform.backing(cpu, address, platform.sends[sender], rearming=True)
            else:
                assert platform_send is not None
                physical = platform.backing(cpu, address, platform_send)
            assert dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
            cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + physical - dram_base)
            kernel_pages.append(page)
            return True
        if (machine is cpu and blackbox_notice is not None
                and machine.reg_read(UC_ARM_REG_PC) in (0x200a38a0, 0x200a38a8)):
            assert access == UC_MEM_READ_UNMAPPED and size == 4
            physical = blackbox_notice.backing(cpu, address)
            assert dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
            cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + physical - dram_base)
            kernel_pages.append(page)
            return True
        if (machine is cpu and after_rdp_reply and waiting_receives and runtime_filesystem_sends
                and current == task == waiting_receives[-1].worker and machine.reg_read(UC_ARM_REG_PC) == 0x200a38a0):
            sender = machine.reg_read(UC_ARM_REG_R7)
            receiver = waiting_receives[-1].request
            assert machine.reg_read(UC_ARM_REG_R6) == receiver and machine.reg_read(UC_ARM_REG_R9) == address
            assert word(sender + 40) == receiver and word(receiver + 40) == sender
            queued = next(client for client in reversed(runtime_filesystem_sends)
                          if client.request == sender and client.descriptor == word(sender + 36))
            assert (word(sender + 32) << 9) & 0xffffffff == queued.task
            assert word(queued.task + 0x124) == sender and word(queued.task + 0x158) == 0
            assert word(sender + 36) == address & 0x1ffffff == queued.descriptor
            assert access == UC_MEM_READ_UNMAPPED and size == 4 and page_descriptor(cpu, page) == queued.physical | 0xffe
            assert bytes(cpu.mem_read(queued.physical, 4096)) == queued.page
            repost_client = queued
            assert dram_base <= queued.physical <= dram_base + ctypes.sizeof(dram) - 4096
            cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + queued.physical - dram_base)
            kernel_pages.append(page)
            events.append(dict(event="PJFS repost read queued client descriptor", client=queued.task,
                               worker=task, request=sender, receiver=receiver, local=queued.descriptor))
            return True
        if (machine is cpu and repost_client is not None and machine.reg_read(UC_ARM_REG_PC) == 0x200b3018):
            assert waiting_receives and current == task == waiting_receives[-1].worker
            assert (access, size) == (UC_MEM_READ_UNMAPPED, 4)
            client = repost_client
            path_ptr, length = struct.unpack_from("<2I", client.page, client.descriptor % 4096 + 20)
            assert address & 0x1ffffff == path_ptr and path_ptr % 4096 + length <= 4096
            assert ready_tasks and ready_tasks[client.task] == 28 and length == 20
            descriptor = page_descriptor(cpu, page)
            physical = descriptor & ~4095
            assert descriptor & 4095 in (0xaae, 0xffe) and dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
            repost_path = bytes(cpu.mem_read(physical + path_ptr % 4096, length))
            assert repost_path == b"i:/vol0/cfg/rdp.bin\0"
            cpu.mem_map_ptr(page, 4096, 1, ctypes.addressof(dram) + physical - dram_base)
            kernel_pages.append(page)
            return True
        if machine is cpu and filesystem_path and page & ~0x1ffffff != prefix:
            assert access == UC_MEM_READ_UNMAPPED and size == 4 and waiting_receive is not None
            physical = waiting_receive.resolve_transfer(cpu, address, request, task, local)
            assert dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
            cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + physical - dram_base)
            kernel_pages.append(page)
            return True
        if machine is cpu and (reply is not None or (receive is not None and current == receive.client.task)):
            if reply is not None:
                physical = reply.backing(cpu, address)
            else:
                assert receive is not None
                physical = receive.backing(cpu, address)
            assert dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
            cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + physical - dram_base)
            kernel_pages.append(page)
            return True
        if synthetic_sram is not None and synthetic_sram.filled and partition == 12 and (
                prefix + synthetic_sram.local <= page < prefix + synthetic_sram.local + synthetic_sram.size):
            offset = page - prefix - synthetic_sram.local
            assert machine is guest and current == task
            assert page_descriptor(cpu, page) == (0xd000a000 + offset) | 0xff2
            guest.mem_map_ptr(page, 4096, 3, ctypes.addressof(synthetic_sram.buffer) + offset)
            pages[page] = page_descriptor(cpu, page)
            return True
        if fyi is not None and page == prefix + fyi.local:
            assert machine is guest and current == task and access == UC_MEM_READ_UNMAPPED
            if partition == 3 and machine.reg_read(UC_ARM_REG_PC) == 0x30c1c:
                assert (address - page, size) == (32, 4)
                if word(word(object_record(4) + 32) + 16) == task:
                    fyi.verify_lookup(cpu, b"exit")
                else:
                    assert word(object_record(57) + 16) == task and not fyi.reads and not fyi.writes
            elif backup_startup:
                slot_offset = 16 * fyi.labels.index(b"backup") if tcpip_endpoint else 48
                assert (address - page, size, machine.reg_read(UC_ARM_REG_PC)) == (slot_offset, 4, 0x1b7e8)
            elif rom_startup:
                assert (address - page, size, machine.reg_read(UC_ARM_REG_PC)) == (32, 4, 0x30bec)
            else:
                assert (address - page, size) == (4, 1)
            fyi.check_mapping(cpu, prefix)
            fyi.map_first_page(cpu, guest, page)
            pages[page] = page_descriptor(cpu, page)
            return True
        if published_server and partition == 12 and address == prefix + 0x61000:
            assert machine is guest and current == task
            assert access == UC_MEM_READ_UNMAPPED and size == 4
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert pc == 0x1782c54 and machine.reg_read(UC_ARM_REG_LR) == 0x127d0
            for offset in range(0, 0x36000, 4096):
                assert page_descriptor(cpu, page + offset) == (0xd000a000 + offset) | 0xff2
            server_handle = int.from_bytes(guest.mem_read(prefix + 0x3c09c, 4), "little")
            assert word(object_record(server_handle) + 32) == published_server
            events.append(dict(event="PJFS configuration SRAM read requested", task=task, pc=pc,
                               handle=server_handle, server=published_server, local=address - prefix,
                               physical=0xd000a000, mapped_pages=54, size=size))
            sram_read = True
            if synthetic_sram is None:
                return False
            if configuration_startup is not None:
                assert not configuration_startup.parent
                worker_handle, = [int(row["r3"]) for row in events if row.get("operation") == 24 and row["status"] == 0]
                slot = object_record(worker_handle)
                assert word(slot) == worker_handle << 6 | 6
                worker = word(slot + 16)
                assert word(worker + 0x78) == word(task + 0x78) and word(worker + 0x158) == 4
                configuration_startup.parent = task
                configuration_startup.worker_handle = worker_handle
                configuration_startup.worker = worker
            assert not synthetic_sram.filled
            synthetic_sram.expose_input(guest, prefix)
            events.append(dict(event="synthetic configuration SRAM input", fill=synthetic_sram.fill, size=synthetic_sram.size))
            return True
        if lookups is not None and current != task:
            assert machine is cpu
            physical = lookups.checked_backing(cpu, address)
            assert dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
            cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + physical - dram_base)
            kernel_pages.append(page)
            return True
        assert page & ~0x1ffffff == prefix
        if current != task and ready_tasks is not None:
            assert machine is cpu
            pc = machine.reg_read(UC_ARM_REG_PC)
            copy_loads = (0x200b2fe8, 0x200b3018)
            if after_rdp_reply and resource_lookup is not None and pc in copy_loads:
                lookup = resource_lookup
                kind, pointer, length, done = struct.unpack_from("<4I", lookup.expected, lookup.descriptor % 4096)
                assert (kind, length, done) == (65, len(lookup.packet), 0)
                assert address == prefix + pointer == machine.reg_read(UC_ARM_REG_R1)
                assert machine.reg_read(UC_ARM_REG_LR) == 0x200a7558
                assert cpu.mem_read(word(current + 0xc4), word(current + 0xc8)) == b"ResourceManager"
                assert word(task + 0x124) == request and (word(request + 32) << 9) & 0xffffffff == task
                assert pointer % 4096 + length <= 4096 and page != prefix + (lookup.descriptor & ~4095)
                pte = page_descriptor(cpu, page)
                physical = pte & ~4095
                assert pte & 4095 == 0xffe and dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
                assert guest.mem_read(address, length) == cpu.mem_read(physical + pointer % 4096, length) == lookup.packet
                cpu.mem_map_ptr(page, 4096, 1, ctypes.addressof(dram) + physical - dram_base)
                kernel_pages.append(page)
                events.append(dict(event="native lookup payload on separate stack page", task=task,
                                   partition=partition, name=lookup.name, bytes=length))
                return True
            assert pc == 0x200a38a0 or (sender_packet is not None and pc in copy_loads)
            name = b"InetServer" if current == inet_server else b"ResourceManager"
            assert bytes(cpu.mem_read(word(current + 0xc4), word(current + 0xc8))) == name
            if pc in copy_loads:
                assert sender_packet is not None and address == sender_packet.payload_address == machine.reg_read(UC_ARM_REG_R1)
                assert machine.reg_read(UC_ARM_REG_LR) == 0x200a7558 and copy_destination == 0
                assert guest.mem_read(address, len(sender_packet.payload)) == sender_packet.payload
                copy_destination = machine.reg_read(UC_ARM_REG_R0)
            else:
                sender = machine.reg_read(UC_ARM_REG_R7)
                receiver = machine.reg_read(UC_ARM_REG_R6)
                assert sender == word(task + 0x124) and (word(sender + 32) << 9) & 0xffffffff == task
                assert word(sender + 40) == receiver and word(receiver + 40) == sender
                assert (word(receiver + 32) << 9) & 0xffffffff == current
                assert address == machine.reg_read(UC_ARM_REG_R9) == prefix + word(sender + 36)
                if current == inet_server:
                    assert operation == 152 and handle != 5 and size == 4 and access == UC_MEM_READ_UNMAPPED
                    assert inet_request in (0, sender)
                    assert word(task + 0x1ec) <= address - prefix <= word(task + 0x1f0) - 16
                    physical = page_descriptor(cpu, page) & ~4095
                    assert bytes(guest.mem_read(page, 4096)) == bytes(cpu.mem_read(physical, 4096))
                    inet_request = sender
                    events.append(dict(event="native InetServer request page", partition=partition, task=task,
                                       server=current, request=sender, receive=receiver, pc=pc,
                                       address=address, physical=physical))
                elif sender_packet is None:
                    assert word(task + 0x1ec) <= address - prefix <= word(task + 0x1f0) - 16
                else:
                    assert address == sender_packet.descriptor_address
                    assert guest.mem_read(address, 16) == sender_packet.descriptor
            assert pages[page] == page_descriptor(cpu, page)
        elif current != task:
            assert machine is cpu and (current, task) == task_pair
            assert word(current + 0x78) == word(task + 0x78)
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert pc in (0x200a38a0, 0x200a38a8)
            assert any(word(owner + 0x1ec) <= (address & 0x1ffffff) < word(owner + 0x1f0)
                       for owner in task_pair)
            receiver, sender = (machine.reg_read(register) for register in (UC_ARM_REG_R6, UC_ARM_REG_R7))
            assert word(receiver + 40) == sender and word(sender + 40) == receiver
            owners = {(word(request + 32) << 9) & 0xffffffff for request in (receiver, sender)}
            assert owners == set(task_pair)
            events.append(dict(event="partition stack transfer", partition=partition, current=current, child=task, pc=pc,
                               address=address, physical=page_descriptor(cpu, page) & ~4095))
        descriptor = page_descriptor(cpu, page)
        physical = descriptor & ~4095
        assert dram_base <= physical <= dram_base + ctypes.sizeof(dram) - 4096
        if region is not None and page == region.page and machine is guest:
            assert physical == region.physical and descriptor == physical | 0xff2
            assert access == UC_MEM_WRITE_UNMAPPED and size == 4
            assert address == page + {5: 0x20c, 6: 28, 10: 0x14, 17: 0x20c, 22: 0x10c, 46: 28}[partition]
            assert machine.reg_read(UC_ARM_REG_PC) == 0x1782b98 and first_write is None
            region.verify_mapping(cpu)
            first_write = bytearray(cpu.mem_read(physical, 4096))
            struct.pack_into("<I", first_write, address - page, value)
            protection = 3
            events.append(dict(event="first region store", address=address, value=value, size=size))
        else:
            protection = {0xaae: 5, 0xffe: 3}[descriptor & 4095]
        machine.mem_map_ptr(page, 4096, protection, ctypes.addressof(dram) + physical - dram_base)
        if machine is cpu:
            kernel_pages.append(page)
        else:
            pages[page] = descriptor
        return True

    def observe_stack_copy(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Observe the manager copying a payload resident on the already mapped descriptor page."""
        nonlocal copy_destination
        if machine.reg_read(UC_ARM_REG_PC) in (0x200b2fe8, 0x200b3018):
            assert sender_packet is not None and address == sender_packet.payload_address
            assert machine.reg_read(UC_ARM_REG_R1) == address and machine.reg_read(UC_ARM_REG_LR) == 0x200a7558
            assert not copy_destination and machine.mem_read(address, len(sender_packet.payload)) == sender_packet.payload
            copy_destination = machine.reg_read(UC_ARM_REG_R0)

    def verify_copy(machine: Uc, pc: int, size: int, data: object) -> None:
        """Compare the manager's received bytes before it reuses its buffer."""
        nonlocal copied
        if copy_destination and not copied:
            assert sender_packet is not None and machine.mem_read(copy_destination, len(sender_packet.payload)) == sender_packet.payload
            copied = True
            events.append(dict(event="manager received sender payload", size=len(sender_packet.payload), pc=pc))

    reply_mapped = False
    sender_partition = None if resumed else 1
    registered = {w.request: index for index, w in pending.items()}

    def map_send(machine: Uc, pc: int, size: int, data: object) -> None:
        """Bind a captured sender descriptor when the kernel pairs it with the receiver."""
        nonlocal sender_partition
        request = machine.reg_read(UC_ARM_REG_R7)
        if request not in registered:
            return
        assert sender_partition is None
        sender_partition = registered[request]
        witness = pending[sender_partition]
        manager_request = machine.reg_read(UC_ARM_REG_R6)
        assert word(0x203b5b4c) == witness.task
        assert word(witness.request + 40) == manager_request and word(manager_request + 40) == witness.request
        manager = (word(manager_request + 32) << 9) & 0xffffffff
        assert bytes(cpu.mem_read(word(manager + 0xc4), word(manager + 0xc8))) == b"ResourceManager"
        address = machine.reg_read(UC_ARM_REG_R9)
        assert address & 0x1ffffff == witness.local == word(witness.request + 36)
        page = address & ~4095
        assert page_descriptor(cpu, page) == witness.physical | 0xffe
        assert cpu.mem_read(witness.physical, 4096) == witness.contents
        assert word(manager_request + 36) == machine.reg_read(UC_ARM_REG_R10)
        cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + witness.physical - dram_base)
        kernel_pages.append(page)
        events.append(dict(event="queued descriptor received", sender_partition=sender_partition, task=witness.task,
                           request=witness.request, receiver=manager, peer_request=manager_request,
                           local=witness.local, physical=witness.physical, pc=pc))


    def map_reply(machine: Uc, pc: int, size: int, data: object) -> None:
        """Verify the reply against the sender’s observed stack page and cursor."""
        nonlocal reply_mapped
        if sender_partition is None:
            return
        witness = pending[sender_partition]
        if machine.reg_read(UC_ARM_REG_R6) != witness.request:
            return
        assert not reply_mapped
        peer = machine.reg_read(UC_ARM_REG_R7)
        if sender_partition == 1:
            assert peer == witness.peer_request
        assert machine.reg_read(UC_ARM_REG_R8) == witness.namespace
        assert word(witness.request + 40) == peer
        assert word(peer + 40) == witness.request
        responder = word(0x203b5b4c)
        assert bytes(cpu.mem_read(word(responder + 0xc4), word(responder + 0xc8))) == b"ResourceManager"
        assert word(witness.task + 0x158) == 0
        assert word(witness.request + 36) == witness.local + witness.reply_offset
        address = machine.reg_read(UC_ARM_REG_R10)
        assert address & 0x1ffffff == witness.local + witness.reply_offset
        page = address & ~4095
        assert page_descriptor(cpu, page) == witness.physical | 0xffe
        assert bytes(cpu.mem_read(witness.physical, 4096)) == witness.contents
        source = machine.reg_read(UC_ARM_REG_R9)
        assert struct.unpack("<4I", cpu.mem_read(source, 16)) == (128, 138, 1024, 0)
        if resumed:
            assert page in kernel_pages
        else:
            cpu.mem_map_ptr(page, 4096, 3, ctypes.addressof(dram) + witness.physical - dram_base)
            kernel_pages.append(page)
        reply_mapped = True
        events.append(dict(event="paired reply stack mapping", sender=witness.task,
                           responder=responder, request=witness.request, peer=peer,
                           address=address, physical=witness.physical, source=source, pc=pc))

    reply_hook = None
    send_hook = None
    if timer_slice and expects_reply:
        send_hook = cpu.hook_add(UC_HOOK_CODE, map_send, begin=0x200a38a0, end=0x200a38a0)
    if expects_reply:
        reply_hook = cpu.hook_add(UC_HOOK_CODE, map_reply, begin=0x200a38a8, end=0x200a38a8)

    traps: list[int] = []

    def supervisor_call(machine: Uc, number: int, data: object) -> None:
        """Stop at the ARM software interrupt with the native user registers intact."""
        traps.append(number)
        machine.emu_stop()

    guest.hook_add(UC_HOOK_MEM_UNMAPPED, map_page)
    guest.hook_add(UC_HOOK_INTR, supervisor_call)
    hook = cpu.hook_add(UC_HOOK_MEM_UNMAPPED, map_page)
    switched = False

    def on_return(machine: Uc, pc: int, size: int, data: object) -> None:
        """Stop before the scheduler returns to a different task context."""
        nonlocal switched
        mode = machine.reg_read(UC_ARM_REG_SPSR) & 31
        if word(0x203b5b4c) != task and (mode == 16 or root_switch_expected and mode == 31):
            switched = True
            machine.emu_stop()

    dispatch_hook = cpu.hook_add(UC_HOOK_CODE, on_return, begin=0x200b0b0c, end=0x200b0b0c)
    configuration_hook = None
    if configuration_startup is not None and configuration_startup.fyi_reference and not configuration_startup.result_written:
        def observe_configuration_result(machine: Uc, access: int, address: int, size: int, value: int,
                                         data: object) -> None:
            """Check the kernel's deferred lookup result before restoring the PJFS frame."""
            parent = configuration_startup.parent
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert address == word(0x203b5b4c) == parent and (size, word(parent), value) == (4, 49, 0)
            assert pc == 0x200b1960 and not configuration_startup.result_written
            configuration_startup.result_written = True
            events.append(dict(event="native PJFS configuration result stored", task=parent, pc=pc,
                               saved_r0=49, status=value))

        parent = configuration_startup.parent
        configuration_hook = cpu.hook_add(UC_HOOK_MEM_WRITE, observe_configuration_result, begin=parent, end=parent + 3)
    dispatched_endpoint = 0
    endpoint_hook = None

    def observe_submit(machine: Uc, pc: int, size: int, data: object) -> None:
        """Observe the endpoint selected by the native operation-152 dispatcher."""
        nonlocal dispatched_endpoint
        assert lookups is not None and word(0x203b5b4c) == lookups.health
        dispatched_endpoint = machine.reg_read(UC_ARM_REG_R0)
        assert dispatched_endpoint == lookups.endpoint
        peer = word(dispatched_endpoint + 16)
        assert word(peer + 16) == dispatched_endpoint

    slot_hook = None
    if lookups is not None and lookups.health_slot and not lookups.installation_pc:
        field = lookups.health_slot + 32
        slot_hook = cpu.hook_add(UC_HOOK_MEM_WRITE, lookups.observe_install, begin=field, end=field+3)
    try:
        timer = None
        for index in range(256):
            resource_lookup: RuntimeLookup | None = None
            try:
                guest.emu_start(guest.reg_read(UC_ARM_REG_PC), 0, count=200000)
            except UcError as error:
                if error.errno == UC_ERR_READ_UNMAPPED and events[-1]["event"] in (
                        "DHCPv6 child board input pending", "xeplat board input pending"):
                    return events
                if error.errno == UC_ERR_READ_UNMAPPED and events[-1]["event"] == "i2c board register read requested":
                    for sample in (1, 4, 0x23, 0xfc23):
                        events.append(check_board_sample(cpu, guest, prefix, dram_base, dram_base + ctypes.sizeof(dram),
                                                         sample))
                    return events
                if error.errno == UC_ERR_READ_UNMAPPED and sram_read:
                    events.extend(check_sram_copy(cpu, guest, prefix, dram_base, ctypes.sizeof(dram)))
                    return events
                raise
            if readings_probe is not None and readings_probe.initialization_done:
                assert word(0x203b5b4c) == task
                events.append(dict(event="native HEALTH device readings initialized", task=task,
                                   pc=0x6ed90,
                                   physical_pages=readings_probe.mapped_pages,
                                   stores=[list(store) for store in readings_probe.stores]))
                if explore_health_to == "device-readings":
                    assert not traps
                    return events
                readings_probe.initialization_done = False
            assert traps == [2]
            traps.clear()
            handle = guest.reg_read(UC_ARM_REG_R0)
            operation = guest.reg_read(UC_ARM_REG_R1)
            resume = guest.reg_read(UC_ARM_REG_PC)
            if counter_reads and not counter_state_checked:
                assert len(counter_reads) == 2 and operation == 94
                if early_dhcp_board:
                    assert word(object_record(handle) + 16) == task == configuration_startup.dhcp_client
                else:
                    assert handle == 57
                state_address = prefix + 0x17d8ec8
                state = bytes(guest.mem_read(state_address, 12))
                low = counter_reads[0]
                assert state == struct.pack("<3I", 1, low & 0xffff, (low >> 16) & 0x7fff)
                descriptor = page_descriptor(cpu, state_address & ~4095)
                assert descriptor & 4095 == 0xffe
                assert cpu.mem_read((descriptor & ~4095) + state_address % 4096, 12) == state
                events.append(dict(event="DHCPv6 counter-derived libc state", task=task,
                                   local=0x17d8ec8, words_hex=state.hex()))
                counter_state_checked = True
            status = guest.reg_read(UC_ARM_REG_CPSR)
            assert status & 0x3f == 0x10
            assert int.from_bytes(guest.mem_read(prefix + resume - 4, 4), "little") >> 24 == 0xef
            assert word(0x203b5b4c) == word(0x200c2eb4) == task
            if lookups is not None and (handle, operation) == (5, 152):
                lookups.capture(cpu, guest, task, prefix, guest.reg_read(UC_ARM_REG_R3), resume)
            if lookups is not None and operation == 152 and handle != 5:
                record = object_record(handle)
                assert word(record + 32) == lookups.endpoint
                lookups.client_sends.append(ClientSend.capture(cpu, guest, task, prefix, guest.reg_read(UC_ARM_REG_R3)))
            if (xeplat_endpoint and operation == 152 and handle != 5
                    and word(object_record(handle) + 32) == xeplat_endpoint):
                assert platform_receives is not None and fyi_views is not None
                if fyi is None:
                    assert tcpip_endpoint and shared_fyi is not None
                    assert any(row["event"] == "shared boot FYI page mapped" and row["task"] == task
                               and row["physical"] == shared_fyi[0] for row in events)
                elif partition == 47:
                    fyi.verify_append(cpu, b"VCom")
                    for view in fyi_views.values():
                        if view.physical_record == fyi.physical_record:
                            view.labels = fyi.labels
                    events.append(dict(event="NVDIMM FYI append", task=task, label="VCom", offset=100))
                else:
                    fyi.verify_lookup(cpu, b"VCom")
                    events.append(dict(event="xeplat client FYI lookup", task=task, partition=partition, offset=100))
                platform_send = PlatformSend.capture(cpu, guest, task, prefix, guest.reg_read(UC_ARM_REG_R3))
                if explore_health_to:
                    assert partition == 8
                    events.append(platform_send.replay_health_reply(cpu, guest, prefix))
                    if explore_health_to in ("device-readings", "device-mutex", "device-mutex-lookup", "ilo-service"):
                        assert readings_probe is None
                        readings_probe = DeviceReadingsProbe(task, prefix, explore_health_to == "device-readings")
                    platform_send = None
                    continue
            if readings_probe is not None and (handle, operation) == (5, 152):
                local = guest.reg_read(UC_ARM_REG_R3)
                lower, upper = word(task + 0x1ec), word(task + 0x1f0)
                if lower <= local <= upper - 32:
                    name = readings_probe.fail_logging_lookup(guest, local, lower, upper)
                    if name is not None:
                        events.append(dict(event="exploratory modeled HEALTH logging failure", task=task,
                                           name=name, status=12, resume=resume))
                        continue
            is_platform_receive = server and operation == 59 and object_record(guest.reg_read(UC_ARM_REG_R3)) == server
            if after_filesystem and partition == 17 and xeplat_selector is not None and is_platform_receive:
                assert platform_receives is not None and not platform_receives
                assert is_cold_platform_task or (handle, guest.reg_read(UC_ARM_REG_R3)) == (63, 69)
                platform_receives.append(PlatformReceive.capture(
                    cpu, guest, task, server, object_record(handle), prefix, guest.reg_read(UC_ARM_REG_R5)))
            if is_cold_platform_task and platform_receives and not is_platform_receive and operation in (59, 66):
                platform, = platform_receives
                if object_record(handle) == platform.request:
                    if operation == 59:
                        assert object_record(guest.reg_read(UC_ARM_REG_R3)) == platform.server
                        platform.prepare_rearm(cpu, guest, prefix, guest.reg_read(UC_ARM_REG_R5))
                        platform_rearming = True
                    else:
                        platform_reply = PlatformReply.capture(cpu, guest, platform, prefix, guest.reg_read(UC_ARM_REG_R3))
            if tcpip_endpoint and xeplat_endpoint and partition == 34 and (handle, operation) == (43, 152):
                assert blackbox_notice is None and word(object_record(handle)) == handle << 6 | 2
                blackbox_notice = BlackboxNotification.capture(cpu, guest, task, prefix, guest.reg_read(UC_ARM_REG_R3))
            if collect_sends is not None and operation == 152:
                collect_sends.append(ClientSend.capture(cpu, guest, task, prefix, guest.reg_read(UC_ARM_REG_R3)))
            if posix is not None and operation == 153:
                assert task == posix.parent and handle == 49
                posix.before_wait(cpu, events, handle)
            if posix is not None and operation == 88:
                assert task == posix.child and handle == 49
                posix.check_waiter(cpu, handle)
            if waiting_worker and previous_command == 3 and (handle, operation) == (4, 33):
                target_slot = word(object_record(handle) + 32)
                assert word(target_slot) & 63 == 6 and word(target_slot + 16) == task
                assert word(task + 0x90) == 255
                assert guest.reg_read(UC_ARM_REG_R3) == 127
            if waiting_worker and partition == 8 and previous_command in (1, 2):
                assert (handle, operation) == (67, 152)
                address = guest.reg_read(UC_ARM_REG_R3)
                assert word(task + 0x1ec) <= address <= word(task + 0x1f0) - 96
                rows = list(struct.iter_unpack("<4I", guest.mem_read(prefix + address, 96)))
                assert [r[0] for r in rows] == [1, 1, 1, 65, 1, 129]
                assert [r[2] for r in rows] == [72, 0, 0, 0, 16, {1: 40, 2: 512}[previous_command]]
                assert all(row[3] == 0 for row in rows)
                assert word(task + 0x1ec) <= rows[0][1] <= word(task + 0x1f0) - 72
                header = bytes(guest.mem_read(prefix + rows[0][1], 72))
                command, = struct.unpack_from("<I", header)
                assert command == previous_command + 1
                label = "HEALTH request after first PJFS reply" if command == 2 else "HEALTH request after second PJFS reply"
                events.append(dict(event=label, task=task, handle=handle,
                                   command=command, header_sha256=hashlib.sha256(header).hexdigest(),
                                   header_size=len(header), final_buffer_size=rows[-1][2]))
            if after_filesystem and partition == 12 and operation == 167:
                assert waiting_receive is not None and task == waiting_receive.worker and paired_client is not None
                client = paired_client
                receive = ServiceReceive(client, task, waiting_receive.request, waiting_receive.descriptor,
                                         waiting_receive.physical, waiting_receive.page)
                assert word(receive.request + 40) == client.request
                reply_offset = word(receive.request + 36) % 4096
                _, source, length, done = struct.unpack("<4I", cpu.mem_read(receive.physical + reply_offset, 16))
                assert length == 16 and done == 0 and source // 4096 == receive.descriptor // 4096
                words = struct.unpack("<4I", cpu.mem_read(receive.physical + source % 4096, length))
                command, = struct.unpack_from("<I", client.header)
                label = "rdp" if ready_tasks is not None and ready_tasks[client.task] == 28 else PJFS_RUNTIME_CLIENTS[command]
                events.append(dict(event=f"{label} filesystem reply prepared", task=task, command=command,
                                   first=words[0], second=words[1], third=words[2], fourth=words[3]))
            if receive is not None and operation == 167:
                assert object_record(handle) == receive.request
                reply = ServiceReply.capture(cpu, receive)
            if waiting_receives is not None and operation == 59:
                assert handle == 89 and not waiting_receives
                waiting_receives.append(WaitingReceive.capture(cpu, guest, task, object_record(handle),
                                                              guest.reg_read(UC_ARM_REG_R5), prefix))
            if queued_client is not None and operation == 59:
                assert guest.reg_read(UC_ARM_REG_R3) == 72 and word(object_record(72) + 32) == published_server
                if worker_request:
                    assert object_record(handle) == worker_request
                else:
                    assert any(e.get("operation") == 63 and e.get("r3") == handle and e.get("status") == 0 for e in events)
                descriptor = guest.reg_read(UC_ARM_REG_R5)
                page = prefix + (descriptor & ~4095)
                pte = page_descriptor(cpu, page)
                assert pte & 4095 == 0xffe and pages[page] == pte
                receive = ServiceReceive(queued_client, task, object_record(handle), descriptor, pte & ~4095,
                                         bytes(guest.mem_read(page, 4096)))
            if lookups is not None and task == lookups.health and lookups.health_handle:
                assert (handle, operation) == (lookups.health_handle, 152)
                local = guest.reg_read(UC_ARM_REG_R3)
                assert word(task + 0x1ec) <= local <= word(task + 0x1f0) - 96
                rows = list(struct.iter_unpack("<4I", guest.mem_read(prefix + local, 96)))
                assert [row[0] for row in rows] == [1, 1, 1, 65, 1, 129]
                assert [row[2] for row in rows] == [72, 0, 0, 0, 16, 64]
                _, payload, length, _ = rows[0]
                assert word(task + 0x1ec) <= payload <= word(task + 0x1f0) - length
                header = bytes(guest.mem_read(prefix + payload, length))
                command, = struct.unpack_from("<I", header)
                assert command == 1
                entry_pc = 0x200a4bd4
                endpoint_hook = cpu.hook_add(UC_HOOK_CODE, observe_submit, begin=entry_pc, end=entry_pc)
                events.append(dict(event="HEALTH send on received PJFS reference", handle=handle,
                                   command=command, payload_size=length, header_sha256=hashlib.sha256(header).hexdigest(),
                                   reference=object_record(handle),
                                   endpoint=lookups.endpoint))
            if first_verified and sender_packet is None:
                assert region is not None and (handle, operation) == (5, 152)
                assert page_descriptor(cpu, region.page) == region.physical | 0xff2
                contents = bytes(cpu.mem_read(region.physical, 4096))
                assert guest.mem_read(region.page, 4096) == contents
                events.append(dict(event="mapped page verified at next request", partition=partition,
                                   handle=handle, operation=operation, sha256=hashlib.sha256(contents).hexdigest()))
                assert contents != first_write
                if partition == 17:
                    assert attribute_selection.reads == 3
                    local = guest.reg_read(UC_ARM_REG_R3)
                    assert local == (0x5b8b8 if is_cold_platform_task else 0x5babc)
                    rows = list(struct.iter_unpack("<4I", guest.mem_read(prefix + local, 80)))
                    assert [(kind, done) for kind, _, _, done in rows] == [(1, 0), (3, 0), (3, 0), (67, 0), (128, 0)]
                    queue_region, mutex, ready = (row[1] for row in rows[1:4])
                    assert rows[-1] == (128, 0, 0, 0) and rows[1:4] == [
                        (3, queue_region, 16, 0), (3, mutex, 0x2c3c, 0), (67, ready, 236, 0)]
                    assert region.source == object_record(queue_region)
                    for operation_id, sync in ((93, mutex), (85, ready)):
                        assert any(row.get("operation") == operation_id and row.get("r3") == sync
                                   and row.get("status") == 0 for row in events)
                    registration_pte = page_descriptor(cpu, prefix + local)
                    assert pages[prefix + (local & ~4095)] == registration_pte and registration_pte & 4095 == 0xffe
                    registration_page = bytearray(cpu.mem_read(registration_pte & ~4095, 4096))
                    assert registration_page == guest.mem_read(prefix + (local & ~4095), 4096)
                    queue_name = "xeplat_service_queue"
                    label = "xeplat"
                    events.append(dict(event="xeplat queue registration submitted", task=task, name=queue_name,
                                       descriptor=local, source=queue_region, semaphores=f"{mutex} {ready}"))
                if partition in (10, 22):
                    label = "backup" if partition == 10 else "romchf"
                    region_handle = 60 if partition == 10 else 83
                    queue_name = f"{label}_service_queue"
                    local = guest.reg_read(UC_ARM_REG_R3)
                    rows = list(struct.iter_unpack("<4I", guest.mem_read(prefix + local, 80)))
                    assert [(k, n) for k, _, _, n in rows] == [(1, 0), (3, 0), (3, 0), (67, 0), (128, 0)]
                    assert [r[1] for r in rows[1:4]] == [region_handle, region_handle + 2, region_handle + 3] and rows[-1] == (128, 0, 0, 0)
                    registration_pte = page_descriptor(cpu, prefix + local)
                    assert pages[prefix + (local & ~4095)] == registration_pte and registration_pte & 4095 == 0xffe
                    registration_page = bytearray(cpu.mem_read(registration_pte & ~4095, 4096))
                    assert registration_page == guest.mem_read(prefix + (local & ~4095), 4096)
                if is_cold_uefi_task or is_vrd_service:
                    local = guest.reg_read(UC_ARM_REG_R3)
                    descriptor, source, extent, mutex_extent, ready_extent, label, queue_name = (
                        (0x3d3a0, 117, 16, 286016, 247, "vrd", "VRD_queue") if is_vrd_service else
                        (0x39a04, 72, 512, 11524, 242, "uefi", "uefi_api_queue"))
                    assert local == descriptor
                    rows = list(struct.iter_unpack("<4I", guest.mem_read(prefix + local, 80)))
                    assert rows[1:] == [(3, source, extent, 0), (3, source + 2, mutex_extent, 0),
                                        (67, source + 3, ready_extent, 0), (128, 0, 0, 0)]
                    assert region.source == object_record(source)
                    for operation_id, synchronization_handle in ((93, source + 2), (85, source + 3)):
                        assert any(row.get("operation") == operation_id and row.get("r3") == synchronization_handle
                                   and row.get("status") == 0 for row in events)
                    registration_pte = page_descriptor(cpu, prefix + local)
                    assert pages[prefix + (local & ~4095)] == registration_pte and registration_pte & 4095 == 0xffe
                    registration_page = bytearray(cpu.mem_read(registration_pte & ~4095, 4096))
                    assert registration_page == guest.mem_read(prefix + (local & ~4095), 4096)
                    events.append(dict(event=f"{label} queue registration submitted", task=task, name=queue_name,
                                       descriptor=local, source=source, semaphores=f"{source + 2} {source + 3}"))

                packet_length = 48 if is_cold_uefi_task else 54 if partition in (10, 17, 22) else 50
                if is_vrd_service:
                    packet_length = 43
                sender_packet = SenderPacket.capture(guest, prefix, guest.reg_read(UC_ARM_REG_R3),
                                              (word(task + 0x1ec), word(task + 0x1f0)), packet_length)
                if is_cold_uefi_task or is_vrd_service:
                    assert sender_packet.payload == f"reglink name={queue_name} passwd=MessageQueue\0".encode("ascii")
                if partition == 17:
                    assert sender_packet.payload == b"reglink name=xeplat_service_queue passwd=MessageQueue\0"
                if partition in (10, 22):
                    assert sender_packet.payload == f"reglink name={queue_name} passwd=MessageQueue\0".encode("ascii")
                    events.append(dict(event=f"{label} queue registration submitted", descriptor=guest.reg_read(UC_ARM_REG_R3),
                                       task=task, region_handle=region_handle, first_sync_handle=region_handle + 2, second_sync_handle=region_handle + 3))
                copy_hook = cpu.hook_add(UC_HOOK_CODE, verify_copy, begin=0x200a7558, end=0x200a7558)
            if published_server and partition == 6 and (handle, operation) == (5, 152):
                local = guest.reg_read(UC_ARM_REG_R3)
                sender_packet = SenderPacket.capture(guest, prefix, local, (word(task + 0x1ec), word(task + 0x1f0)), 24)
                copy_hook = cpu.hook_add(UC_HOOK_CODE, verify_copy, begin=0x200a7558, end=0x200a7558)
            cold_queue_binding = is_cold_platform_task and operation == 21 and attribute_selection.reads == 3
            if ready_tasks is not None and (cold_queue_binding or is_cold_uefi_task and (handle, operation) == (73, 21) or
                    is_vrd_service and (handle, operation) == (118, 21) or
                    (partition, handle, operation) in ((6, 49, 21), (10, 61, 21), (22, 84, 21), (17, 65, 21))):
                source = handle - 1
                assert guest.reg_read(UC_ARM_REG_R3) == source
                assert any(row.get("operation") == 19 and row.get("r3") == source and row.get("status") == 0 for row in events)
                region = StartupRegion.before_map(cpu, word(task + 0x78), object_record(source), object_record(handle), prefix,
                                                  (source, handle), {5: 0x46000, 6: 0x1000, 10: 0x4000, 17: 0x3000, 22: 0x8000, 46: 0x3000}[partition])
            cold_view = COLD_DEVICE_VIEWS.get(partition, {}).get(handle) if tcpip_endpoint else None
            is_device_binding = operation == 21 and handle != 256 and (cold_view is not None or (
                    (after_filesystem or early_dhcp_board)
                    and (health_platform or partition == 9 and (cold_i2c is None or handle in (10, 11, 12, 26))
                         or (partition in (3, 22, 23) and handle == 26))))
            if is_device_binding:
                source_handle, device_local, device_physical, device_name = (0, *cold_view) if cold_view else {
                    10: (52, 0x1f00000, 0x80000000, "MR80000"),
                    12: (53, 0x1f02000, 0x80200000, "MR80200"),
                    11: (49, 0x1f01000, 0x800f0000, "MR800F0"),
                    26: ({3: 47, 9: 50, 22: 51, 23: 50}[partition], 0x1f10000, 0xc0000000, "MRC0000"),
                }[handle] if not health_platform else {
                    13: (68, 0x1f00000, 0x80000000, "MR80000"),
                    33: (69, 0x1f14000, 0xd1000000, "MRD1000"),
                    15: (70, 0x1f02000, 0x80200000, "MR80200"),
                    29: (71, 0x1f10000, 0xc0000000, "MRC0000"),
                }[handle]
                if early_dhcp_board or tcpip_endpoint:
                    source_handle = guest.reg_read(UC_ARM_REG_R3)
                    source_slot = object_record(source_handle)
                    assert word(source_slot) == source_handle << 6 | 1 and word(source_slot + 16) == word(task + 0x78)
                assert guest.reg_read(UC_ARM_REG_R3) == source_handle
                device_region = word(object_record(source_handle) + 32)
                device_view = word(object_record(handle) + 32)
                assert word(device_region) & 63 == word(device_view) & 63 == 4
                assert word(device_view + 20) == word(task + 0x78)
                assert struct.unpack("<2I", cpu.mem_read(device_region + 24, 8)) == (device_physical, device_physical + 4095)
                assert struct.unpack("<2I", cpu.mem_read(device_view + 24, 8)) == (device_local, device_local + 4095)
                assert word(device_view + 48) == word(device_view + 60) == 0
            is_rom_directory_request = partition == 22 and handle == 48
            is_stackvas_directory_request = runtime_filesystem_sends is not None and partition == 2 and handle == 46
            is_ilo_directory_request = after_rdp_reply and partition == 25 and handle == 50
            if after_filesystem and operation == 152 and (is_rom_directory_request or is_stackvas_directory_request or is_ilo_directory_request):
                assert pjfs_client and word(object_record(handle) + 32) == pjfs_client
                command, capacity = {2: (20, 128), 22: (18, 28), 25: (6, 0)}[partition]
                local = guest.reg_read(UC_ARM_REG_R3)
                assert word(task + 0x1ec) <= local <= word(task + 0x1f0) - 96
                rows = list(struct.iter_unpack("<4I", guest.mem_read(prefix + local, 96)))
                assert [(kind, size, done) for kind, _, size, done in rows] == [
                    (1, 72, 0), (1, 12, 0), (1, 0, 0), (65, 0, 0), (1, 16, 0), (129, capacity, 0)]
                header = struct.unpack("<18I", guest.mem_read(prefix + rows[0][1], 72))
                assert (header[0], header[6], header[15], header[17]) == (command, rows[1][1], 12, capacity)
                filesystem_path = bytes(guest.mem_read(prefix + rows[1][1], rows[1][2]))
                assert filesystem_path == b"i:/vol0/cfg\0"
                if runtime_filesystem_sends is not None:
                    runtime_filesystem_sends.append(ClientSend.capture(cpu, guest, task, prefix, local))
                events.append(dict(event=f"{PJFS_RUNTIME_CLIENTS[command]} filesystem request", task=task,
                                   descriptor=local, command=command, path=filesystem_path[:-1].decode("ascii"),
                                   reply_capacity=capacity))
            is_backup_request = partition == 10 and (handle, operation) == (48, 152)
            is_rdp_request = after_health_platform_reply and partition == 28 and (handle, operation) == (48, 152)
            if after_filesystem and (is_backup_request or is_rdp_request):
                assert pjfs_client and word(object_record(handle) + 32) == pjfs_client
                if is_backup_request and backup_sends:
                    assert fyi is not None
                    assert [r["offset"] for r in events if r["event"] == "backup filesystem reply read"] == [0, 8]
                    fyi.verify_append(cpu, b"backup", transient=2)
                    events.append(dict(event="backup FYI append", task=task, offset=52, label="backup", transient=2))
                elif is_backup_request:
                    assert fyi is not None
                    if tcpip_endpoint:
                        fyi.verify_status_access(cpu, b"exit")
                    else:
                        fyi.verify_lookup(cpu, b"exit")
                local = guest.reg_read(UC_ARM_REG_R3)
                assert word(task + 0x1ec) <= local <= word(task + 0x1f0) - 96
                rows = list(struct.iter_unpack("<4I", guest.mem_read(prefix + local, 96)))
                path_length = 20 if is_rdp_request else 23
                assert [(kind, size, done) for kind, _, size, done in rows] == [
                    (1, 72, 0), (1, path_length, 0), (1, 0, 0), (65, 0, 0), (1, 16, 0), (129, 0, 0)]
                header = struct.unpack("<18I", guest.mem_read(prefix + rows[0][1], 72))
                path = bytes(guest.mem_read(prefix + rows[1][1], rows[1][2]))
                assert header[0] == 8 and (header[6], header[15]) == rows[1][1:3]
                expected_path = b"i:/vol0/cfg/rdp.bin\0" if is_rdp_request else b"i:/vol0/cfg/backup.bin\0"
                assert path == expected_path
                label = "rdp" if is_rdp_request else "backup"
                events.append(dict(event=f"{label} filesystem request", task=task, handle=handle, endpoint=pjfs_client,
                                   operation=operation, command=header[0], path=path[:-1].decode("ascii"), descriptor=local))
                if is_rdp_request:
                    assert runtime_filesystem_sends is not None
                    runtime_filesystem_sends.append(ClientSend.capture(cpu, guest, task, prefix, local))
                elif i2c_inputs is not None:
                    assert backup_sends is not None and len(backup_sends) <= 1
                    assert header[13] == (15 if backup_sends else 1)
                    if backup_sends:
                        prior_header = struct.unpack("<18I", backup_sends[0].header)
                        assert [i for i in range(18) if header[i] != prior_header[i]] == [6, 13]
                        events.append(dict(event="second backup command header", task=task, word13=header[13],
                                           first_word13=prior_header[13]))
                    backup_sends.append(ClientSend.capture(cpu, guest, task, prefix, local))
                filesystem_path = path
            if after_filesystem and (handle, operation) == (5, 152) and registration_page is None:
                local = guest.reg_read(UC_ARM_REG_R3)
                if explore_health_to in ("device-mutex", "device-mutex-lookup", "ilo-service") and local == 0x157d44:
                    assert readings_registration is None and partition == 8
                    name, allocation = READINGS_BMC_SEMAPHORE, 85
                    if not register_readings_bmc:
                        assert readings_probe is not None and len(readings_probe.mapped_pages) == 2
                        name, allocation = READINGS_MUTEX, 93
                    readings_registration = ReadingsSemaphoreRegistration.capture(cpu, guest, task, prefix, local, pages, name)
                    assert any(row.get("operation") == allocation and row.get("r3") == readings_registration.offer
                               and row.get("status") == 0 for row in events)
                    sender_packet = readings_registration.packet
                    copy_hook = cpu.hook_add(UC_HOOK_CODE, verify_copy, begin=0x200a7558, end=0x200a7558)
                elif (partition in (10, 17, 22) or after_rdp_reply and partition in (5, 9, 21, 29, 30, 34, 46)) and local < word(task + 0x1f0) and guest.mem_read(prefix + local, 4) == struct.pack("<I", 1):
                    bottom, top = word(task + 0x1ec), word(task + 0x1f0)
                    assert bottom <= local <= top - 48
                    page = prefix + (local & ~4095)
                    physical = page_descriptor(cpu, page)
                    assert physical & 4095 == 0xffe and pages[page] == physical
                    removal_page = bytearray(cpu.mem_read(physical & ~4095, 4096))
                    assert guest.mem_read(page, 4096) == removal_page
                    rows = struct.unpack_from("<12I", removal_page, local % 4096)
                    payload = rows[1]
                    removed_name = {5: "VRD", 9: "i2c_mctp_service", 10: "backup_service", 17: "xeplat_service",
                                    21: "xml_service", 22: "romchf_service", 29: "SNMPService",
                                    30: "rckmgmt_api", 34: "BLACKBOX", 46: "uefi_api"}[partition]
                    length = len(f"delete name={removed_name}") + 1
                    assert rows == (1, payload, length, 0, 66, 0, 0, 0, 128, 0, 0, 0)
                    assert bottom <= payload <= top - length and payload // 4096 == local // 4096
                    packet = bytes(guest.mem_read(prefix + payload, length))
                    assert packet == f"delete name={removed_name}\0".encode("ascii")
                    sender_packet = SenderPacket(prefix + local, bytes(guest.mem_read(prefix + local, 16)), prefix + payload, packet)
                    copy_source_hook = cpu.hook_add(UC_HOOK_MEM_READ, observe_stack_copy, begin=prefix + payload, end=prefix + payload)
                    copy_hook = cpu.hook_add(UC_HOOK_CODE, verify_copy, begin=0x200a7558, end=0x200a7558)
                elif (partition in (10, 13, 17, 22) or (tcpip_endpoint and partition in (34, 46))
                      or after_rdp_reply and partition == 29) and local >= word(task + 0x1f0):
                    # This registration uses the partition's writable image region and a separate stack payload.
                    matches = [struct.unpack("<8I", cpu.mem_read(regions + i * 32, 32)) for i in range(region_count)]
                    region_row, = [r for r in matches if r[0] == 1 and r[2] <= local <= r[2] + r[3] - 48]
                    if partition == 17:
                        assert region_row[2:5] == (0x5b000, 0x20000, 236)
                        registration_name, registration_label = "xeplat_service", "xeplat"
                        server_handle, = (int(row["r3"]) for row in events
                                          if row.get("operation") == 58 and row.get("status") == 0)
                        registration_handle, = struct.unpack("<I", guest.mem_read(prefix + local + 20, 4))
                        assert is_cold_platform_task or (server_handle, registration_handle) == (69, 70)
                        server = object_record(server_handle)
                        peer = object_record(registration_handle)
                        assert (word(server), word(peer)) == (server_handle << 6 | 2, registration_handle << 6 | 2)
                        assert word(server + 16) == peer and word(peer + 16) == server
                    elif partition == 13:
                        assert region_row[2:5] == (0xd4000, 0x300000, 192)
                        registration_name, registration_handle, registration_label = "fss_VAS", 0, "FSS"
                    elif partition == 29:
                        assert region_row[2:5] == (1150976, 1576960, 374)
                        retained, = (int(e["r3"]) for e in events if e.get("operation") == 58 and e.get("status") == 0)
                        offered, = struct.unpack("<I", guest.mem_read(prefix + local + 20, 4))
                        server, peer = object_record(retained), object_record(offered)
                        assert word(server) == retained << 6 | 2 and word(peer) == offered << 6 | 2
                        assert word(server + 16) == peer and word(peer + 16) == server
                        registration_name, registration_handle, registration_label = "SNMPService", offered, "SNMP service"
                    elif partition == 34:
                        assert region_row[2:5] == (0x15f000, 0x56000, 433)
                        registration_name, registration_handle, registration_label = "blackbox_VAS", 0, "BLACKBOX bootstrap"
                    elif partition == 46:
                        assert region_row[2:5] == (0x39000, 0x20000, 590)
                        registration_name, registration_handle, registration_label = "uefi_VAS", 0, "UEFI bootstrap"
                        if after_rdp_reply:
                            name_ptr, size = struct.unpack("<2I", cpu.mem_read(task + 0xc4, 8))
                            assert size == 8 and cpu.mem_read(name_ptr, size) == b"uefi_api"
                            retained, = (int(e["r3"]) for e in events if e.get("operation") == 58 and e.get("status") == 0)
                            offered, = struct.unpack("<I", guest.mem_read(prefix + local + 20, 4))
                            server, peer = object_record(retained), object_record(offered)
                            assert word(server) == retained << 6 | 2 and word(peer) == offered << 6 | 2
                            assert word(server + 16) == peer and word(peer + 16) == server
                            registration_name, registration_handle, registration_label = "uefi_api", offered, "UEFI service"
                    elif partition == 10:
                        assert region_row[2:5] == (0x43000, 0x10000, 161)
                        registration_name, registration_handle, registration_label = "backup_service", 66, "backup service"
                    else:
                        assert region_row[2:5] == (0x55000, 0x2c000, 291)
                        registration_name, registration_handle, registration_label = "romchf_service", 90, "ROM service"
                    message = f"reglink name={registration_name}\0".encode("ascii")
                    physical = page_descriptor(cpu, prefix + (local & ~4095))
                    assert physical & 4095 == 0xffe and pages[prefix + (local & ~4095)] == physical
                    link_page = bytearray(guest.mem_read(prefix + (local & ~4095), 4096))
                    assert cpu.mem_read(physical & ~4095, 4096) == link_page
                    rows = bytes(link_page[local % 4096:local % 4096 + 48])
                    kind, payload, size, done = struct.unpack_from("<4I", rows)
                    assert (kind, size, done) == (1, len(message), 0)
                    assert struct.unpack_from("<8I", rows, 16) == (66, registration_handle, 0, 0, 128, 0, 0, 0)
                    assert word(task + 0x1ec) <= payload <= word(task + 0x1f0) - size
                    assert guest.mem_read(prefix + payload, size) == message
                    sender_packet = SenderPacket(prefix + local, rows[:16], prefix + payload,
                                                 bytes(guest.mem_read(prefix + payload, size)))
                    copy_hook = cpu.hook_add(UC_HOOK_CODE, verify_copy, begin=0x200a7558, end=0x200a7558)
                    events.append(dict(event=f"{registration_label} registration submitted", task=task, handle=handle, operation=operation,
                                       name=registration_name, descriptor=local, payload=payload, segment=region_row[4]))
                else:
                    assert word(task + 0x1ec) <= local <= word(task + 0x1f0) - 48
                    page = prefix + (local & ~4095)
                    pte = page_descriptor(cpu, page)
                    assert pte & 4095 == 0xffe and pages[page] == pte
                    resource_lookup = RuntimeLookup.capture(cpu, guest, task, prefix, local, pte & ~4095, partition, filename,
                                                            xeplat_endpoint, semaphore=readings_lookup,
                                                            health_service=HEALTH_ILO_SERVICE if lookup_health_service else None,
                                                            tcpip_endpoint=tcpip_endpoint,
                                                            observe_cold_absence=after_health_platform_reply)
                    if partition == 23 and not tcpip_endpoint and resource_lookup.name == "MRC0000":
                        assert fyi is not None and fyi_views is not None
                        fyi.verify_append(cpu, b"fum")
                        for view in fyi_views.values():
                            if view.physical_record == fyi.physical_record:
                                view.labels = fyi.labels
                        events.append(dict(event="FUM FYI append", task=task, label="fum", offset=84))
                    if i2c_inputs is not None and partition == 9 and resource_lookup.name in ("MR80000", "xeplat_service"):
                        halfword, byte = i2c_inputs
                        samples = [row["sample"] for row in events if row["event"] == "synthetic i2c register input"]
                        if samples:
                            assert samples == [halfword, byte]
                            assert resource_lookup.name == ("MR80000" if byte <= 5 else "xeplat_service")
                        else:
                            assert byte <= 5 and resource_lookup.name == "xeplat_service"
                            mapping = page_descriptor(cpu, prefix + 0x1f02000)
                            assert mapping == 0x80200000 | 0xff2
                        fields_page = page_descriptor(cpu, prefix + 0x54000)
                        result_page = page_descriptor(cpu, prefix + 0x6c000)
                        assert fields_page & 4095 == result_page & 4095 == 0xffe
                        count, flag, stored = struct.unpack("<2IB", cpu.mem_read(fields_page & ~4095, 9))
                        assert (count, flag, stored) == (6 if byte <= 4 else 8, int(byte >= 6), byte)
                        result = word((result_page & ~4095) + 0xa24)
                        assert result == ((halfword >> 2) & 255) * 1000 + (halfword & 3) * 1000 // 3
                        events.append(dict(event="i2c startup fields before lookup", task=task, word0=count, word4=flag,
                                           byte8=stored, result=result, name=resource_lookup.name))
                    if fyi is not None and partition in (1, 31, 37, 42) and resource_lookup.name == "iLOEvents":
                        labels = (b"svcsILO",) if partition == 42 else (b"exit", b"svcsILO")
                        fyi.verify_lookup(cpu, *labels)
                        events.append(dict(event="peer verified FYI scans", task=task, partition=partition,
                                           labels=" ".join(label.decode("ascii") for label in labels)))
                    if fyi is not None and (partition in (13, 16) or (partition in (3, 22, 44) and resource_lookup.name == "iLOEvents")):
                        assert resource_lookup.name == "iLOEvents"
                        if not fyi.reads and not fyi.writes:
                            assert fyi.last_lookup == b"svcsILO"
                            fyi.check_labels(cpu)
                        else:
                            if partition == 3 and word(object_record(65) + 16) == task:
                                fyi.verify_lookup(cpu, b"exit", b"svcsILO")
                                events.append(dict(event="DHCPv6 control FYI label read", task=task, label="exit", offset=36))
                            else:
                                fyi.verify_lookup(cpu, b"svcsILO")
                            events.append(dict(event={13: "FSS FYI label read", 16: "VSP FYI label read", 3: "DHCPv6 FYI label read", 44: "SSH FYI label read", 22: "romchf monitor FYI label read"}[partition], task=task, label="svcsILO", offset=20))
                    if partition == 22 and fyi is not None and resource_lookup.name == "MR80200":
                        fyi.verify_lookup(cpu, b"exit")
                        events.append(dict(event="romchf FYI label read", task=task, label="exit", offset=36))
                    if partition == 38 and fyi is not None:
                        assert resource_lookup.name == "xeplat_service"
                        fyi.verify_append(cpu, b"exit")
                        events.append(dict(event="discovery FYI append", task=task, offset=36, label="exit",
                                           pjfs_parent=pjfs_parent, prior_label="svcsILO"))
            elif (handle, operation) == (5, 152) and partition in (1, 2, 8):
                local = guest.reg_read(UC_ARM_REG_R3)
                kind, payload, length, reserved = struct.unpack("<4I", guest.mem_read(prefix + local, 16))
                assert (kind, length, reserved) == (65, 57, 0)
                assert word(task + 0x1ec) <= payload and payload + length <= word(task + 0x1f0)
                name = b"PJFSClientConnection"
                assert guest.mem_read(prefix + payload + 13, len(name)) == name
                events.append(dict(event="named ResourceManager request", partition=partition, task=task,
                                   handle=handle, descriptor=local, name=name.decode("ascii")))
            if ready_tasks is not None and partition == 12 and (handle, operation) == (5, 152):
                local = guest.reg_read(UC_ARM_REG_R3)
                kind, payload, length, reserved = struct.unpack("<4I", guest.mem_read(prefix + local, 16))
                if kind == 1:
                    sender_packet = SenderPacket.capture(guest, prefix, local, (word(task + 0x1ec), word(task + 0x1f0)), 57)
                    assert sender_packet.payload.startswith(b"reglink name")
                    name = "PJFSServerConnection" if after_client_retries else "PJFSClientConnection"
                    assert sender_packet.payload[13:33] == name.encode("ascii")
                    kind2, endpoint, zero, unused = struct.unpack("<4I", guest.mem_read(prefix + local + 16, 16))
                    assert (kind2, zero, unused) == (66, 0, 0)
                    assert struct.unpack("<4I", guest.mem_read(prefix + local + 32, 16)) == (128, 0, 0, 0)
                    offered = object_record(endpoint)
                    retained = word(offered + 16)
                    assert word(offered) == (endpoint << 6) | 2 and word(retained + 16) == offered
                    response_offset = 32
                    copy_hook = cpu.hook_add(UC_HOOK_CODE, verify_copy, begin=0x200a7558, end=0x200a7558)
                else:
                    assert kind == 65 and reserved == 0 and 0 < length <= 64
                    assert word(task + 0x1ec) <= payload <= word(task + 0x1f0) - length
                    packet = guest.mem_read(prefix + payload, length)
                    name, = [name for name in ("__args_pjfs.elf", "__env_pjfs.elf", "__fds_pjfs.elf",
                                              "MRSRAM_CFG", "PJFSServerConnection", "MRFYIRAM", "iLOEvents")
                             if name.encode("ascii") in packet]
                    if published_server:
                        assert name in (("iLOEvents", "MRFYIRAM") if sram_read else ("PJFSServerConnection",))
                        if name == "iLOEvents":
                            assert fyi is not None
                            if configuration_resume:
                                fyi.verify_status_access(cpu, b"svcsILO")
                            else:
                                fyi.verify_append(cpu, b"svcsILO")
                        row = struct.unpack("<4I", guest.mem_read(prefix + local + 32, 16))
                        assert row[0] == 5 and row[2:] == (0, 0)
                        nested = row[1]
                        assert nested // 4096 == local // 4096
                        assert guest.mem_read(prefix + nested, 16) == struct.pack("<4I", 130, 0, 0, 0)
                    response_offset = 16
                response = (pages[prefix + (local & ~4095)] & ~4095) + local % 4096 + response_offset
                assert cpu.mem_read(response, 16) == (bytes(16) if kind == 65 else struct.pack("<4I", 128, 0, 0, 0))
                if configuration_startup is not None and sram_read:
                    assert task == configuration_startup.parent
                    resource_lookup = RuntimeLookup.capture(cpu, guest, task, prefix, local, response & ~4095, partition, "pjfs.elf")
                    assert resource_lookup.name == name
            if sram_read and (handle, operation) == (256, 21):
                incoming = guest.reg_read(UC_ARM_REG_R3)
                assert incoming == prior_fyi_reference or any(e.get("event") == "PJFS FYI reference returned" and
                                                              e["handle"] == incoming for e in events)
                labels = (b"exit", b"vrd", b"svcsILO") if configuration_resume else ()
                fyi = FyiRegion.before_mapping(cpu, object_record(incoming), object_record(handle),
                                               word(task + 0x78), 0x5d000, labels)
            fyi_remap = (xeplat_endpoint and partition == 23 and (handle, operation) == (256, 21)
                         and (not tcpip_endpoint or fyi is not None))
            platform_client = xeplat_endpoint and partition in (4, 8, 27, 47, 49)
            if fyi_remap:
                assert fyi is not None and word(object_record(handle) + 32) == fyi.virtual_record
                assert word(object_record(guest.reg_read(UC_ARM_REG_R3)) + 32) == fyi.physical_record
                fyi.check_mapping(cpu, prefix)
            if (after_filesystem and (not tcpip_endpoint or partition == 10) and not fyi_remap
                    and (platform_client or partition in (1, 3, 10, 13, 16, 22, 23, 31, 37, 38, 42, 44))
                    and (handle, operation) == (256, 21)):
                acquired = guest.reg_read(UC_ARM_REG_R3)
                assert pjfs_parent
                labels = (f"{pjfs_parent:08x}".encode("ascii"), b"svcsILO")
                partition_row = partitions + partition * 64
                assert handle <= word(partition_row + 16)
                object_entry = word(partition_row + 20) + (handle - 1) * 32
                kind, owner, index = struct.unpack("<3I", cpu.mem_read(object_entry, 12))
                assert (kind, owner) == (3, partition) and index < region_count
                kind, attributes, local_base, length, segment = struct.unpack("<5I", cpu.mem_read(regions + index * 32, 20))
                assert (kind, attributes, length, segment) == (0, 263, 16384, 0xffffffff)
                if platform_client or partition in (1, 3, 31, 37, 42):
                    assert fyi_views is not None
                    target = word(object_record(acquired) + 32)
                    labels, = {view.labels for view in fyi_views.values() if view.physical_record == target}
                if partition in (16, 23, 44):
                    labels += (b"exit", b"backup", b"zlib")
                if partition in (10, 13, 22):
                    labels += (b"exit",)
                if tcpip_endpoint:
                    labels = FyiRegion.idle_labels(cpu)
                fyi = FyiRegion.before_mapping(cpu, object_record(acquired), object_record(handle), word(task + 0x78),
                                               local_base, labels)
            if counter_reads and (handle, operation) == (67, 70):
                assert dhcp_counter == (counter_reads[1] << 32 | counter_reads[0])
                assert any(row.get("operation") == 67 and row.get("r3") == handle and row.get("status") == 0 for row in events)
                packet = guest.reg_read(UC_ARM_REG_R3)
                assert word(task + 0x1ec) <= packet <= word(task + 0x1f0) - 32
                seconds, fraction = struct.unpack("<2I", guest.mem_read(prefix + packet, 8))
                assert guest.mem_read(prefix + packet + 28, 4) == struct.pack("<I", 2)
                interval_q32 = (seconds << 32) + fraction
            if (backup_startup or (reply_address and (partition != 22 or handle == 78))) and operation == 70:
                if platform_retry:
                    assert [row["pc"] for row in events if row["event"] == "platform lookup retry branch"] == [
                        0x18818c4, 0x188185c]
                elif not backup_startup:
                    if tcpip_endpoint:
                        replies = [row for row in events if row["event"] == "runtime lookup result read"]
                        assert len(replies) == 1
                    else:
                        assert events[-1]["event"] == "runtime lookup result read"
                packet = guest.reg_read(UC_ARM_REG_R3)
                assert word(task + 0x1ec) <= packet <= word(task + 0x1f0) - 32
                seconds, fraction = struct.unpack("<2I", guest.mem_read(prefix + packet, 8))
                assert (seconds << 32) + fraction == interval_q32 and guest.mem_read(prefix + packet + 28, 4) == struct.pack("<I", 2)
                runtime_timer = handle
            acquired_semaphore = 0
            if (svcsilo_board_word is not None or is_cold_platform_task or after_health_platform_reply and partition == 29) and operation == 153:
                candidate = object_record(handle)
                if word(candidate) == handle << 6 | 9:
                    acquired_semaphore = candidate
                    assert word(candidate + 28) == word(candidate + 32) == 0
            if (not acquired_semaphore and operation == 153
                    and (armed_handle or backup_startup or (reply_address and (partition != 22 or handle == 78)))):
                if armed_handle:
                    assert handle == armed_handle and all(row.get("operation") != 70 for row in events)
                else:
                    assert handle == runtime_timer and events[-1].get("operation") == 70 and events[-1]["status"] == 0
                record = object_record(handle)
                assert word(record) == (handle << 6) | 7 and word(record + 48) == 0x200ef33c
                seconds, fraction = struct.unpack("<II", cpu.mem_read(0x200ef3dc, 8))
                remaining = ((word(record + 32) - seconds) << 32) + word(record + 36) - fraction
                assert remaining == interval_q32 or (armed_handle and remaining <= 0)
                label = "backup timer armed" if backup_startup else "runtime lookup timer armed"
                events.append(dict(event=label, task=task, handle=handle, record=record,
                                   remaining_q32=remaining, board_counter=word(0xc0000098)))
            if resumed and task_pair and task == task_pair[0] and operation == 70:
                address = guest.reg_read(UC_ARM_REG_R3)
                assert word(task + 0x1ec) <= address <= word(task + 0x1f0) - 32
                packet = guest.mem_read(prefix + address, 32)
                seconds, fraction = struct.unpack_from("<II", packet)
                assert (seconds, fraction) == (0, 0x10000000)
                assert struct.unpack_from("<I", packet, 28) == (2,)
                events.append(dict(event="parent retry interval", partition=partition, timer=handle,
                                   seconds=seconds, fraction=fraction, packet=address))
            if timer_slice:
                expected = ((6, 72), (6, 67), (timer, 70), (timer, 153))
                assert (handle, operation) == expected[index]
                if operation == 153:
                    events.append(dict(event="timer wait requested", partition=partition, task=task, timer=handle,
                                       operation=operation, resume=resume))
            frame_rows = None
            target = resume
            if ready_tasks is not None and (handle, operation) == (4, 179):
                frame = guest.reg_read(UC_ARM_REG_R3)
                if struct.unpack("<I", guest.mem_read(prefix + frame, 4))[0] == 257:
                    assert word(task + 0x1ec) <= frame <= word(task + 0x1f0) - 128
                    frame_rows = list(struct.iter_unpack("<4I", guest.mem_read(prefix + frame, 128)))
                    assert [r[0] for r in frame_rows] == [257] * 6 + [259, 391]
                    assert [r[1] for r in frame_rows[:6]] == [40, 15, 13, 11, 14, 5]
                    assert all(r[3] == 0 for r in frame_rows)
                    target = frame_rows[1][2]
            timeout_packet = None
            if ((partition == 16 and vsp_timeout) or (retry_witness is not None and len(retry_witness.attempts) == 80)) and (handle, operation) == (4, 162):
                packet = guest.reg_read(UC_ARM_REG_R3)
                offset = packet % 4096
                diagnostic_page = page_descriptor(cpu, prefix + (packet & ~4095))
                assert diagnostic_page & 4095 == 0xffe and offset + 160 <= 4096
                timeout_packet = bytearray(cpu.mem_read(diagnostic_page & ~4095, 4096))
                kind, stream, message, length = struct.unpack_from("<4I", timeout_packet, offset)
                assert (kind, stream) == (0x40001, 0xffffdffd)
                assert length in (71, 34, 24, 1)
                struct.pack_into("<I", timeout_packet, offset + 156, length)
            cpu.context_restore(guest.context_save())
            cpu.reg_write(UC_ARM_REG_CPSR, (status & ~0x3f) | 0x93)
            cpu.reg_write(UC_ARM_REG_SPSR, status)
            cpu.reg_write(UC_ARM_REG_LR, resume)
            request = word(task + 0x118)
            # Exception vector entry is modeled. Stock code selects the reply or next task.
            if fyi is not None and (handle, operation) == (48, 12):
                assert synthetic_sram is not None
                fyi.verify_append(cpu, f"{task:08x}".encode("ascii"))
                if configuration_resume:
                    synthetic_sram.expose_input(guest, prefix)
                events.append(synthetic_sram.run_fill(cpu, guest, prefix, target))
                assert word(0x203b5b4c) == task and cpu.reg_read(UC_ARM_REG_CPSR) == status
                assert not switched
                guest.context_restore(cpu.context_save())
                guest.mem_protect(prefix + synthetic_sram.local, 4096, 3)
                continue
            reporter_wait = (after_filesystem and partition == 12 and (handle, operation) == (91, 153)
                             and task == word(local_slot(cpu, word(pjfs_parent + 0x78), 87) + 16))
            idle_timer_wait = expect_idle and operation == 153 and word(object_record(handle)) & 63 == 7
            xeplat_listen = (expect_idle or is_cold_platform_task and server) and partition == 17 and (handle, operation) == (1, 56)
            cpu.emu_start(0x20001008, 0x200b72fc if reporter_wait or idle_timer_wait or xeplat_listen else target, count=200000)
            for page in kernel_pages:
                cpu.mem_unmap(page, 4096)
            kernel_pages.clear()
            if inet_request:
                # The scheduler can choose another partition before returning to the sender.
                sender_r0 = word(task) if switched else cpu.reg_read(UC_ARM_REG_R0)
                assert word(task + 0x158) == 0
                assert inet_request == request and word(request + 40) == 0
                events.append(dict(event="native InetServer transfer unpaired", partition=partition, task=task,
                                   server=inet_server, handle=handle, sender_r0=sender_r0,
                                   sender_selected=int(not switched), cursor=word(request + 36)))
                inet_request = 0
            if xeplat_listen:
                assert word(task + 0x158) == 21 and word(task + 28) == resume and word(task + 0x118) == 0
                posted = [row for row in events if row.get("operation") == 59]
                assert len(posted) == 2 and all(row["status"] == 0 for row in posted)
                receive_handle, notify_request_handle = (int(row["handle"]) for row in posted)
                assert object_record(int(posted[0]["r3"])) == server
                for record in (object_record(receive_handle), object_record(notify_request_handle)):
                    assert (word(record + 32) << 9) & 0xffffffff == task
                if is_cold_platform_task:
                    assert switched and cpu.reg_read(UC_ARM_REG_PC) == 0x200b0b0c
                    assert platform_receives is not None and len(platform_receives) == 1
                    assert platform_receives[0].request == object_record(receive_handle)
                    selected = word(0x203b5b4c)
                    assert ready_tasks is not None and ready_tasks[selected] == 12 and word(selected + 0x90) == 120
                    assert bytes(cpu.mem_read(word(selected + 0xc4), word(selected + 0xc8))) == b"report_diags"
                    stack, entry = struct.unpack("<2I", cpu.mem_read(selected + 24, 8))
                    assert cpu.reg_read(UC_ARM_REG_LR) == entry
                    cpu.hook_del(dispatch_hook)
                    dispatch_hook = None
                    cpu.emu_start(0x200b0b0c, entry, count=1)
                    assert (cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_PC)) == (stack, entry)
                    events.append(dict(event="xeplat listener waiting with reporter selected", task=task,
                                       selected=selected, server=server, receive=object_record(receive_handle)))
                else:
                    assert not switched and cpu.reg_read(UC_ARM_REG_PC) == 0x200b72fc
                    assert [(row["handle"], row["r3"]) for row in posted] == [(63, 69), (68, 67)]
                    events.append(dict(event="xeplat listener entered Idle", task=task, server=server,
                                       receive=object_record(receive_handle), idle=word(0x203b5b4c)))
                return events
            if idle_timer_wait:
                assert not switched and word(task + 0x90) == 127
                assert word(object_record(handle)) == (handle << 6) | 7
                assert word(task + 0x158) == 21 and word(task + 28) == resume
                assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b72fc
                label = "PJFS parent entered Idle" if (task, handle) == (pjfs_parent, 90) else "timer waiter entered Idle"
                events.append(dict(event=label, task=task, timer=handle, idle=word(0x203b5b4c)))
                return events
            if reporter_wait:
                assert word(task + 0x158) == 21 and word(task + 28) == resume
                calls = [(r["handle"], r["operation"], r["status"]) for r in events if r["event"] == "initial task supervisor reply"]
                assert calls == [(6, 72, 0), (6, 67, 0), (91, 70, 0)]
                selected = word(0x203b5b4c)
                if root_switch_expected:
                    assert switched and cpu.reg_read(UC_ARM_REG_PC) == 0x200b0b0c
                    assert cpu.reg_read(UC_ARM_REG_SPSR) & 31 == 31 and word(selected + 0x90) == 50
                    assert bytes(cpu.mem_read(word(selected + 0xc4), word(selected + 0xc8))) == b"Initial"
                    stack, entry = struct.unpack("<2I", cpu.mem_read(selected + 24, 8))
                    assert cpu.reg_read(UC_ARM_REG_LR) == entry
                    cpu.hook_del(dispatch_hook)
                    dispatch_hook = None
                    cpu.emu_start(0x200b0b0c, entry, count=1)
                    assert (cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_PC)) == (stack, entry)
                    events.append(dict(event="PJFS reporter yielded to kernel root", task=task, timer=91,
                                       selected=selected, pc=entry, stack=stack))
                else:
                    assert not switched and cpu.reg_read(UC_ARM_REG_PC) == 0x200b72fc
                    events.append(dict(event="PJFS reporter entered Idle", task=task, timer=91, idle=selected))
                return events
            if switched:
                stop = cpu.reg_read(UC_ARM_REG_PC)
                assert stop == 0x200b0b0c
                cpu.hook_del(dispatch_hook)
                dispatch_hook = None
                selected = word(0x203b5b4c)
                assert word(task + 28) == resume
                if (handle, operation) == (5, 152) and not resumed:
                    assert partition not in pending and word(task + 0x124) == request
                    assert (word(request + 32) << 9) & 0xffffffff == task
                    local = word(request + 36)
                    assert word(task + 0x1ec) <= local and local + 16 <= word(task + 0x1f0)
                    physical = pages[prefix + (local & ~4095)] & ~4095
                    contents = bytes(cpu.mem_read(physical, 4096))
                    offset = 0 if partition == 1 else 16
                    if offset:
                        assert local == guest.reg_read(UC_ARM_REG_R3)
                        kind, payload, length, reserved = struct.unpack_from("<4I", contents, local % 4096)
                        assert kind == 65 and length > 0 and reserved == 0
                        assert payload // 4096 == (payload + length - 1) // 4096 == local // 4096
                        events.append(dict(event="queued send", partition=partition, task=task, request=request,
                                           local=local, physical=physical, payload_length=length))
                    assert contents[local % 4096 + offset:local % 4096 + offset + 16] == bytes(16)
                    pending[partition] = PendingReply(task, word(task + 0x78), request, word(request + 40),
                                                      local, physical, resume, contents, offset)
                if partition == 8 and not resumed:
                    assert (handle, operation, word(task + 0x158)) == (46, 152, 21)
                    table = word(word(task + 0x78) + 0x3c)
                    endpoint = table + (handle - 1) * 64
                    peer = word(endpoint + 16)
                    assert word(peer + 16) == endpoint and word(peer + 12) == request
                    assert request and word(task + 0x118) == 0
                    child = word(table + (44 - 1) * 64 + 16)
                    assert word(child + 28) == 0xb2ee4 and word(child + 0x90) == 190
                    events.append(dict(event="HEALTH startup wait", child=child, child_entry=word(child + 28),
                                       child_priority=word(child + 0x90), endpoint=endpoint, peer=peer,
                                       queued_request=request))
                if reply is not None:
                    assert operation == 167 and selected == reply.receive.client.task
                    assert word(selected + 0x158) == 0 and cpu.reg_read(UC_ARM_REG_R0) == 0
                    entry = reply.receive.client.resume
                elif expects_reply:
                    assert sender_partition is not None
                    witness = pending.pop(sender_partition)
                    assert reply_mapped and selected == witness.task and word(selected + 0x158) == 0
                    assert word(selected + 0x118) == witness.request and word(witness.request + 40) == 0
                    assert word(witness.request + 36) == witness.local + witness.reply_offset + 16
                    expected = bytearray(witness.contents)
                    struct.pack_into("<4I", expected, witness.local % 4096 + witness.reply_offset, 0, 138, 1024, 1)
                    assert cpu.mem_read(witness.physical, 4096) == expected
                    entry = witness.resume
                    assert word(selected + 28) == entry and cpu.reg_read(UC_ARM_REG_R0) == 0
                    events.append(dict(event="queued reply complete" if resumed else "DVI reply complete", sender_partition=sender_partition, task=selected, resume=entry,
                                       syscall_status=0, descriptor_word1=138, descriptor_word2=1024,
                                       descriptor_word3=1))
                    if resumed:
                        assert word(task + 0x158) == 21
                elif posix is not None and (handle, operation) == (49, 153):
                    posix.check_waiter(cpu, handle)
                    assert selected == posix.child and word(selected + 0x158) == 0
                    entry = word(selected + 28)
                    events.append(dict(event="PosixServer starts with parent waiting", parent=posix.parent,
                                       child=selected, semaphore=posix.semaphore, request=posix.request, entry=entry))
                elif posix is not None and (handle, operation) == (49, 88):
                    posix.check_release(cpu)
                    assert selected == posix.parent and cpu.reg_read(UC_ARM_REG_R0) == 0
                    entry = word(selected + 28)
                    events.append(dict(event="PosixServer releases parent", child=task, parent=selected,
                                       semaphore=posix.semaphore, request=posix.request))
                elif waiting_worker and previous_command == 3 and (handle, operation) == (4, 33):
                    assert any(e.get("operation") == 32 and e.get("r3") == 255 and e.get("status") == 0 for e in events)
                    assert word(task + 0x158) == 0 and word(task + 0x90) == 127
                    assert selected == (posix.child if posix and posix.child else waiting_worker) and word(selected + 0x158) == 0
                    entry = word(selected + 28)
                elif posix is not None and (handle, operation) == (1, 56):
                    assert task == posix.child and selected == posix.worker and word(task + 0x158) == 21
                    entry = word(selected + 28)
                elif waiting_worker:
                    assert selected == waiting_worker and operation == 152
                    assert word(task + 0x124) == request and word(task + 0x158) == 21
                    entry = word(selected + 28)
                    assert word(selected + 0x158) == 0 and cpu.reg_read(UC_ARM_REG_R0) == 0
                    assert word(object_record(handle) + 32) == word(published_server + 16)
                elif ready_tasks is not None:
                    if sram_read and name == "iLOEvents" and not configuration_resume:
                        assert any(e.get("event") == "PJFS child activated" and e["child"] == selected for e in events)
                    else:
                        if tcpip_endpoint and selected not in ready_tasks:
                            owner = word(selected + 0x78)
                            owner_partition, = {part for peer, part in ready_tasks.items() if word(peer + 0x78) == owner}
                            label, length = struct.unpack("<2I", cpu.mem_read(selected + 0xc4, 8))
                            assert 0 < length <= (64 if after_rdp_reply else 18)
                            name_bytes = bytes(cpu.mem_read(label, length))
                            if owner_partition == 9 and cold_i2c is not None and name_bytes != b"i2c bb feeder":
                                assert task == cold_i2c.parent and operation == 54
                                assert word(object_record(handle) + 16) == selected
                                cold_i2c.register_worker(cpu, selected, name_bytes)
                                child_entry = I2C_WORKER_ENTRY
                                event = "cold I2C worker scheduled"
                            elif owner_partition == 26:
                                child_entry = NETWORK_CHILD_ENTRIES[name_bytes]
                                event = "cold network child scheduled"
                            elif after_rdp_reply:
                                assert name_bytes.isascii() and name_bytes.decode("ascii").isprintable()
                                child_entry = word(selected + 28)
                                assert 0 < child_entry < 0x2000000 and child_entry % 4 == 0
                                event = "cold startup peer scheduled"
                            else:
                                assert xeplat_endpoint
                                assert (owner_partition, name_bytes) in {
                                    (23, b"fum_fixup_thread"), (34, b"AspaceErrorHandler")
                                } or after_health_platform_reply
                                child_entry, event = {
                                    (5, b"vrd_disable"): (VRD_DISABLE_ENTRY, "cold VRD child scheduled"),
                                    (9, b"i2c bb feeder"): (I2C_FEEDER_ENTRY, "cold I2C feeder scheduled"),
                                    (23, b"fum_fixup_thread"): (FUM_FIXUP_ENTRY, "cold FUM fixup child scheduled"),
                                    (23, b"fum_flash_thread"): (0x147f4, "cold FUM worker scheduled"),
                                    (23, b"fum_bb_thread"): (0x14cf8, "cold FUM worker scheduled"),
                                    (34, b"AspaceErrorHandler"): (BLACKBOX_HANDLER_ENTRY, "cold BLACKBOX handler scheduled"),
                                    (46, b"uefi_api"): (UEFI_API_ENTRY, "cold UEFI API worker scheduled"),
                                }[(owner_partition, name_bytes)]
                            assert word(selected + 28) == child_entry
                            child_handle, = (handle for handle, record in namespace_slots(cpu, owner)
                                             if word(record) == handle << 6 | 6 and word(record + 16) == selected)
                            ready_tasks[selected] = owner_partition
                            events.append(dict(event=event, task=selected, handle=child_handle,
                                               name=name_bytes.decode("ascii"), entry=child_entry))
                        assert selected in ready_tasks
                    assert int.from_bytes(cpu.mem_read(0xc0000098, 8), "little") == dispatch_counter
                    entry = word(selected + 28)
                    expected_priority = {(5, VRD_DISABLE_ENTRY): 190, (9, I2C_WORKER_ENTRY): 190, (23, FUM_FIXUP_ENTRY): 128,
                                         (34, BLACKBOX_HANDLER_ENTRY): 190}.get((ready_tasks.get(selected), entry), 127)
                    if (ready_tasks.get(selected), entry) == (34, BLACKBOX_HANDLER_ENTRY):
                        name_address, name_length = struct.unpack("<2I", cpu.mem_read(selected + 0xc4, 8))
                        task_name = bytes(cpu.mem_read(name_address, name_length))
                        expected_priority = {b"AspaceErrorHandler": 190, b"bb_service": 127}[task_name]
                    if health_platform and not reply_address and (handle, operation) == (66, 153):
                        assert entry == 0x1029c and ready_tasks[selected] == 12
                        assert bytes(cpu.mem_read(word(selected + 0xc4), word(selected + 0xc8))) == b"report_diags"
                        expected_priority = 120
                    priority = word(selected + 0x90)
                    assert word(selected + 0x158) == 0
                    assert priority == expected_priority or (retry_waiter_priorities is not None
                                                             and priority == retry_waiter_priorities.get(selected))
                    if partition == 12 and (handle, operation) == (5, 152):
                        assert word(task + 0x118) == request and word(request + 40) == 0
                        reply_word = word(response + 4)
                        if sender_packet is not None:
                            assert copied
                            assert word(request + 36) == local + 32
                            assert struct.unpack("<8I", cpu.mem_read(response - 16, 32)) == (66, endpoint, 0, 1, 128, 0, 1024, 1)
                            transferred = word(retained + 16)
                            assert word(offered) == endpoint << 6 and transferred != offered
                            assert word(transferred) & 63 == 2 and word(transferred + 16) == retained
                            events.append(dict(event="PJFS registration reply", name=name, endpoint=endpoint,
                                               transferred=transferred, retained=retained,
                                               response_word=reply_word))
                        elif sram_read and configuration_startup is not None:
                            acquired = resource_lookup.complete(cpu, task, request, partition, include_physical_reference=True)
                            if name == "MRFYIRAM":
                                assert not configuration_startup.fyi_reference
                                configuration_startup.fyi_reference = int(acquired["handle"])
                            events.append(acquired)
                        elif sram_read and name == "iLOEvents":
                            assert struct.unpack("<4I", cpu.mem_read(response, 16)) == (0, 138, 1024, 1)
                            events.append(dict(event="PJFS resource lookup", name=name, descriptor=local, response_word=138))
                        elif published_server:
                            assert struct.unpack("<4I", cpu.mem_read(response, 16)) == (0, 0, 1024, 1)
                            kind, acquired, unused, count = struct.unpack("<4I", guest.mem_read(prefix + nested, 16))
                            assert (kind, unused, count) == (130, 0, 1)
                            slot = object_record(acquired)
                            assert word(slot) == (acquired << 6) | 1 and word(slot + 32) == published_server
                            assert word(slot + 16) == word(task + 0x78) and word(request + 36) == nested + 16
                            events.append(dict(event="PJFS received server reference", handle=acquired,
                                               record=slot, server=published_server))
                        else:
                            assert struct.unpack("<4I", cpu.mem_read(response, 16)) == (0, 0 if name == "MRSRAM_CFG" else 138, 1024, 1)
                            events.append(dict(event="PJFS resource lookup", name=name, descriptor=local, response_word=reply_word))
                elif lookups is not None and timer_waiters is None:
                    entry = word(selected + 28)
                    assert operation == 152 and word(task + 0x158) == 21
                    assert word(task + 0x124) == request and not word(task + 0x118)
                    assert word(selected + 0x158) == 0 and cpu.reg_read(UC_ARM_REG_R0) == 0
                    if task == lookups.health and lookups.health_handle:
                        assert dispatched_endpoint == lookups.endpoint and word(request + 36) == local
                        assert (word(request + 32) << 9) & 0xffffffff == task
                        events.append(dict(event="HEALTH PJFS send blocked", endpoint=dispatched_endpoint,
                                           peer=word(dispatched_endpoint + 16), request=request, descriptor=local))
                    if word(selected + 0x118) in lookups.requests:
                        acquired = lookups.check_reply(cpu, selected)
                        events.append(dict(event="PJFS client reference received", task=selected, handle=acquired,
                                           endpoint=lookups.endpoint))
                        if selected == lookups.health:
                            events.append(dict(event="HEALTH native reference installation", handle=acquired,
                                               record=lookups.health_slot, pc=lookups.installation_pc))
                elif timer_waiters is not None:
                    if task in timer_waiters:
                        assert (handle, operation) == (5, 152)
                        assert word(task + 0x158) == 21 and word(task + 0x118) == 0
                    else:
                        assert (partition, handle, operation) in ((3, 5, 152), (14, 46, 8))
                        assert word(task + 0x158) == 0
                    assert selected in timer_waiters and word(selected + 0x158) == 0
                    target_sp, entry = timer_waiters[selected]
                    assert word(selected + 24) == target_sp and word(selected + 28) == entry
                    assert cpu.reg_read(UC_ARM_REG_R0) == 0
                elif task_pair and task == task_pair[1] and operation == 56:
                    assert handle == 1 and selected not in task_pair and word(task + 0x158) == 21
                    entry = word(selected + 28)
                elif task_pair:
                    parent, child = task_pair
                    assert selected in task_pair
                    entry = word(selected + 28)
                    if task == child:
                        assert selected == parent and operation == 66
                        assert any(row.get("operation") == 63 and row.get("r3") == handle for row in events)
                        assert cpu.reg_read(UC_ARM_REG_R0) == 0
                    elif task == parent:
                        assert selected == child and operation == 153
                        assert any(row.get("operation") == 67 and row.get("r3") == handle for row in events)
                        assert word(parent + 0x158) == 21
                        record = object_record(handle)
                        assert word(record) == (handle << 6) | 7
                        assert word(record + 48) == 0x200ef33c
                        now_seconds, now_fraction = struct.unpack("<II", cpu.mem_read(0x200ef3dc, 8))
                        remaining = ((word(record + 32) - now_seconds) << 32) + word(record + 36) - now_fraction
                        assert remaining > 0
                        events.append(dict(event="parent timer at wait", partition=partition, clock_seconds=now_seconds,
                                           clock_fraction=now_fraction, remaining_q32=remaining,
                                           board_counter=int.from_bytes(cpu.mem_read(0xc0000098, 8), "little")))
                        events.append(dict(event="parent timer armed", partition=partition, timer=handle, record=record,
                                           seconds=word(record + 32), fraction=word(record + 36)))
                    else:
                        assert selected == child and entry == 0xb2ee4
                        assert word(child + 0x90) == 190
                assert cpu.reg_read(UC_ARM_REG_LR) == entry
                cpu.emu_start(stop, entry, count=1)
                assert cpu.reg_read(UC_ARM_REG_PC) == entry and cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 16
                if after_rdp_reply and any(e["event"] == "cold startup peer scheduled" for e in events):
                    alias = cpu.cpr_read(15, 0, 13, 0, 0, 0, False)
                    assert page_descriptor(cpu, alias + (entry & ~4095)) & 4095 == 0xaae
                    assert cpu.reg_read(UC_ARM_REG_SP) == word(selected + 24)
                if sender_packet is not None:
                    assert copied and word(selected + 24) == cpu.reg_read(UC_ARM_REG_SP)
                if timer_waiters is not None:
                    assert cpu.reg_read(UC_ARM_REG_SP) == timer_waiters[selected][0]
                events.append(dict(event="native task switch", state=word(task + 0x158), priority=word(task + 0x90), partition=partition, task=task, handle=handle,
                                   operation=operation, resume=resume, next_task=selected,
                                   pc=entry, sp=cpu.reg_read(UC_ARM_REG_SP), pages=len(pages)))
                if readings_registration is not None:
                    assert copied
                    events.append(readings_registration.complete(cpu, task, request))
                    return events
                if registration_page is not None:
                    assert copied and word(task + 0x118) == request and word(request + 40) == 0
                    assert word(task + 0x158) == 0 and word(request + 36) == local + 64
                    struct.pack_into("<4I", registration_page, local % 4096 + 64, 128, 0, 1024, 1)
                    assert cpu.mem_read(registration_pte & ~4095, 4096) == registration_page
                    events.append(dict(event=f"{label} queue registration reply", name=queue_name, task=task,
                                       cursor=local + 64, response_word=0, selected=selected))
                    return events
                if filesystem_path:
                    assert waiting_receive is not None and word(task + 0x158) == 21
                    if after_rdp_reply and word(waiting_receive.request + 40) != request:
                        assert runtime_filesystem_sends and runtime_filesystem_sends[-1].request == request
                        paired = waiting_receive.check_single_queued_client(cpu, pjfs_client, runtime_filesystem_sends[-1])
                        events.append(dict(event="PJFS client queued behind active transfer", client=task,
                                           request=request, paired=paired, worker=waiting_receive.worker))
                        return events
                    waiting_receive.check_delivery(cpu, struct.pack("<18I", *header), filesystem_path, request, local)
                    label = "rdp" if partition == 28 else PJFS_RUNTIME_CLIENTS[header[0]]
                    events.append(dict(event=f"{label} filesystem header and path delivered", worker=waiting_receive.worker,
                                       receive_request=waiting_receive.request, client=task, selected=selected,
                                       header_bytes=72, path_bytes=len(filesystem_path)))
                    return events
                if is_cold_platform_task and platform_receives and (handle, operation) == (1, 56):
                    platform, = platform_receives
                    assert platform.worker == task and word(task + 0x158) == 21
                    platform.verify_posted_receive(cpu)
                    posted, = (row for row in events if row["event"] == "xeplat rearmed receive without pending request")
                    assert posted["receiver"] == platform.request
                    events.append(dict(event="xeplat listener waiting after draining requests", task=task,
                                       receiver=platform.request, selected=selected))
                    return events
                if platform_send is not None:
                    assert platform_receives is not None
                    platform, = platform_receives
                    events.append(platform.complete(cpu, platform_send))
                    return events
                if blackbox_notice is not None:
                    assert word(selected + 0x90) == 190
                    events.append(blackbox_notice.complete(cpu, selected))
                    return events
                if tcpip_endpoint and xeplat_endpoint and partition == 34 and (handle, operation) == (1, 56):
                    assert events[0]["entry"] == BLACKBOX_HANDLER_ENTRY and word(task + 0x158) == 21
                    assert ready_tasks is not None and ready_tasks[selected] == 46
                    calls = [(row["handle"], row["operation"]) for row in events
                             if row["event"] == "initial task supervisor reply" and row["status"] == 0]
                    receives = (122, 121) if after_health_platform_reply else (101, 100)
                    assert calls[-6:] == [(receives[0], 59), (receives[1], 59), (50, 66), (1, 56), (50, 64), (50, 59)]
                    events.append(dict(event="native BLACKBOX handler reposted receives and waited", task=task,
                                       selected=selected))
                    return events
                if tcpip_endpoint and xeplat_endpoint and partition == 23 and operation == 54:
                    assert ready_tasks is not None and ready_tasks[selected] == 23
                    assert word(object_record(handle)) == handle << 6 | 6 and word(object_record(handle) + 16) == selected
                    assert entry == FUM_FIXUP_ENTRY and word(selected + 0x90) == 128
                    created = [row["r3"] for row in events if row.get("operation") == 24 and row["status"] == 0]
                    assert handle in created
                    return events
                if after_health_platform_reply and partition == 5 and operation == 54:
                    assert ready_tasks is not None and ready_tasks[selected] == 5 and entry == VRD_DISABLE_ENTRY
                    assert word(object_record(handle)) == handle << 6 | 6 and word(object_record(handle) + 16) == selected
                    assert any(row.get("operation") == 24 and row.get("r3") == handle and row["status"] == 0 for row in events)
                    return events
                if after_rdp_reply and operation == 153 and partition in (5, 14, 29):
                    wait = peer_wait(cpu, task, handle, object_record(handle))
                    if wait["event"] == "native peer timer wait":
                        assert any(row.get("operation") == 70 and row.get("handle") == handle and row.get("status") == 0
                                   for row in events)
                    else:
                        assert ready_tasks is not None and wait["owner"] in ready_tasks
                    if gpio is not None:
                        assert gpio.writes == 1 and gpio.reads == 256 and wait["remaining_q32"] == 214748364
                        events.append(dict(event="modeled GPIO polling before native sleep", task=task, reads=gpio.reads,
                                           writes=gpio.writes, physical=0x800000b8, value=0))
                    events.append(wait)
                    return events
                if after_rdp_reply and partition == 32 and (handle, operation) == (4, 98):
                    ref = object_record(handle)
                    target = word(ref + 32)
                    assert word(ref) == handle << 6 | 1 and word(target) & 63 == 6 and word(target + 16) == task
                    assert word(task + 0x158) == 5
                    events.append(dict(event="native expansion monitor suspended itself", task=task, selected=selected))
                    return events
                if cold_i2c is not None:
                    if task in cold_i2c.workers:
                        events.append(cold_i2c.check_worker_yield(cpu, task, selected, handle, operation))
                        return events
                    if task == cold_i2c.parent and selected in cold_i2c.workers:
                        created = [row["r3"] for row in events if row.get("operation") == 24 and row["status"] == 0]
                        assert operation == 54 and handle in created and entry == I2C_WORKER_ENTRY
                        return events
                    if operation == 153 and (task == cold_i2c.parent or events[0]["entry"] == I2C_FEEDER_ENTRY):
                        record = object_record(handle)
                        assert word(record) == handle << 6 | 7 and word(task + 0x158) == 21
                        assert word(record + 48) == 0x200ef33c
                        assert any(row.get("operation") == 70 and row.get("handle") == handle
                                   and row.get("status") == 0 for row in events)
                        seconds, fraction = struct.unpack("<2I", cpu.mem_read(0x200ef3dc, 8))
                        remaining = ((word(record + 32) - seconds) << 32) + word(record + 36) - fraction
                        if task == cold_i2c.parent:
                            assert handle == 47 and remaining == 1 << 32
                            label = "I2C parent"
                        else:
                            assert selected == cold_i2c.parent and remaining == 60 << 32
                            label = "I2C feeder"
                        events.append(dict(event=f"native {label} timer wait", task=task, handle=handle,
                                           record=record, remaining_q32=remaining, selected=selected))
                        return events
                if health_platform and (handle, operation) == (66, 153):
                    assert word(task + 0x158) == 21
                    return events
                if armed_handle and operation == 153:
                    assert handle == armed_handle and word(task + 0x158) == 21
                    return events
                if counter_reads and (handle, operation) == (67, 153):
                    assert word(task + 0x158) == 21 and word(task + 28) == resume
                    assert ready_tasks is not None and ready_tasks[selected] == 23
                    assert len(created_children) == 1 and word(created_children[65] + 0x158) == 0
                    timer = object_record(handle)
                    assert word(timer) == (handle << 6) | 7 and word(timer + 48) == 0x200ef33c
                    seconds, fraction = struct.unpack("<II", cpu.mem_read(0x200ef3dc, 8))
                    remaining = ((word(timer + 32) - seconds) << 32) + word(timer + 36) - fraction
                    assert remaining == interval_q32 and remaining > 0
                    events.append(dict(event="DHCPv6 client timer wait", task=task, timer=handle, record=timer,
                                       remaining_q32=remaining, selected=selected, control_task=created_children[65],
                                       board_counter=runtime_counter))
                    return events
                if tcpip_endpoint and partition == 22 and (handle, operation) == (4, 98):
                    assert word(word(object_record(4) + 32) + 16) == task and word(task + 0x158) == 5
                    assert len(created_children) == 3
                    return events
                if after_filesystem and partition == 3 and (handle, operation) == (4, 98):
                    assert word(word(object_record(4) + 32) + 16) == task and word(task + 0x158) == 5
                    assert ready_tasks is not None and ready_tasks[selected] == 23 and word(selected + 0x158) == 0
                    assert len(created_children) == 1 and word(created_children[57] + 0x158) == 0
                    assert fyi is not None and fyi.last_lookup == b"exit" and fyi.reads == [(32, 4, 0)] and not fyi.writes
                    fyi.check_labels(cpu)
                    return events
                if (after_filesystem and (partition in (10, 22) or after_rdp_reply and partition == 29)
                        and (handle, operation) == (1, 56)):
                    posted = [row["handle"] for row in events if row.get("operation") == 59 and row.get("status") == 0]
                    assert posted == {10: [59, 64], 22: [82, 88], 29: [94]}[partition] and word(task + 0x158) == 21
                    for posted_handle in posted:
                        request_slot = object_record(posted_handle)
                        assert word(request_slot) == (posted_handle << 6) | 5
                        assert (word(request_slot + 32) << 9) & 0xffffffff == task
                    if partition == 29:
                        endpoint = object_record(98)
                        assert word(endpoint) == 98 << 6 | 2 and word(endpoint + 12) == request_slot
                        assert word(request_slot + 40) == 127
                        events.append(dict(event="SNMP worker waiting on posted receive", task=task,
                                           request=request_slot, endpoint=endpoint, selected=selected))
                    return events
                if after_filesystem and partition == 12 and operation == 56:
                    assert handle == 1 and waiting_receive is not None and task == waiting_receive.worker
                    assert word(waiting_receive.request + 36) == waiting_receive.descriptor
                    return events
                if (backup_startup or (partition == 9 and runtime_counter == 10317500)) and (handle, operation) == (47, 153):
                    assert word(task + 0x158) == 21
                    return events
                if partition == 22 and not reply_address and (handle, operation) == (78, 153):
                    assert word(task + 0x158) == 21 and word(object_record(handle)) == (78 << 6) | 7
                    return events
                if tcpip_endpoint and any(row["event"] == "native InetServer transfer unpaired" for row in events):
                    assert operation == 152 and word(task + 0x158) == 0
                    return events
                if (tcpip_endpoint and not reply_address and operation == 153
                        and (partition in (2, 17, 23, 26) or after_health_platform_reply and partition == 5)):
                    record = object_record(handle)
                    assert word(record) == handle << 6 | 7 and word(task + 0x158) == 21
                    assert word(record + 48) == 0x200ef33c
                    seconds, fraction = struct.unpack("<2I", cpu.mem_read(0x200ef3dc, 8))
                    remaining = ((word(record + 32) - seconds) << 32) + word(record + 36) - fraction
                    assert remaining > 0 and any(row.get("operation") == 70 and row.get("handle") == handle
                                                 and row.get("status") == 0 for row in events)
                    if partition == 23:
                        assert events[0]["entry"] == FUM_FIXUP_ENTRY and remaining == 3 << 32
                        assert word(task + 0x78) == word(selected + 0x78)
                    if partition == 5:
                        assert events[0]["entry"] == VRD_DISABLE_ENTRY and remaining == 5 << 32
                        assert word(task + 0x78) == word(selected + 0x78)
                    label = {2: "STACKVAS", 5: "VRD child", 17: "svcsHost", 23: "FUM fixup task", 26: "network task"}[partition]
                    events.append(dict(event=f"native {label} timer wait", task=task, handle=handle,
                                       record=record, remaining_q32=remaining))
                    return events
                if after_filesystem and reply is None and (not reply_address or (
                        (svcsilo_board_word is not None or is_cold_platform_task) and (handle, operation) == (5, 152))):
                    assert (handle, operation) == (5, 152) and word(task + 0x158) == 0
                    if sender_packet is not None:
                        if copy_source_hook is not None:
                            assert copied and word(task + 0x118) == request and word(request + 40) == 0
                            assert word(request + 36) == local + 32
                            struct.pack_into("<8I", removal_page, local % 4096 + 16, 66, 0, 0, 1, 128, 138, 1024, 1)
                            assert cpu.mem_read(physical & ~4095, 4096) == removal_page
                            events.append(dict(event="service name removal reply", name=removed_name, task=task,
                                               response_word=138, descriptor=local, selected=selected))
                            return events
                        assert partition in (10, 13, 22, 29, 34, 46) and copied and word(task + 0x118) == request
                        assert word(request + 36) == local + 32 and word(request + 40) == 0
                        struct.pack_into("<8I", link_page, local % 4096 + 16, 66, registration_handle, 0, 1, 128, 0, 1024, 1)
                        assert cpu.mem_read(physical & ~4095, 4096) == link_page
                        events.append(dict(event=f"{registration_label} registration reply", task=task, name=registration_name,
                                           response_word=0, transferred=1, cursor=local + 32))
                    else:
                        events.append(resource_lookup.complete(cpu, task, request, partition,
                                      include_physical_reference=bool(tcpip_endpoint and partition in (8, 17, 25))))
                if reply is not None:
                    assert cpu.reg_read(UC_ARM_REG_SP) == word(selected + 24)
                    events.append(reply.completed(cpu))
                if timer_slice and expects_reply:
                    events[-1]["next_partition"] = sender_partition
                return events
            assert cpu.reg_read(UC_ARM_REG_PC) == target and word(0x203b5b4c) == task
            if frame_rows is not None:
                registers = (UC_ARM_REG_CPSR, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_R11, UC_ARM_REG_LR, UC_ARM_REG_R5)
                assert [cpu.reg_read(reg) for reg in registers] == [r[2] for r in frame_rows[:6]]
                completed = list(struct.iter_unpack("<4I", guest.mem_read(prefix + frame, 128)))
                assert [r[3] for r in completed] == [1] * 6 + [3, 1]
                assert completed[6][1:3] == (frame_rows[6][1] + frame_rows[6][2], 0)
                assert cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 16
                events.append(dict(event="initial task entered submitted frame", partition=partition, task=task,
                                   entry=target, stack=cpu.reg_read(UC_ARM_REG_SP), frame=frame))
            else:
                assert cpu.reg_read(UC_ARM_REG_CPSR) == status
            result = cpu.reg_read(UC_ARM_REG_R0)
            if after_health_platform_reply and partition == 34 and operation == 54:
                slot = object_record(handle)
                child = word(slot + 16)
                assert result == 0 and word(slot) == handle << 6 | 6 and word(child + 0x158) == 0
                assert word(child + 0x78) == word(task + 0x78)
                expected_name, expected_entry, label = (
                    (b"bb_service", 0x207fc, "service") if after_rdp_reply else (b"AHS Compression", 0x220ac, "compression"))
                assert (word(child + 28), word(child + 0x90)) == (expected_entry, 127)
                name, length = struct.unpack("<2I", cpu.mem_read(child + 0xc4, 8))
                assert length == len(expected_name) and cpu.mem_read(name, length) == expected_name
                events.append(dict(event=f"cold BLACKBOX {label} child activated", parent=task, child=child,
                                   handle=handle, entry=word(child + 28), priority=127))
            if (cold_i2c is not None and (handle, operation) == (5, 152)
                    and resource_lookup is not None and resource_lookup.name in I2C_DEVICE_NAMES):
                assert result == 0
                lookup = resource_lookup.complete(cpu, task, request, partition)
                cold_i2c.check_lookup(task, lookup)
                events.append(lookup)
            if platform_rearming:
                assert platform_receives is not None and result == 0
                platform, = platform_receives
                events.append(platform.complete_rearm(cpu))
                platform_rearming = False
            if platform_reply is not None:
                assert result == 0 and word(task + 0x158) == 0
                events.append(platform_reply.complete(cpu))
                return events
            if acquired_semaphore:
                assert result == 0 and word(task + 0x158) == 0
                depth, owner = struct.unpack("<2I", cpu.mem_read(acquired_semaphore + 28, 8))
                assert (depth, owner) == (1, task)
                owner_name = "xeplat" if is_cold_platform_task else filename.removesuffix(".elf")
                events.append(dict(event=f"native {owner_name} semaphore acquire", task=task, handle=handle,
                                   record=acquired_semaphore, owner=owner, depth=depth))
            if readings_registration is not None:
                assert copied and result == 0
                events.append(readings_registration.complete(cpu, task, request))
                return events
            if (partition == 17 or is_cold_uefi_task or is_vrd_service) and registration_page is not None and (handle, operation) == (5, 152):
                assert result == 0 and copied and word(task + 0x158) == 0
                assert word(task + 0x118) == request and word(request + 40) == 0 and word(request + 36) == local + 64
                struct.pack_into("<4I", registration_page, local % 4096 + 64, 128, 0, 1024, 1)
                assert cpu.mem_read(registration_pte & ~4095, 4096) == registration_page
                events.append(dict(event=f"{label} queue registration reply", name=queue_name, task=task,
                                   cursor=local + 64, response_word=0,
                                   board_counter=dispatch_counter if is_cold_platform_task else runtime_counter))
                return events
            if partition == 17 and sender_packet is not None and (handle, operation) == (5, 152):
                assert result == 0 and copied and copy_hook is not None
                assert word(task + 0x118) == request and word(request + 40) == 0 and word(request + 36) == local + 32
                if copy_source_hook is not None:
                    struct.pack_into("<8I", removal_page, local % 4096 + 16, 66, 0, 0, 1, 128, 138, 1024, 1)
                    assert cpu.mem_read(physical & ~4095, 4096) == removal_page
                    events.append(dict(event="xeplat name removal reply", task=task, name=removed_name, response_word=138))
                    cpu.hook_del(copy_source_hook)
                    copy_source_hook = None
                else:
                    struct.pack_into("<8I", link_page, local % 4096 + 16, 66, registration_handle, 0, 1, 128, 0, 1024, 1)
                    assert cpu.mem_read(physical & ~4095, 4096) == link_page
                    endpoint = word(server + 16)
                    assert endpoint != peer and word(peer) == registration_handle << 6
                    assert word(endpoint) & 63 == 2 and word(endpoint + 16) == server
                    events.append(dict(event="xeplat registration reply", task=task, name=registration_name,
                                       response_word=0, target=endpoint, server=server))
                cpu.hook_del(copy_hook)
                copy_hook = None
                sender_packet = None
                copy_destination = 0
                copied = False
                guest.context_restore(cpu.context_save())
                continue
            if (health_platform or (after_filesystem and partition in (1, 3, 16, 17, 23, 44))) and (handle, operation) == (5, 152):
                assert result == 0 and word(0x203b5b4c) == task
                events.append(resource_lookup.complete(cpu, task, request, partition))
                if resource_lookup.linked_semaphore or (partition == 1 and resource_lookup.name == "MRFYIRAM"):
                    return events
            if armed_handle and operation == 153:
                assert handle == armed_handle and remaining <= 0 and result == 0 and word(task + 0x158) == 0
                events.append(dict(event="elapsed timer wait returned", task=task, handle=handle,
                                   record=record, remaining_q32=remaining))
                armed_handle = 0
            if timeout_packet is not None:
                assert result == 0 and cpu.mem_read(diagnostic_page & ~4095, 4096) == timeout_packet
                events.append(dict(event="VSP timeout diagnostic" if partition == 16 else "HEALTH timeout diagnostic", task=task, length=length, message=message))
            output = cpu.reg_read(UC_ARM_REG_R3)
            if (rom_startup or backup_startup or early_dhcp_board or (tcpip_endpoint and partition == 22) or (
                    after_filesystem and partition in (3, 17))) and operation in (24, 54):
                assert result == 0 and ready_tasks is not None
                local_handle = output if operation == 24 else handle
                slot = object_record(local_handle)
                child = word(slot + 16)
                assert word(slot) == (local_handle << 6) | 6 and word(child + 0x78) == word(task + 0x78)
                if operation == 24:
                    assert child not in ready_tasks and local_handle not in created_children
                    assert (word(child + 28), word(child + 0x158)) == (0, 4)
                    created_children[local_handle] = child
                else:
                    assert created_children[local_handle] == child
                    child_name = bytes(cpu.mem_read(word(child + 0xc4), word(child + 0xc8))).decode("ascii")
                    entry = word(child + 28)
                    if partition == 17:
                        assert (entry, child_name) == (0x1125c, "xeplat_service")
                        assert tcpip_endpoint or local_handle == 56
                    elif partition == 3:
                        expected_child = (65, 0x1dee0, "DHCPv6_ctl") if counter_reads else (57, 0x10130, "DHCPv6_client")
                        if early_dhcp_board:
                            assert (entry, child_name) == expected_child[1:]
                            if not counter_reads:
                                assert not configuration_startup.dhcp_client
                                configuration_startup.dhcp_client = child
                        else:
                            assert (local_handle, entry, child_name) == expected_child
                    else:
                        assert (entry, child_name) == {
                            57: (0x118a8, "backup_service"), 62: (0x10650, "romchf_daemon"), 68: (0x10608, "romchf_service_TASK"),
                            74: (0x10a98, "romchf_service_MON")}[local_handle]
                    assert (word(child + 0x90), word(child + 0x158)) == (127, 0)
                    ready_tasks[child] = partition
                    if partition == 3 and not early_dhcp_board:
                        assert fyi_views is not None and fyi is not None and fyi_views[task] is fyi
                        fyi_views[child] = replace(fyi, reads=[], writes=[], last_lookup=None)
                    events.append(dict(event={3: "DHCPv6 child activated", 10: "backup child activated", 17: "svcsHost child activated", 22: "romchf child activated"}[partition], parent=task, child=child, handle=local_handle,
                                       name=child_name, entry=entry, priority=127))
            if reply is not None and after_filesystem and operation == 167:
                assert result == 0 and word(reply.receive.client.task + 0x158) == 0
                events.append(reply.completed(cpu))
                return events
            if receive is not None and operation == 59:
                assert result == 0 and not switched
                events.append(receive.completed(cpu))
            if repost_client is not None and operation == 59:
                assert result == 0 and waiting_receives and repost_path
                waiting_receives[-1].check_delivery(cpu, repost_client.header, repost_path,
                                                    repost_client.request, repost_client.descriptor)
                events.append(dict(event="PJFS repost delivered queued RDP request", worker=task,
                                   client=repost_client.task, descriptor=repost_client.descriptor))
                return events
            if sram_read and (handle, operation) == (5, 152):
                assert result == 0 and name == "MRFYIRAM"
                assert struct.unpack("<4I", cpu.mem_read(response, 16)) == (0, 0, 1024, 1)
                kind, acquired, unused, count = struct.unpack("<4I", guest.mem_read(prefix + nested, 16))
                assert (kind, unused, count) == (130, 0, 1)
                assert word(request + 36) == nested + 16
                events.append(dict(event="PJFS FYI reference returned", handle=acquired, name=name))
            if is_device_binding and after_filesystem:
                assert result == 0 and word(device_view + 48) == device_region and word(device_view + 60) == 1
                assert page_descriptor(cpu, prefix + device_local) == device_physical | 0xff2
                owner_name = {8: "HEALTH", 9: "i2c", 22: "romchf", 23: "FUM", 3: "DHCPv6", 24: "BMC",
                              25: "svcsILO", 40: "webserv"}[partition]
                events.append(dict(event=f"{owner_name} {device_name} mapping", local=device_local, physical=device_physical, pages=1))
            if fyi_remap:
                assert fyi is not None and result == 37
                fyi.check_mapping(cpu, prefix)
                events.append(dict(event="FUM FYI binding retained", task=task, status=result, local=fyi.local))
            if fyi is not None and not fyi_remap and (handle, operation) == (256, 21):
                assert result == 0
                fyi.check_mapping(cpu, prefix)
                if fyi_views is not None and (platform_client or partition in (1, 3, 10, 16, 22, 23, 31, 37, 42, 44)):
                    assert task not in fyi_views
                    fyi_views[task] = fyi
                events.append(dict(event={1: "DVI FYI mapping", 4: "embedded media FYI mapping", 8: "HEALTH FYI mapping",
                                          27: "console FYI mapping", 47: "NVDIMM FYI mapping", 49: "PMCI FYI mapping", 12: "PJFS FYI mapping", 38: "discovery FYI mapping",
                                          31: "SNTP FYI mapping", 37: "rsyslog FYI mapping", 42: "REST events FYI mapping",
                                          3: "DHCPv6 FYI mapping", 23: "FUM FYI mapping", 44: "SSH FYI mapping",
                                          13: "FSS FYI mapping", 16: "VSP FYI mapping", 10: "backup FYI mapping", 22: "romchf FYI mapping"}[partition], handle=fyi.handle, physical=fyi.physical,
                                   local=fyi.local, length=fyi.length))
            if region is not None and operation == 21 and object_record(handle) == region.destination:
                assert result == 0
                region.verify_mapping(cpu)
                guest.hook_add(UC_HOOK_CODE, after_first_store, begin=0x1782b9c, end=0x1782b9c)
                events.append(dict(event="private RAM region mapped", owner=region.owner, source=region.source,
                                   destination=region.destination, page=region.page, physical=region.physical))
            if ready_tasks is not None and partition == 12 and operation == 54:
                assert result == 0
                record = object_record(handle)
                assert word(record) == (handle << 6) | 6
                child = word(record + 16)
                previously_created = configuration_resume and handle == configuration_startup.worker_handle
                if previously_created:
                    assert child == configuration_startup.worker
                    ready_tasks[child] = partition
                else:
                    assert any(row.get("operation") == 24 and row.get("r3") == handle for row in events)
                assert word(child + 0x78) == word(task + 0x78) and word(child + 0x158) == 0
                name = bytes(cpu.mem_read(word(child + 0xc4), word(child + 0xc8))).decode("ascii")
                if name == "report_diags":
                    assert local_slot(cpu, word(task + 0x78), 87) == record and word(child + 0x90) == 120
                    ready_tasks[child] = partition
                events.append(dict(event="PJFS child activated", parent=task, child=child, handle=handle,
                                   name=name, entry=word(child + 28), priority=word(child + 0x90)))
            if timer_slice:
                assert result == 0
                if operation == 67:
                    timer = output
                    assert timer > 0
            elif not resumed and index == 0:
                assert (handle, operation, result, output) == (4, 30, 0, 0x180f)
            if frame_rows is None:
                events.append(dict(event="initial task supervisor reply", partition=partition, handle=handle,
                                   operation=operation, resume=resume, status=result, r3=output))
            if readings_probe is not None and (handle, operation) == (12, 7):
                assert result == 0 and not readings_probe.mapped_pages
                readings_probe.map_readings(cpu, guest, word(object_record(12) + 32), output, dram_base, dram, pages)
            for page, old in list(pages.items()):
                if page_descriptor(cpu, page) != old:
                    guest.mem_unmap(page, 4096)
                    del pages[page]
            guest.context_restore(cpu.context_save())
    finally:
        if configuration_hook is not None:
            cpu.hook_del(configuration_hook)
        if endpoint_hook is not None:
            cpu.hook_del(endpoint_hook)
        if slot_hook is not None:
            cpu.hook_del(slot_hook)
        if copy_source_hook is not None:
            cpu.hook_del(copy_source_hook)
        if copy_hook is not None:
            cpu.hook_del(copy_hook)
        if send_hook is not None:
            cpu.hook_del(send_hook)
        if reply_hook is not None:
            cpu.hook_del(reply_hook)
        if dispatch_hook is not None:
            cpu.hook_del(dispatch_hook)
        cpu.hook_del(hook)
    raise AssertionError(f"Partition {partition} exceeded the initial-task service budget")
