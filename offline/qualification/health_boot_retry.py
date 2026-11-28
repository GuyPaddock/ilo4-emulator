"""Resume HEALTH from the first libc timer on the continuous network boot."""

import ctypes
import struct

from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_PC

import root_timer
from dispatched_startup import check_initial_partition, check_server_registration
from retry_lookup import RetryLookups, local_slot, word


def queue_application_clock(cpu: Uc) -> tuple[int, int]:
    """Model clock interrupt entry and retain the active application frame."""
    assert cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 16
    deadline = root_timer.q32(cpu, word(cpu, 0x200ef3c0))
    context = cpu.context_save()
    try:
        cpu.reg_write(UC_ARM_REG_CPSR, 0x93)
        cpu.cpr_write(15, 0, 13, 0, 0, 0, False, 0)
        counter = root_timer.queue_next_clock_deadline(cpu, root_timer.deliver_clock_interrupt)
    finally:
        cpu.context_restore(context)
    return counter, deadline


def check_cold_health_pjfs(cpu: Uc, image: bytes, partitions: int, dram_base: int,
                           dram: ctypes.Array[ctypes.c_char], inet_server: int,
                           startup: list[dict[str, int | str]],
                           finish_pjfs_clients: bool = False,
                           tcpip_endpoint: int = 0,
                           svcsilo_board_word: int | None = None) -> list[dict[str, int | str]]:
    """Follow stock clock delivery, ResourceManager lookup replies and PJFS sends."""
    tasks = {int(row["task"]): int(row["partition"]) for row in startup if row["event"] == "initial task frame"}
    health, = (task for task, partition in tasks.items() if partition == 8)
    tasks.update((int(row["child"]), 12) for row in startup if row["event"] == "PJFS child activated")
    registration, = (row for row in startup if row["event"] == "PJFS registration reply")
    assert registration["name"] == "PJFSClientConnection" and registration["response_word"] == 0
    endpoint = int(registration["transferred"])
    lookups = RetryLookups(health, endpoint, has_preceding_lookup=True)
    waiters = [row for row in startup if row["event"] == "native task switch" and row["operation"] == 153]
    health_wait, = (row for row in waiters if row["task"] == health)
    priorities = {int(row["task"]): int(row["priority"]) for row in waiters}
    retry_clients = {task for task, priority in priorities.items() if priority == health_wait["priority"]}
    timer = local_slot(cpu, word(cpu, health + 0x78), int(health_wait["handle"]))
    assert word(cpu, timer) & 63 == 7 and word(cpu, health + 0x158) == 21
    health_deadline = root_timer.q32(cpu, timer + 32)
    events = check_health_retry_wake(cpu, image, partitions, dram_base, dram, inet_server, tasks,
                                     lookups, priorities, health_deadline)
    for _ in range(2 * len(retry_clients)):
        active = word(cpu, 0x203b5b4c)
        assert active in retry_clients and cpu.reg_read(UC_ARM_REG_PC) == word(cpu, active + 28)
        events.extend(check_initial_partition(cpu, image, partitions, tasks[active], dram_base, dram, {},
                                              resumed=True, lookups=lookups, inet_server=inet_server))
        if len(lookups.client_sends) == len(retry_clients):
            break
    assert not lookups.requests and {send.task for send in lookups.client_sends} == retry_clients
    request, = (send for send in lookups.client_sends if send.task == health)
    command, = struct.unpack_from("<I", request.header)
    assert lookups.health_handle and command == 1 and len(request.header) == 72
    assert word(cpu, health + 0x158) == 21 and word(cpu, health + 0x124) == request.request
    events.append(lookups.check_preceding_reply(cpu))
    events.append(dict(event="native PJFS clients queued", clients=len(lookups.client_sends),
                       endpoint=endpoint, health=health, health_handle=lookups.health_handle,
                       health_request=request.request, health_command=command))
    board_sample, = struct.unpack("<H", cpu.mem_read(0xc000000c, 2))
    events.extend(check_server_registration(cpu, image, partitions, dram_base, dram, tasks, {}, health,
                                           endpoint, int(registration["retained"]), client_sends=lookups.client_sends,
                                           has_shared_boot_fyi=True, finish_cold_pjfs=finish_pjfs_clients,
                                           sram_fill=0 if finish_pjfs_clients else None,
                                           i2c_inputs=(board_sample, 5) if finish_pjfs_clients else None,
                                           dhcp_counter=12885025344 if finish_pjfs_clients else None,
                                           inet_server=inet_server, tcpip_endpoint=tcpip_endpoint,
                                           svcsilo_board_word=svcsilo_board_word))
    return events


def check_health_retry_wake(cpu: Uc, image: bytes, partitions: int, dram_base: int,
                            dram: ctypes.Array[ctypes.c_char], inet_server: int,
                            tasks: dict[int, int], lookups: RetryLookups, priorities: dict[int, int],
                            health_deadline: int) -> list[dict[str, int | str]]:
    """Deliver earlier native deadlines before allowing the lookup queue to drain."""
    events: list[dict[str, int | str]] = []
    for _ in range(len(tasks)):
        active = word(cpu, 0x203b5b4c)
        assert cpu.reg_read(UC_ARM_REG_PC) == word(cpu, active + 28)
        counter, deadline = queue_application_clock(cpu)
        assert deadline <= health_deadline
        events.append(dict(event="modeled clock interrupt at application deadline", task=active,
                           counter=counter, deadline_q32=deadline))
        events.extend(check_initial_partition(cpu, image, partitions, tasks[active], dram_base, dram, {},
                                               resumed=True, ready_tasks=tasks, inet_server=inet_server,
                                               retry_waiter_priorities=priorities,
                                               lookups=lookups if deadline == health_deadline else None))
        assert word(cpu, 0x203b5b54) == 0
        if deadline == health_deadline:
            assert word(cpu, lookups.health + 0x158) == 0 and word(cpu, lookups.health + 0x90) == priorities[lookups.health]
            events.append(dict(event="HEALTH timer made task runnable", task=lookups.health, counter=counter,
                               priority=priorities[lookups.health], selected=word(cpu, 0x203b5b4c)))
            return events
        assert word(cpu, lookups.health + 0x158) == 21
    raise AssertionError("HEALTH's native retry timer did not expire")
