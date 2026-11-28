"""Follow the same kernel from TCP/IP publication to application dispatch."""

import ctypes
import struct
from dataclasses import dataclass, field

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_SP

from health_boot_retry import check_cold_health_pjfs
from initial_task_loader import construct_initial_tasks
from kernel_network_service import IDLE, PUBLISH_RETURN, BoardCounter, dispatch_timer
from retry_lookup import local_slot, word
from root_image_resource import check_image_buffer_request, check_loaded_image, run_until_instruction


DECODE = 0x200312d4
LOADER_ENTRY = 0x2000dcac


@dataclass
class ImageBootTrace:
    """Record the image requests made by ILOMAIN and serviced by gkimg."""

    root: int
    child: int = 0
    buffer: int = 0
    lookups: list[int] = field(default_factory=list)
    events: list[dict[str, int | str]] = field(default_factory=list)

    def observe(self, cpu: Uc, pc: int, size: int, data: object) -> None:
        """Check the owner and operands at each observed image boot instruction."""
        task = word(cpu, 0x203b5b4c)
        result = cpu.reg_read(UC_ARM_REG_R0)
        if pc == 0x20021bdc:
            assert not self.child and task != self.root
            name, length = struct.unpack("<II", cpu.mem_read(task + 0xc4, 8))
            assert bytes(cpu.mem_read(name, length)) == b"gkimg" and word(cpu, task + 0x90) == 127
            self.child = task
            self.events.append(dict(phase="gkimg entry", task=task, entry=pc, priority=127))
        elif pc == 0x200357cc:
            assert task == self.root
            self.lookups.append(result)
            self.events.append(dict(phase="native CONGKIMG lookup returned", task=task, status=result))
        elif pc == 0x20035970:
            assert self.child and not self.buffer
            self.buffer, capacity = check_image_buffer_request(cpu, self.root)
            cpu.mem_map(self.buffer, capacity, 3)
            self.events.append(dict(phase="ILOMAIN provides image buffer", address=self.buffer, capacity=capacity,
                                    task=task, service=7))
        elif pc == 0x200359d8:
            assert task == self.root and result == 0
            returned = word(cpu, cpu.reg_read(UC_ARM_REG_SP) + 52)
            assert returned == 5 * 64
            self.events.append(dict(phase="ILOMAIN catalog reply", task=task, status=result, returned_bytes=returned))
        else:
            assert self.buffer and task == self.root
            assert (cpu.reg_read(UC_ARM_REG_R1), cpu.reg_read(UC_ARM_REG_R3)) == (3, 0x448)
            self.events.append(dict(phase="ILOMAIN selected image request", service=3, argument=0x448))


def run_image_requests(cpu: Uc, idle: int, counter: BoardCounter, trace: ImageBootTrace) -> None:
    """Let the native scheduler advance from InetServer publication to decoding."""
    assert cpu.reg_read(UC_ARM_REG_PC) == PUBLISH_RETURN

    def stop(machine: Uc, pc: int, size: int, data: object) -> None:
        """Yield at Idle or the entered image decoder."""
        machine.emu_stop()

    hooks = [cpu.hook_add(UC_HOOK_CODE, trace.observe, begin=pc, end=pc)
             for pc in (0x20021bdc, 0x200357cc, 0x20035970, 0x200359d8, 0x20035acc)]
    hooks.extend(cpu.hook_add(UC_HOOK_CODE, stop, begin=pc, end=pc) for pc in (IDLE, DECODE))
    try:
        cpu.emu_start(PUBLISH_RETURN, 0, count=4000000)
        for _ in range(16):
            if cpu.reg_read(UC_ARM_REG_PC) == DECODE:
                break
            due = dispatch_timer(cpu, idle, counter)
            trace.events.append(dict(event="modeled clock interrupt at native deadline", counter=due))
            cpu.reg_write(UC_ARM_REG_R0, idle)
            cpu.emu_start(0x200b0a00, 0, count=4000000)
    finally:
        for hook in hooks:
            cpu.hook_del(hook)
    assert cpu.reg_read(UC_ARM_REG_PC) == DECODE and trace.lookups == [138, 0] and trace.buffer


def check_network_application_boot(cpu: Uc, namespace: int, counter: BoardCounter, clock_hook: int,
                                   dram: ctypes.Array[ctypes.c_char], inet_server: int,
                                   finish_pjfs_clients: bool = False,
                                   tcpip_endpoint: int = 0,
                                   svcsilo_board_word: int | None = None) -> list[dict[str, int | str]]:
    """Verify native image loading and startup using the network boot machine."""
    first_task = 128 + word(cpu, 0x203b5b0c)
    root = word(cpu, local_slot(cpu, namespace, first_task) + 16)
    idle = word(cpu, local_slot(cpu, namespace, first_task + 2) + 16)
    trace = ImageBootTrace(root)
    run_image_requests(cpu, idle, counter, trace)
    assert bytes(cpu.mem_read(0x802000b6, 2)) == b"\x00\x80"
    trace.events.append(dict(event="native board halfword updated", address=0x802000b6, value=0x8000))
    run_until_instruction(cpu, LOADER_ENTRY, 4000000000)
    image, metadata = check_loaded_image(cpu, trace.buffer, (root, idle, trace.child), trace.events)
    cpu.hook_del(clock_hook)
    partition_table = word(cpu, metadata + 4)
    startup = construct_initial_tasks(cpu, image, metadata, partition_table, namespace, dram,
                                      startup_stage="image-buffer", hold_retry_clock=True, inet_server=inet_server)
    trace.events.extend(startup)
    trace.events.extend(check_cold_health_pjfs(cpu, image, partition_table, namespace, dram, inet_server,
                                               startup, finish_pjfs_clients=finish_pjfs_clients,
                                               tcpip_endpoint=tcpip_endpoint, svcsilo_board_word=svcsilo_board_word))
    return trace.events
