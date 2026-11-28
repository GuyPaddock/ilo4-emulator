"""Trace stock HEALTH startup and a separately seeded thermal worker schedule."""

import argparse
import hashlib
import json
import struct
from datetime import datetime
from pathlib import Path
from typing import TextIO
from collections.abc import Callable

import unicorn
from unicorn import Uc, UcError
from unicorn.arm_const import (UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_R0,
                                UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6)

from filesystem_reply import FilesystemReply
from child_association import ChildAssociation
from curve_output import ZONE_RECORDS, captured_pieces
from health_objects import HealthObjects, processor_class
from integration import TABLE, REGISTER, OutputPasses, execute, read, store
from rear_fan_handover import configure_rear_channels, rear_report
from scan_history import Scan, run_scans
from stock_tail import IMAGE_HASH
from task_timeslice import LIBC_BIAS, check_worker
from report_task import HEALTH_BIAS, substitute


class Trace:
    """Associate CPU and memory observations with the active task and scenario clock."""

    def __init__(self, stream: TextIO, enabled: set[str], budget: int) -> None:
        """Start a fresh run with a global instruction limit."""
        self.stream = stream
        self.enabled = enabled
        self.budget = budget
        self.count = 0
        self.task = "startup"
        self.ms = 0

    def record(self, kind: str, *fields: int) -> None:
        """Stream selected events in execution order."""
        if kind in self.enabled:
            print(json.dumps([self.ms, self.task, kind, *fields]), file=self.stream)

    def attach(self, cpu: Uc) -> None:
        """Observe actual guest accesses and instruction dispatch."""
        def instruction(machine: Uc, pc: int, size: int, data: object) -> None:
            """Enforce the budget even across context switches."""
            self.count += 1
            if self.count > self.budget:
                raise RuntimeError(f"instruction budget at {self.task} {pc:#x}")
            if self.task in ("fan", "report"):
                top = 0x90000 if self.task == "fan" else 0xA0000
                if not top - 8192 <= machine.reg_read(UC_ARM_REG_SP) <= top:
                    raise RuntimeError(f"{self.task} exceeded modeled stack at {pc:#x}")
            self.record("instruction", pc, size)
            self.record("stack", pc, machine.reg_read(UC_ARM_REG_SP))

        def memory(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Record guest reads and writes with the accessing instruction."""
            self.record("memory", machine.reg_read(UC_ARM_REG_PC), access, address, size, value)

        cpu.hook_add(unicorn.UC_HOOK_CODE, instruction)
        if "branch" in self.enabled:
            cpu.hook_add(unicorn.UC_HOOK_BLOCK, lambda m, pc, size, d: self.record("branch", pc, size))
        if "memory" in self.enabled:
            cpu.hook_add(unicorn.UC_HOOK_MEM_READ | unicorn.UC_HOOK_MEM_WRITE, memory)


def initial_task(image: bytes, offset: int, translate: int, partition: int = 8) -> tuple[int, int]:
    """Resolve the named initial task in the selected partition."""
    count, table = struct.unpack_from("<II", image, offset + 8)
    records = [struct.unpack_from("<16I", image, translate + table + i * 64)
               for i in range(count)]
    [(index, record)] = [(i, record) for i, record in enumerate(records) if record[0] == partition]
    name, path = (image[translate + ptr:translate + ptr + 96].partition(b"\0")[0]
                  for ptr in record[8:10])
    component = {8: b"health", 12: b"pjfs"}[partition]
    assert name == b"Initial" and path.endswith(b"\\" + component + b"\\bin\\" + component + b".elf")
    return index, record[1]


def initial_stack(image: bytes, offset: int, translate: int, task_index: int) -> tuple[int, int, str]:
    """Resolve a boot task's stack-region reference to its ELF NOBITS section and local bounds."""
    partition_count, partitions, task_count, tasks = struct.unpack_from("<4I", image, offset)
    assert task_index < task_count
    owner, _, slot = struct.unpack_from("<3I", image, translate + tasks + task_index * 64)
    assert owner < partition_count
    _, region_count, regions = struct.unpack_from("<3I", image, translate + partitions + owner * 64)
    assert slot < region_count
    kind, _, base, length, segment = struct.unpack_from("<5I", image, translate + regions + slot * 32)
    ph, sh = struct.unpack_from("<II", image, 28)
    ph_size, ph_count, sh_size, sh_count, names_index = struct.unpack_from("<5H", image, 42)
    assert kind == 1 and segment < ph_count
    ptype, _, address, _, file_size, capacity, rights = struct.unpack_from("<7I", image, ph + ph_size * segment)
    assert ptype == 1 and rights & 2 and file_size == 0 and capacity == length
    names = struct.unpack_from("<I", image, sh + names_index * sh_size + 16)[0]
    matches = []
    for i in range(sh_count):
        name, section_type, _, start, _, size = struct.unpack_from("<6I", image, sh + i * sh_size)
        if section_type == 8 and start == address and size == capacity:
            start_name = names + name
            matches.append(image[start_name:image.index(b"\0", start_name)].decode())
    assert len(matches) == 1 and matches[0].endswith(".stack")
    return base, base + length, matches[0]


def map_partition(cpu: Uc, image: bytes, translate: int, partitions: int, partition: int) -> list[dict[str, int | bool]]:
    """Load a partition's segment-backed regions at their declared local addresses."""
    count, table = struct.unpack_from("<II", image, translate + partitions + partition * 64 + 4)
    headers = struct.unpack_from("<I", image, 28)[0]
    stride = struct.unpack_from("<H", image, 42)[0]
    regions = []
    for index in range(count):
        kind, flags, base, length, segment = struct.unpack_from("<5I", image, translate + table + 32 * index)
        item = dict(index=index, base=base, length=length, segment=segment, mapped=False)
        regions.append(item)
        if kind != 1:
            continue
        ptype, source, _, _, size, capacity, rights = struct.unpack_from("<7I", image, headers + segment * stride)
        assert ptype == 1 and size <= capacity == length
        perms = 5 if rights == flags == 5 else 3
        cpu.mem_map(base, length, perms)
        if size:
            cpu.mem_write(base, image[source:source + size])
        item.update(mapped=True, file_bytes=size, permissions=perms)
    return regions


def startup(image: bytes, trace: Trace, error_probe: bool = False, tagged_launch: bool = False,
            explore: bool = False, reject_region: bool = False, probe_clocks: bool = False,
            accept_region: bool = False, missing_file: bool = False,
            parent_scheduling: tuple[int, int] | None = None, transfer_first_child: bool = False,
            write_child_name: bool = False, omit_name_storage: bool = False,
            apply_child_priority: bool = False, set_child_timer: bool = False, complete_first_packet: bool = False,
            clock_classes: tuple[int, int] = (0, 0), boot_stack_reserve: int | None = None,
            submit_child_frame: Callable[[Uc, int, int], tuple[int, int]] | None = None,
            set_child_stack_register: Callable[[int], None] | None = None,
            child_association: ChildAssociation | None = None, explore_message: bool = False,
            model_space_owner: bool = False, region_attributes: int | None = None,
            unbound_service: bool = False, set_clock_epoch: bool = False, broker_reply: Callable[[bytes], int | None] | None = None,
            filesystem_reply: FilesystemReply | None = None, partition: int = 8,
            application_cpu: Uc | None = None, allocate_initial_semaphore: Callable[[], int] | None = None) -> dict:
    """Execute an initial task from its boot entry with selected modeled services."""
    cpu = application_cpu if application_cpu is not None else Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_ARM)
    offset = 0x16596FC
    translate = offset - 0x3D85000
    partitions = struct.unpack_from("<I", image, offset + 4)[0]
    regions = map_partition(cpu, image, translate, partitions, partition)
    task_index, entry = initial_task(image, offset, translate, partition)
    if boot_stack_reserve is None:
        stack_base, stack_top = 0x4000000, 0x4002000
        cpu.mem_map(stack_base, stack_top - stack_base, 3)
        launch_sp = stack_top
    else:
        stack_base, stack_top, section = initial_stack(image, offset, translate, task_index)
        assert section == {8: ".health.Initial.stack", 12: ".pjfs.Initial.stack"}[partition]
        if boot_stack_reserve < 0 or boot_stack_reserve >= stack_top - stack_base or boot_stack_reserve % 8:
            raise ValueError("initial stack reservation must fit and preserve eight-byte alignment")
        launch_sp = stack_top - boot_stack_reserve
    cpu.reg_write(UC_ARM_REG_SP, launch_sp)
    descriptor = translate + partitions + partition * 64
    objects = struct.unpack_from("<I", image, descriptor + 20)[0]
    assert struct.unpack_from("<3I", image, translate + objects + 3 * 32) == (4, task_index, 0)
    if tagged_launch:
        for reg, tag in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2), (17, 34, 51), strict=True):
            cpu.reg_write(reg, tag)
    trace.attach(cpu)
    trace.record("task", partition, task_index, entry)
    boundary = {}
    if boot_stack_reserve is not None:
        boundary["initial_stack"] = dict(section=section, lower=stack_base, upper=stack_top, launch_sp=launch_sp)
    if explore_message:
        child_association.initialize_parent_stack(stack_base, stack_top)
    assumptions = []
    processor_result = {}
    constructor_events = []
    static_count = struct.unpack_from("<I", image, descriptor + 16)[0]
    namespace = HealthObjects(1 + static_count) if explore else None

    if parent_scheduling:
        def observe_creation(machine: Uc, pc: int, size: int, data: object) -> None:
            """Record the child entry requested by libc before allocating its stack."""
            name = read(machine, machine.reg_read(UC_ARM_REG_SP), 4)
            label = bytes(machine.mem_read(name, 64)).split(b"\0", 1)[0].decode() if name else None
            constructor_events.append(dict(name=label, requested_priority=machine.reg_read(UC_ARM_REG_R0),
                                           requested_entry=machine.reg_read(UC_ARM_REG_R1),
                                           requested_stack=machine.reg_read(UC_ARM_REG_R3),
                                           caller=machine.reg_read(UC_ARM_REG_LR)))

        cpu.hook_add(unicorn.UC_HOOK_CODE, observe_creation, begin=0x9334D8 + LIBC_BIAS,
                     end=0x9334D8 + LIBC_BIAS)

    if complete_first_packet:
        def observe_context(machine: Uc, pc: int, size: int, data: object) -> None:
            """Record the child entry and SP at libc's shared context submission site."""
            child = machine.reg_read(UC_ARM_REG_R0)
            frame = machine.reg_read(UC_ARM_REG_R1)
            boundary["prepared_context"] = dict(task=child, frame=frame, entry=read(machine, frame + 24, 4),
                                                initial_sp=read(machine, frame + 40, 4))

        cpu.hook_add(unicorn.UC_HOOK_CODE, observe_context, begin=0x931E14 + LIBC_BIAS,
                     end=0x931E14 + LIBC_BIAS)

    if error_probe:
        def output_pointer(machine: Uc, pc: int, size: int, data: object) -> None:
            """Capture the caller-owned result slot before the wrapper saves registers."""
            boundary["output_slot"] = machine.reg_read(UC_ARM_REG_R1)

        cpu.hook_add(unicorn.UC_HOOK_CODE, output_pointer, begin=0x1782554, end=0x1782554)

    cold_context = cpu.context_save() if child_association else None
    suspended_parent = None
    waiting_child = None

    def dispatch_first_child(machine: Uc) -> None:
        """Suspend the parent and dispatch the selected child from the prepared register frame."""
        nonlocal suspended_parent
        assert child_association and cold_context is not None and namespace and suspended_parent is None
        suspended_parent = machine.context_save()
        entry, sp, lr, r4, r5 = child_association.child_registers()
        task_id = boundary["accepted_frame"]["task"]
        namespace.dispatch(task_id, entry, sp)
        machine.context_restore(cold_context)
        for reg, value in ((UC_ARM_REG_LR, lr), (UC_ARM_REG_R4, r4), (UC_ARM_REG_R5, r5),
                           (UC_ARM_REG_SP, sp), (UC_ARM_REG_PC, entry)):
            machine.reg_write(reg, value)
        trace.task = "AspaceErrorHandler"
        trace.record("task", task_id, entry, sp)
        assumptions.append("modeled context switch restores submitted child registers; other registers use launch defaults")

    def dispatch_message(machine: Uc, receiver: int) -> None:
        """Service the pending dispatch before returning to either application context."""
        stack = boundary["initial_stack"]
        boundary["dispatch_transfer"] = child_association.dispatch_matched_request(receiver)
        boundary["first_descriptor"] = child_association.transfer_descriptor(
            machine, (stack["lower"], stack["upper"]), tuple(boundary["child_bounds"]["stored"]))
        boundary["exploratory_scheduler_modes"] = child_association.compare_scheduler_modes()
        if explore_message:
            first = boundary["first_descriptor"]
            boundary["exploratory_message"] = child_association.transfer_remaining_descriptors(
                machine, first["source"], first["destination"], (stack["lower"], stack["upper"]),
                tuple(boundary["child_bounds"]["stored"]))
            message = boundary["exploratory_message"]
            for handle, source in message["bindings"]:
                namespace.receive_reference(handle, source)
            message["suspensions"] = child_association.suspensions
            message["returned"] = child_association.resume_message_child(machine)
            namespace.current = boundary["accepted_frame"]["task"]
            trace.task = "returned-child"
            trace.record("task", namespace.current, machine.reg_read(UC_ARM_REG_PC), machine.reg_read(UC_ARM_REG_SP))
        else:
            machine.emu_stop()

    def kernel(machine: Uc, number: int, data: object) -> None:
        """Stop at the first unmodeled kernel operation with caller evidence."""
        nonlocal suspended_parent, waiting_child
        boundary.update(interrupt=number, r0=machine.reg_read(UC_ARM_REG_R0),
                        r1=machine.reg_read(UC_ARM_REG_R1), lr=machine.reg_read(UC_ARM_REG_LR))
        if tagged_launch:
            boundary["launch_r0_r1_r2"] = [17, 34, 51]
        trace.record("kernel", machine.reg_read(UC_ARM_REG_PC), boundary["r0"], boundary["r1"],
                     machine.reg_read(UC_ARM_REG_R2), machine.reg_read(UC_ARM_REG_R3))
        if trace.task == "returned-child":
            message = boundary["exploratory_message"]
            call = dict(handle=boundary["r0"], operation=boundary["r1"],
                        pc=machine.reg_read(UC_ARM_REG_PC), argument=machine.reg_read(UC_ARM_REG_R3))
            message.setdefault("child_calls", []).append(call)
            allocations = message.setdefault("allocations", [])
            if allocations:
                last = allocations[-1]
                assert read(machine, last["destination"], 4) == last["r3"]
            if (call["handle"], call["operation"], call["argument"]) == (1, 56, 1) and "event" not in message:
                message["event"] = child_association.complete_task_call(machine, child_association.wait_request)
            elif (call["handle"], call["operation"], call["argument"]) == (276, 63, 2) and "allocation_error" not in message:
                destination = read(machine, machine.reg_read(UC_ARM_REG_SP), 4)
                reply = child_association.complete_task_call(machine, child_association.child_allocator)
                if reply["status"]:
                    message["allocation_error"] = dict(**reply, destination=destination)
                else:
                    assert reply["r3"] == namespace.allocate()
                    allocations.append(dict(**reply, destination=destination))
            elif call["operation"] == 188 and namespace.references.get(call["handle"]) == 4 and "reference_reply" not in message:
                message["reference_reply"] = child_association.complete_task_call(machine, child_association.reference_query)
            elif call["operation"] == 137 and namespace.references.get(call["handle"]) == 4 and "mask_reply" not in message:
                message["mask_reply"] = child_association.complete_task_call(machine, child_association.mask_setter)
            elif call["operation"] == 111 and namespace.references.get(call["handle"]) == 4:
                message["field_reply"] = child_association.complete_task_call(machine, child_association.parent_field_setter)
                assert child_association.cpu.mem_read(0x10400 + 0x15c, 4) == struct.pack("<I", call["argument"])
            elif call["operation"] == 59 and namespace.references.get(call["argument"]) and any(
                    item["r3"] == call["handle"] for item in allocations):
                reply = child_association.complete_task_call(machine, child_association.peer_request)
                assert reply["status"] == 0
                message.setdefault("posted_receives", []).append([call["handle"], call["argument"]])
            elif call["operation"] == 66 and call["handle"] == boundary["child_allocation"]["handle"]:
                result = child_association.finish_message(machine, call["handle"])
                message["completion"] = result
                namespace.current = 4 if result["task"] == 0x10400 else 276
                trace.task = "completed-parent" if namespace.current == 4 else "completed-child"
                trace.record("task", namespace.current, result["pc"], machine.reg_read(UC_ARM_REG_SP))
            else:
                machine.emu_stop()
        elif trace.task in ("completed-child", "completed-parent"):
            message = boundary["exploratory_message"]
            service = (boundary["r0"], boundary["r1"])
            message.setdefault("after_completion", []).append(dict(task=namespace.current, handle=service[0],
                operation=service[1], argument=machine.reg_read(UC_ARM_REG_R3), pc=machine.reg_read(UC_ARM_REG_PC)))
            if trace.task == "completed-child" and service == (1, 56) and len(message.get("child_waits", [])) < 4:
                result = child_association.schedule_child_call(machine, child_association.wait_request,
                                                               child_association.direct_base)
                message.setdefault("child_waits", []).append(result)
                if result["task"] == 0x10400:
                    namespace.current = 4
                    trace.task = "completed-parent"
                    trace.record("task", 4, result["pc"], result["sp"])
            elif trace.task == "completed-child" and service == (boundary["child_allocation"]["handle"], 59):
                message["renewed_receive"] = child_association.complete_task_call(machine, child_association.peer_request)
            elif trace.task == "completed-parent" and model_space_owner and service == (1, 93):
                reply = child_association.complete_task_call(machine, child_association.semaphore_allocator)
                handle = namespace.create_semaphore()
                assert reply["status"] == 0 and reply["r3"] == handle
                assert child_association.cpu.mem_read(child_association.space + 0x38, 4) == struct.pack("<I", handle)
                message.setdefault("parent_semaphores", []).append(dict(handle=handle, wrapper=boundary["lr"]))
            elif trace.task == "completed-parent" and model_space_owner and service[1] == 7 and 257 <= service[0] <= 271:
                handle = service[0]
                kind, owner, index = struct.unpack_from("<3I", image, translate + objects + 32 * (handle - 1))
                assert (kind, owner) == (3, 8) and index < len(regions)
                region = regions[index]
                reply = child_association.query_local_region(machine, handle, region["base"], region["length"], region_attributes)
                message.setdefault("region_queries", []).append(dict(handle=handle, index=index, **reply))
            elif trace.task == "completed-parent" and region_attributes is not None and service[1] == 8 and 257 <= service[0] <= 271:
                reply = child_association.complete_task_call(machine, 0x200A8C30)
                assert reply["status"] == 0 and reply["r3"] == region_attributes
                message.setdefault("attribute_queries", []).append(dict(handle=service[0], attributes=reply["r3"]))
            elif trace.task == "completed-parent" and region_attributes is not None and service[1] == 6 and 257 <= service[0] <= 271:
                peer = machine.reg_read(UC_ARM_REG_R3)
                known = {item["handle"]: item for item in message["region_queries"]}
                assert known[peer]["r5"] + 1 != known[service[0]]["r3"]
                reply = child_association.complete_task_call(machine, 0x200A8920)
                assert reply["status"] == 39
                message.setdefault("noncontiguous_pairs", []).append([service[0], peer, reply["status"]])
            elif trace.task == "completed-parent" and region_attributes is not None and service == (0, 6):
                peer = machine.reg_read(UC_ARM_REG_R3)
                reply = child_association.complete_task_call(machine, 0x200A8920, admitted=False)
                assert reply["status"] == 16
                message.setdefault("null_region_pairs", []).append([0, peer, reply["status"]])
            elif trace.task == "completed-parent" and region_attributes is not None and service == (1, 172):
                selector, index, value = (machine.reg_read(reg) for reg in (UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6))
                assert selector == 3 and index in (0, 1, 2)
                reply = child_association.complete_task_call(machine, 0x200B0484)
                assert reply["status"] == 0
                assert child_association.cpu.mem_read(child_association.space + 0x194 + index * 4, 4) == struct.pack("<I", value)
                message.setdefault("space_fields", []).append([index, value])
            elif (trace.task == "completed-parent" and filesystem_reply is not None and "filesystem_delivery" in message
                  and service == (message["filesystem_delivery"]["handle"], 152)):
                message["filesystem_request"] = filesystem_reply.trace_send(child_association, machine)
                machine.emu_stop()
            elif trace.task == "completed-parent" and service == (5, 152):
                address = machine.reg_read(UC_ARM_REG_R3)
                kind, buffer, size, flags = struct.unpack("<4I", machine.mem_read(address, 16))
                assert kind == 65 and 0 < size <= 256 and stack_base <= buffer <= stack_top - size
                verb, name, _ = bytes(machine.mem_read(buffer, size)).split(b" ", 2)
                message["initial_service_message"] = dict(address=address, verb=verb.decode("ascii"),
                    name=name.removeprefix(b"name=").decode("ascii"),
                    first_words=[kind, buffer, size, flags],
                    boot_record=list(struct.unpack_from("<8I", image, translate + objects + 4 * 32)))
                reply_status = address + 20
                tail = list(struct.unpack("<8I", machine.mem_read(address + 16, 32)))
                nested = tail[5]
                assert stack_base <= nested <= stack_top - 16
                assert tail == [0, 0, 0, 0, 5, nested, 0, 0]
                assert machine.mem_read(nested, 16) == struct.pack("<4I", 130, 0, 0, 0)
                message["initial_service_message"].update(reply_status=reply_status, handle_slot=nested + 4)
                if unbound_service:
                    assert child_association.cpu.mem_read(child_association.direct_base + 4 * 64, 64) == bytes(64)
                    reply = child_association.complete_task_call(machine, child_association.submit_message, admitted=False)
                    assert reply["status"] == 5
                    message["unbound_service_status"] = reply["status"]
                elif filesystem_reply is not None and "filesystem_delivery" not in message:
                    handle = filesystem_reply.deliver(child_association, machine, nested, bytes(machine.mem_read(buffer, size)))
                    assert handle == namespace.next_handle
                    namespace.receive_reference(handle, filesystem_reply.descriptor[1])
                    store(machine, reply_status, 0, 4)
                    machine.reg_write(UC_ARM_REG_R0, 0)
                    message["filesystem_delivery"] = dict(handle=handle, broker_handle=filesystem_reply.descriptor[1],
                                                          peer=filesystem_reply.peer, endpoint=filesystem_reply.endpoint,
                                                          nested=nested, transport_status_modeled=True)
                elif broker_reply is not None:
                    # Model delivery of the request and reply between separate emulated machines.
                    status = broker_reply(bytes(machine.mem_read(buffer, size)))
                    if status is None:
                        machine.emu_stop()
                        return
                    assert status == 138
                    store(machine, reply_status, status, 4)
                    machine.reg_write(UC_ARM_REG_R0, 0)
                    message["experimental_service_reply"] = dict(transport=0, service=status, handle=0)
                else:
                    machine.emu_stop()
            elif trace.task == "completed-parent" and broker_reply is not None and service == (6, 72):
                # Reuse the same modeled HighResTimer class as the initial libc query.
                record = child_association.direct_base + 5 * 64
                assert child_association.cpu.mem_read(record, 64) == bytes(64)
                child_association.cpu.mem_write(record, struct.pack("<I", 6 << 6 | 7))
                child_association.cpu.mem_write(record + 28, struct.pack("<I", clock_classes[1] << 5))
                reply = child_association.complete_task_call(machine, 0x200A2C18)
                assert (reply["status"], reply["r3"]) == (0, clock_classes[1])
                message["retry_clock_class"] = reply["r3"]
            elif trace.task == "completed-parent" and broker_reply is not None and service == (6, 67):
                clock = child_association.direct_base + 5 * 64
                backing = child_association.initialize_retry_clock(clock, set_epoch=set_clock_epoch)
                reply = child_association.complete_task_call(machine, 0x200A2704)
                assert reply["status"] == 0 and reply["r3"] == namespace.allocate()
                handle = reply["r3"]
                record = child_association.page + (handle - 1 - child_association.direct_count) * 64
                assert child_association.cpu.mem_read(record, 4) == struct.pack("<I", handle << 6 | 7)
                assert child_association.cpu.mem_read(record + 16, 8) == struct.pack("<II", backing + 0x3c, clock)
                assert child_association.cpu.mem_read(record + 0x30, 4) == struct.pack("<I", backing)
                message["retry_timer"] = dict(handle=handle, clock=6)
            elif trace.task == "completed-parent" and broker_reply is not None and service[1] == 70 and service[0] == message["retry_timer"]["handle"]:
                argument = machine.reg_read(UC_ARM_REG_R3)
                assert argument % 64 == 0 and stack_base <= argument <= stack_top - 32
                packet = bytes(machine.mem_read(argument, 32))
                assert struct.unpack_from("<II", packet) == tuple(message["retry_interval"])
                assert struct.unpack_from("<II", packet, 16) == (0, 0)
                assert struct.unpack_from("<I", packet, 28) == (2,)
                child_association.cpu.mem_write(argument, packet)
                reply = child_association.complete_task_call(machine, 0x200A2978)
                message["timer_program_status"] = reply["status"]
            elif trace.task == "completed-parent" and broker_reply is not None and service[1] == 153:
                assert message["timer_program_status"] == 0 and service[0] == message["retry_timer"]["handle"]
                message["timer_wait"] = child_association.wait_on_retry_timer(machine, service[0])
                message["timer_expiry"] = child_association.expire_retry_timer(service[0])
                machine.emu_stop()
            elif trace.task == "completed-parent" and service == (4, 104):
                reply = child_association.complete_task_call(machine, child_association.stack_getter)
                assert (reply["r3"], reply["r5"]) == (stack_base, stack_top)
                message["parent_stack"] = reply
            elif trace.task == "completed-parent" and service == (4, 141):
                message["parent_pair"] = child_association.complete_task_call(machine, child_association.pair_setter)
            elif trace.task == "completed-child" and service == (boundary["child_allocation"]["handle"], 64):
                message["child_status"] = child_association.complete_task_call(machine, child_association.request_status)
            elif trace.task == "completed-parent" and service == (namespace.tasks[4].companion, 133):
                message["parent_companion_setup"] = child_association.complete_task_call(machine, child_association.companion_setter)
            elif trace.task == "completed-parent" and service == (4, 57) and "parent_setup" not in message:
                message["parent_setup"] = child_association.complete_task_call(machine, child_association.setter)
            else:
                machine.emu_stop()
        elif trace.task == "AspaceErrorHandler":
            assert suspended_parent is not None
            boundary["child_service_inputs"] = [machine.reg_read(reg) for reg in
                                                (UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6)]
            boundary["suspended_parent"] = dict(pc=suspended_parent.reg_read(UC_ARM_REG_PC),
                                                sp=suspended_parent.reg_read(UC_ARM_REG_SP),
                                                saved_r0=suspended_parent.reg_read(UC_ARM_REG_R0))
            if (number, boundary["r0"], boundary["r1"]) == (2, namespace.current, 63) and "child_allocation" not in boundary:
                assert boundary["child_service_inputs"] == [2, 0, 0]
                destination = read(machine, machine.reg_read(UC_ARM_REG_SP), 4)
                handle = child_association.allocate_child_object(namespace.allocate())
                boundary["child_allocation"] = dict(owner=namespace.current, handle=handle, destination=destination)
                machine.reg_write(UC_ARM_REG_R0, 0)
                machine.reg_write(UC_ARM_REG_R3, handle)
            else:
                allocation = boundary["child_allocation"]
                assert read(machine, allocation["destination"], 4) == allocation["handle"]
                if (number, boundary["r0"], boundary["r1"]) == (2, allocation["handle"], 59) and "peer_request" not in boundary:
                    peer, argument = boundary["child_service_inputs"][:2]
                    assert peer == boundary["published_peers"][1]
                    lower, upper = namespace.tasks[namespace.current].stack_bounds
                    assert lower <= argument < upper
                    if "parent_peer_request" in boundary:
                        boundary["late_receive"] = child_association.match_pending_parent(
                            allocation["handle"], peer, argument, machine if explore_message else None)
                        dispatch_message(machine, boundary["late_receive"]["receiver_record"])
                        return
                    child_association.submit_peer_request(peer, argument)
                    boundary["peer_request"] = dict(source=allocation["handle"], peer=peer, argument=argument)
                    machine.reg_write(UC_ARM_REG_R0, 0)
                elif (number, boundary["r0"], boundary["r1"]) == (2, 1, 56) and "late_receive" not in boundary:
                    assert boundary["child_service_inputs"][0] == 1
                    parent_record = child_association.wait_for_child_event(machine if explore_message else None)
                    waiting_child = machine.context_save()
                    task = namespace.tasks[namespace.current]
                    boundary["child_wait"] = dict(state=21, selected_record=parent_record,
                                                  child_pc=waiting_child.reg_read(UC_ARM_REG_PC),
                                                  child_sp=waiting_child.reg_read(UC_ARM_REG_SP))
                    namespace.current = task.parent
                    machine.context_restore(suspended_parent)
                    trace.task = "resumed-parent"
                    trace.record("task", namespace.current, machine.reg_read(UC_ARM_REG_PC),
                                 machine.reg_read(UC_ARM_REG_SP))
                else:
                    machine.emu_stop()
        elif (namespace and not processor_result and (number, boundary["r0"], boundary["r1"], boundary["lr"])
                == (2, namespace.current, 30, 0x1782578)):
            midr = machine.cpr_read(15, 0, 0, 0, 0, 0, False)
            processor_result.update(task=namespace.current, modeled_midr=midr, result=processor_class(midr))
            machine.reg_write(UC_ARM_REG_R0, 0)
            machine.reg_write(UC_ARM_REG_R3, processor_result["result"])
        elif (accept_region and processor_result and not assumptions and
              (number, boundary["r0"], boundary["r1"], boundary["lr"]) == (2, 2, 7, 0x17829C8)):
            kind, owner, index = struct.unpack_from("<3I", image, translate + objects + 32)
            assert (kind, owner, index) == (3, 0, 7)
            _, region_count, region_table = struct.unpack_from("<3I", image, translate + partitions)
            assert index < region_count
            base, length = struct.unpack_from("<2I", image, translate + region_table + 32 * index + 8)
            assumptions.append("region query succeeds with partition-zero descriptor bounds")
            boundary.update(region_base=base, region_length=length, region_end=base + length - 1)
            machine.reg_write(UC_ARM_REG_R3, base)
            machine.reg_write(UC_ARM_REG_R5, boundary["region_end"])
            machine.reg_write(UC_ARM_REG_R0, 0)
        elif (reject_region and processor_result and not assumptions and
              (number, boundary["r0"], boundary["r1"], boundary["lr"]) == (2, 2, 7, 0x17829C8)):
            assumptions.append("cross-partition region query returns synthetic error 1")
            machine.reg_write(UC_ARM_REG_R0, 1)
        elif (probe_clocks and reject_region and len(assumptions) in (1, 2)
              and (boundary["r0"], boundary["r1"]) == ((3 if len(assumptions) == 1 else 6), 72)):
            clock_class = clock_classes[len(assumptions) - 1]
            if not 0 <= clock_class <= 7:
                raise ValueError("clock class must fit the native three-bit field")
            label = str(clock_class) if clock_class else "zero"
            assumptions.append(f'clock object {boundary["r0"]}: successful query with synthetic class {label}')
            machine.reg_write(UC_ARM_REG_R3, clock_class)
            machine.reg_write(UC_ARM_REG_R0, 0)
        elif probe_clocks and namespace and (boundary["r0"], boundary["r1"]) == (1, 93):
            handle = namespace.create_semaphore()
            if allocate_initial_semaphore is not None:
                allocated = allocate_initial_semaphore()
                assert allocated == handle
            if child_association and "child_activation" in boundary:
                child_association.allocate_semaphore(handle)
            machine.reg_write(UC_ARM_REG_R3, handle)
            machine.reg_write(UC_ARM_REG_R0, 0)
        elif probe_clocks and namespace and boundary["r0"] in namespace.semaphores and boundary["r1"] in (153, 88):
            handle = boundary["r0"]
            if boundary["r1"] == 153:
                namespace.acquire(handle)
            else:
                namespace.release(handle)
            machine.reg_write(UC_ARM_REG_R0, 0)
        elif (missing_file and namespace and len(assumptions) == 3 and
              (number, boundary["r0"], boundary["r1"]) == (2, namespace.current, 94)):
            assumptions.append("initial task has no executable-file backing")
            machine.reg_write(UC_ARM_REG_R0, 135)
        elif missing_file and namespace and (number, boundary["r0"], boundary["r1"]) == (2, namespace.current, 45):
            timer = machine.reg_read(UC_ARM_REG_R3)
            assert read(machine, timer, 4) == 0
            namespace.tasks[namespace.current].timer_zero = (0, 23000)
            store(machine, timer, 0, 4)
            store(machine, timer + 4, 23000, 4)
            machine.reg_write(UC_ARM_REG_R0, 0)
            assumptions.append("initial task timer uses fixture words (0, 23000)")
        elif missing_file and namespace and (number, boundary["r0"], boundary["r1"]) == (2, namespace.current, 104):
            assumptions.append("task bound fields describe the synthetic initial stack" if boot_stack_reserve is None
                               else "task bound fields span the complete boot-declared initial stack")
            machine.reg_write(UC_ARM_REG_R3, stack_base)
            machine.reg_write(UC_ARM_REG_R5, stack_top)
            machine.reg_write(UC_ARM_REG_R0, 0)
        elif parent_scheduling and namespace and (number, boundary["r0"], boundary["r1"]) == (2, namespace.current, 34):
            parent = namespace.tasks[namespace.current]
            if parent.scheduling is None:
                parent.scheduling = parent_scheduling
            priority, weight = parent.scheduling
            assumptions.append(f"initial scheduling fields use fixture values {priority} and {weight}")
            machine.reg_write(UC_ARM_REG_R3, priority)
            machine.reg_write(UC_ARM_REG_R5, weight)
            machine.reg_write(UC_ARM_REG_R0, 0)
        elif parent_scheduling and namespace and (number, boundary["r0"], boundary["r1"]) == (2, 1, 24):
            child, companion = namespace.create_child()
            if child_association:
                child_association.create(child, companion)
            if write_child_name:
                capacity = machine.reg_read(UC_ARM_REG_R3)
                boundary["creation_sizes"] = [capacity, machine.reg_read(UC_ARM_REG_R5)]
                if omit_name_storage:
                    assumptions.append("counterfactual missing child name storage")
                elif 0 < capacity <= 4096:
                    namespace.tasks[child].name_storage = bytearray(capacity + 1)
            machine.reg_write(UC_ARM_REG_R3, child)
            machine.reg_write(UC_ARM_REG_R5, companion)
            machine.reg_write(UC_ARM_REG_R0, 0)
            constructor_events.append(dict(created=child, companion=companion, parent=namespace.current))
        elif parent_scheduling and namespace and boundary["r1"] == 35 and boundary["r0"] in namespace.tasks:
            boundary["scheduling_transfer"] = dict(source=machine.reg_read(UC_ARM_REG_R3),
                                                   first=machine.reg_read(UC_ARM_REG_R5),
                                                   second=machine.reg_read(UC_ARM_REG_R6))
            request = boundary["scheduling_transfer"]
            child = namespace.tasks[boundary["r0"]]
            parent = namespace.tasks[namespace.current]
            if (transfer_first_child and number == 2 and child.parent == request["source"] == namespace.current
                    and child.scheduling is None and parent.scheduling == parent_scheduling
                    and request["first"] == parent_scheduling[0] and request["second"] == 1
                    and 0 < parent_scheduling[1] < 65536 and "transfer_result" not in boundary):
                assumptions.append("first transfer uses two unqueued task records and zero child scheduling fields")
                child.scheduling = (request["first"], 1)
                parent.scheduling = (request["first"], parent_scheduling[1] - 1)
                boundary["transfer_result"] = dict(child=child.scheduling, parent=parent.scheduling)
                machine.reg_write(UC_ARM_REG_R0, 0)
            else:
                machine.emu_stop()
        elif transfer_first_child and number == 2 and boundary["r1"] == 92:
            boundary["child_backing_request"] = {
                "r3": machine.reg_read(UC_ARM_REG_R3), "r5": machine.reg_read(UC_ARM_REG_R5),
                "r6": machine.reg_read(UC_ARM_REG_R6)}
            if machine.reg_read(UC_ARM_REG_R5) == 18:
                address = machine.reg_read(UC_ARM_REG_R3)
                boundary["child_backing_request"]["bytes_hex"] = bytes(machine.mem_read(address, 18)).hex()
            if write_child_name and namespace and boundary["r0"] in namespace.tasks:
                task = namespace.tasks[boundary["r0"]]
                length = machine.reg_read(UC_ARM_REG_R5)
                offset = machine.reg_read(UC_ARM_REG_R6)
                if task.name_storage is None:
                    status = 131
                elif offset == 0 and length == len(task.name_storage) - 1:
                    address = machine.reg_read(UC_ARM_REG_R3)
                    task.name_storage[:length] = bytes(machine.mem_read(address, length))
                    task.name_storage[length] = 0
                    machine.reg_write(UC_ARM_REG_R3, address + length)
                    machine.reg_write(UC_ARM_REG_R5, 0)
                    machine.reg_write(UC_ARM_REG_R6, length)
                    assumptions.append("caller-to-task copy completes in full")
                    status = 0
                else:
                    machine.emu_stop()
                    return
                machine.reg_write(UC_ARM_REG_R0, status)
                boundary["name_result"] = dict(status=status, storage=task.name_storage.hex() if task.name_storage else None)
            else:
                machine.emu_stop()
        elif write_child_name and namespace and number == 2 and boundary["r1"] == 33:
            task = namespace.tasks.get(boundary["r0"])
            requested = machine.reg_read(UC_ARM_REG_R3)
            weight = machine.reg_read(UC_ARM_REG_R5)
            flag = machine.reg_read(UC_ARM_REG_R6)
            boundary["priority_request"] = [requested, weight, flag]
            if (apply_child_priority and task and task.scheduling and parent_scheduling
                    and task.parent == namespace.current and (requested, weight, flag) == (190, 1, 0)
                    and requested != task.scheduling[0] and "priority_status" not in boundary):
                status = 26 if requested > task.scheduling[0] else 0
                if status == 0:
                    task.priority = requested
                    task.active_weight = weight
                boundary["applied_priority_request"] = [requested, weight, flag]
                boundary["priority_status"] = status
                machine.reg_write(UC_ARM_REG_R0, status)
            else:
                machine.emu_stop()
        elif set_child_timer and namespace and number == 2 and boundary["r1"] == 46:
            task = namespace.tasks.get(boundary["r0"])
            args = machine.reg_read(UC_ARM_REG_R3)
            words = struct.unpack("<2I", machine.mem_read(args, 8))
            index = read(machine, args + 12, 4)
            if (task and task.parent == namespace.current and task.priority == 190 and index == 0
                    and words == namespace.tasks[namespace.current].timer_zero == (0, 23000)):
                task.timer_zero = words
                task.timer_ticks = 1
                boundary["child_timer"] = dict(task=boundary["r0"], index=index, words=words, ticks=task.timer_ticks)
                machine.reg_write(UC_ARM_REG_R0, 0)
            else:
                machine.emu_stop()
        elif set_child_timer and namespace and number == 2 and boundary["r1"] == 105:
            task = namespace.tasks.get(boundary["r0"])
            lower = machine.reg_read(UC_ARM_REG_R3)
            upper = machine.reg_read(UC_ARM_REG_R5)
            if task and task.parent == namespace.current and task.timer_zero is not None:
                if lower <= upper:
                    task.stack_bounds = lower, upper
                    task.stack_cursor = upper
                boundary["child_bounds"] = dict(lower=lower, upper=upper, stored=task.stack_bounds)
                machine.reg_write(UC_ARM_REG_R0, int(lower > upper))
            else:
                machine.emu_stop()
        elif set_child_timer and namespace and number == 2 and boundary["r1"] == 179:
            block = machine.reg_read(UC_ARM_REG_R3)
            words = struct.unpack("<4I", machine.mem_read(block, 16))
            boundary["operation_179"] = dict(argument=block, words=words)
            if (complete_first_packet and words == (384, 40, 0, 0) and namespace.completed_request is None
                    and namespace.tasks[boundary["r0"]].stack_bounds is not None):
                if child_association:
                    assumptions.append("operation 179 uses a free request record and five modeled current-space stack pages")
                else:
                    assumptions.append("operation 179 uses a free request record and direct caller buffer")
                store(machine, block + 12, 1, 4)
                namespace.completed_request = (block, 0x80000000)
                boundary["first_packet"] = dict(task=boundary["r0"], address=block, result=(384, 40, 0, 1),
                                                request_word_1c=namespace.completed_request[1])
                machine.reg_write(UC_ARM_REG_R0, 0)
            elif (submit_child_frame and namespace.completed_request and "accepted_frame" not in boundary
                  and words == (257, 40, 0, 0) and block == boundary["prepared_context"]["frame"]
                  and boundary["r0"] == boundary["prepared_context"]["task"]):
                entry, stack = submit_child_frame(machine, namespace.completed_request[0], block)
                prepared = boundary["prepared_context"]
                assert (entry, stack) == (prepared["entry"], prepared["initial_sp"])
                namespace.tasks[prepared["task"]].context = (entry, stack)
                boundary["accepted_frame"] = dict(task=prepared["task"], entry=entry, sp=stack)
                machine.reg_write(UC_ARM_REG_R0, 0)
            else:
                machine.emu_stop()
        elif submit_child_frame and "accepted_frame" in boundary and number == 2 and boundary["r1"] == 52:
            boundary["stack_register_operands"] = [machine.reg_read(reg) for reg in (UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6)]
            task = namespace.tasks[boundary["accepted_frame"]["task"]]
            if (set_child_stack_register and boundary["r0"] == boundary["accepted_frame"]["task"]
                    and task.stack_bounds and boundary["stack_register_operands"] == [4, task.stack_bounds[1], 1]
                    and "child_stack_register" not in boundary):
                set_child_stack_register(task.stack_bounds[1])
                boundary["child_stack_register"] = task.stack_bounds[1]
                machine.reg_write(UC_ARM_REG_R0, 0)
            else:
                machine.emu_stop()
        elif (child_association and number == 2 and "child_stack_register" in boundary
              and (boundary["r0"], boundary["r1"]) == (boundary["accepted_frame"]["task"], 116)
              and machine.reg_read(UC_ARM_REG_R3) == 0 and "companion_query" not in boundary):
            status, handle = child_association.query()
            if status == 0:
                assert handle == namespace.tasks[boundary["r0"]].companion
            boundary["companion_query"] = dict(task=boundary["r0"], status=status, handle=handle)
            machine.reg_write(UC_ARM_REG_R0, status)
            machine.reg_write(UC_ARM_REG_R3, handle)
        elif (child_association and number == 2 and boundary.get("companion_query", {}).get("status") == 0
              and (boundary["r0"], boundary["r1"]) == (boundary["accepted_frame"]["task"], 57)
              and "child_operation_57" not in boundary):
            value = machine.reg_read(UC_ARM_REG_R3)
            child_association.set_child_value(value)
            boundary["child_operation_57"] = value
            machine.reg_write(UC_ARM_REG_R0, 0)
        elif (child_association and number == 2 and "child_operation_57" in boundary
              and (boundary["r0"], boundary["r1"]) == (child_association.handle, 133)
              and "companion_value" not in boundary):
            value = machine.reg_read(UC_ARM_REG_R3)
            child_association.confirm_companion_value(value)
            boundary["companion_value"] = value
            machine.reg_write(UC_ARM_REG_R0, 0)
        elif (child_association and number == 2 and "companion_value" in boundary
              and (boundary["r0"], boundary["r1"]) == (boundary["accepted_frame"]["task"], 141)
              and "child_operation_141" not in boundary):
            first, second = machine.reg_read(UC_ARM_REG_R3), machine.reg_read(UC_ARM_REG_R5)
            child_association.store_child_pair(first, second)
            boundary["child_operation_141"] = [first, second]
            machine.reg_write(UC_ARM_REG_R0, 0)
        elif (child_association and "child_operation_141" in boundary and number == 2
              and (boundary["r0"], boundary["r1"]) == (boundary["accepted_frame"]["task"], 137)
              and "child_mask_request" not in boundary):
            boundary["child_mask_request"] = [machine.reg_read(UC_ARM_REG_R3), machine.reg_read(UC_ARM_REG_R5)]
            child_association.clear_child_flag(*boundary["child_mask_request"])
            assumptions.append("operation 137 uses a pre-dispatch child with zero initial flags and queue link")
            machine.reg_write(UC_ARM_REG_R0, 0)
        elif (child_association and "child_mask_request" in boundary and number == 2
              and (boundary["r0"], boundary["r1"]) == (1, 58) and "peer_handles" not in boundary):
            boundary["object_1_request"] = [machine.reg_read(reg) for reg in
                                            (UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6)]
            assert boundary["object_1_request"][:2] == [0, 0]
            # The operation wrapper keeps its two destination pointers in R5/R6,
            # saved by the generic supervisor wrapper before loading its arguments.
            boundary["peer_destinations"] = struct.unpack("<II", machine.mem_read(machine.reg_read(UC_ARM_REG_SP), 8))
            outputs = child_association.allocate_peer_pair((namespace.allocate(), namespace.allocate()))
            boundary["peer_handles"] = outputs
            assumptions.append("local object 1 backs the current address space with modeled free records through handle 291")
            machine.reg_write(UC_ARM_REG_R3, outputs[0])
            machine.reg_write(UC_ARM_REG_R5, outputs[1])
            machine.reg_write(UC_ARM_REG_R0, 0)
        elif (child_association and "peer_handles" in boundary and number == 2
              and (boundary["r0"], boundary["r1"]) == (boundary["accepted_frame"]["task"], 54)
              and "child_activation" not in boundary):
            published = tuple(struct.unpack("<I", machine.mem_read(address, 4))[0]
                              for address in boundary["peer_destinations"])
            assert published == boundary["peer_handles"]
            boundary["published_peers"] = published
            selected, pending = child_association.activate_child()
            boundary["child_activation"] = dict(state=0, parent_priority=child_association.parent_priority,
                                                selected_record=selected, reschedule=pending)
            assumptions.append("initial task is the sole runnable task before child activation with effective weight one")
            machine.reg_write(UC_ARM_REG_R0, 0)
            if pending:
                assert selected == child_association.child and cold_context is not None
                dispatch_first_child(machine)
        elif (child_association and "child_activation" in boundary and number == 2
              and (boundary["r0"], boundary["r1"]) == (4, 116) and machine.reg_read(UC_ARM_REG_R3) == 0
              and "initial_companion" not in boundary):
            status, handle = child_association.query_initial_companion()
            namespace.tasks[4].companion = handle
            boundary["initial_companion"] = handle
            assumptions.append(f"initial companion receives modeled local slot {handle} during initial task construction")
            machine.reg_write(UC_ARM_REG_R0, status)
            machine.reg_write(UC_ARM_REG_R3, handle)
        elif (child_association and "initial_companion" in boundary and number == 2
              and (boundary["r0"], boundary["r1"]) == (1, 58)
              and machine.reg_read(UC_ARM_REG_R2) in (728960, 729000)):
            flags = (machine.reg_read(UC_ARM_REG_R3), machine.reg_read(UC_ARM_REG_R5))
            assert flags == (0, 0)
            pair = child_association.allocate_peer_pair((namespace.allocate(), namespace.allocate()))
            destinations = struct.unpack("<II", machine.mem_read(machine.reg_read(UC_ARM_REG_SP), 8))
            boundary.setdefault("initial_pairs", []).append(dict(handles=pair, destinations=destinations))
            machine.reg_write(UC_ARM_REG_R0, 0)
            machine.reg_write(UC_ARM_REG_R3, pair[0])
            machine.reg_write(UC_ARM_REG_R5, pair[1])
        elif (child_association and "initial_pairs" in boundary and number == 2
              and (boundary["r0"], boundary["r1"]) == (boundary["peer_handles"][0], 152)):
            packet = machine.reg_read(UC_ARM_REG_R3)
            stack = boundary["initial_stack"]
            assert stack["lower"] <= packet <= stack["upper"] - 112
            boundary["parent_peer_request"] = dict(peer=boundary["r0"], packet=packet,
                                                  words=struct.unpack("<28I", machine.mem_read(packet, 112)),
                                                  option=machine.reg_read(UC_ARM_REG_R5))
            boundary["peer_selection"] = child_association.trace_parent_message(
                packet, machine.reg_read(UC_ARM_REG_R5), waiting_child is not None, machine if explore_message else None)
            if waiting_child is None:
                dispatch_first_child(machine)
            else:
                dispatch_message(machine, boundary["peer_selection"]["queued_record"])
        elif error_probe:
            assert (number, boundary["r0"], boundary["r1"], boundary["lr"]) == (2, 4, 30, 0x1782578)
            # Distinct sentinels reveal the native error-path copy and clear.
            machine.reg_write(UC_ARM_REG_R0, 1)
            machine.reg_write(UC_ARM_REG_R3, 0x12345678)
        else:
            machine.emu_stop()

    if broker_reply is not None:
        def observe_retry(machine: Uc, pc: int, size: int, data: object) -> None:
            """Record the native delay request before the clock lookup."""
            pointer = machine.reg_read(UC_ARM_REG_R0)
            assert stack_base <= pointer <= stack_top - 8
            boundary["exploratory_message"]["retry_interval"] = list(struct.unpack("<II", machine.mem_read(pointer, 8)))

        cpu.hook_add(unicorn.UC_HOOK_CODE, observe_retry, begin=0x17a52cc, end=0x17a52cc)

    if accept_region:
        def observe_error(machine: Uc, pc: int, size: int, data: object) -> None:
            """Record libc error handling while allowing native reporting to execute."""
            boundary["libc_error"] = machine.reg_read(UC_ARM_REG_R0)

        cpu.hook_add(unicorn.UC_HOOK_CODE, observe_error, begin=0x17A3074, end=0x17A3074)

    service_hook = cpu.hook_add(unicorn.UC_HOOK_INTR, kernel)
    try:
        cpu.emu_start(entry, 0x17A3074 if error_probe else 0xffffffff, count=trace.budget)
        reason = "kernel interface" if boundary else "budget or end address"
    except UcError as error:
        reason = str(error)
    finally:
        cpu.hook_del(service_hook)
    if error_probe and cpu.reg_read(UC_ARM_REG_PC) == 0x17A3074:
        reason = "native libc error handler"
        boundary["cleared_output"] = read(cpu, boundary["output_slot"], 4)
        assert boundary["cleared_output"] == 0 and cpu.reg_read(UC_ARM_REG_R0) == 1
    for pair in boundary.get("initial_pairs", []):
        assert tuple(read(cpu, address, 4) for address in pair["destinations"]) == pair["handles"]
    if waiting_child is not None:
        assert (trace.task, namespace.current) in ((("returned-child", 276), ("completed-child", 276), ("completed-parent", 4)) if explore_message else (("resumed-parent", 4),))
        assert waiting_child.reg_read(UC_ARM_REG_PC) == boundary["child_wait"]["child_pc"]
    if explore:
        if probe_clocks and namespace:
            boundary["allocated_semaphores"] = namespace.semaphores
        if parent_scheduling:
            boundary["constructor_events"] = constructor_events
        boundary["processor_query"] = processor_result
        boundary["exploratory_assumptions"] = assumptions
    return dict(regions=regions, boundary=boundary, stop=reason, pc=cpu.reg_read(UC_ARM_REG_PC))


def fan_constructor(image: bytes, trace: Trace, join_sync: bool = False) -> dict:
    """Dispatch the constructed child once and inspect its first native wait request."""
    objects = HealthObjects() if join_sync else None
    outcome = {}
    trace.task = "constructor"

    def child(cpu: Uc, entry: int, initial_sp: int) -> None:
        """Model child dispatch after context preparation on the same machine."""
        trace.task = "constructed-fan"
        trace.record("task", entry, initial_sp)
        cpu.reg_write(UC_ARM_REG_SP, initial_sp)
        # Logging is the only application call suppressed in the child.
        substitute(cpu, 0xE15100 - HEALTH_BIAS, 0)

        def wait(machine: Uc, number: int, data: object) -> None:
            """Leave the wait unresolved and expose the actual handle."""
            handle = machine.reg_read(UC_ARM_REG_R0)
            operation = machine.reg_read(UC_ARM_REG_R1)
            assert number == 2 and operation == 153
            outcome.update(entry=entry, initial_sp=initial_sp, wait_handle=handle,
                           operation=operation, pc=machine.reg_read(UC_ARM_REG_PC))
            if objects:
                assert handle == read(machine, 0xC8A6C, 4) and handle != read(machine, 0xC2E94, 4)
                objects.acquire(handle)
                machine.reg_write(UC_ARM_REG_R0, 0)
            else:
                machine.emu_stop()

        cpu.hook_add(unicorn.UC_HOOK_INTR, wait)
        resume = 0xE15118 - HEALTH_BIAS if objects else 0xffffffff
        cpu.emu_start(entry, resume, count=trace.budget)
        if objects:
            assert cpu.reg_read(UC_ARM_REG_PC) == resume
            outcome.update(tasks={str(h): dict(parent=t.parent, priority=t.priority, context=t.context) for h, t in objects.tasks.items()},
                           semaphores=objects.semaphores, allocators=objects.allocators,
                           resumed_pc=resume, service_slot=read(cpu, 0xC2E94, 4))
        if not outcome:
            raise RuntimeError("child did not reach its first wait")

    def observe_constructor(cpu: Uc) -> None:
        """Trace service calls from the real constructor before fixture replies."""
        trace.attach(cpu)

        def service(machine: Uc, pc: int, size: int, data: object) -> None:
            """Observe each SVC instruction in the shared syscall wrappers."""
            if int.from_bytes(machine.mem_read(pc, 4), "little") == 0xEF000000:
                trace.record("kernel", pc, machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1))

        cpu.hook_add(unicorn.UC_HOOK_CODE, service, begin=0x1780000, end=0x17847EB)

        if objects:
            trace.task = "sync-init"
            saved = cpu.context_save()

            def allocate(machine: Uc, interrupt: int, data: object) -> None:
                """Return one new semaphore when stock asks the kernel to allocate."""
                assert interrupt == 2 and machine.reg_read(UC_ARM_REG_R0) == 1
                assert machine.reg_read(UC_ARM_REG_R1) == 93
                machine.reg_write(UC_ARM_REG_R3, objects.create_semaphore())
                machine.reg_write(UC_ARM_REG_R0, 0)

            hook = cpu.hook_add(unicorn.UC_HOOK_INTR, allocate)
            substitute(cpu, 0xE4045C - HEALTH_BIAS, 0)
            execute(cpu, 0xE40440 - HEALTH_BIAS, 0xE40468 - HEALTH_BIAS)
            cpu.hook_del(hook)
            cpu.context_restore(saved)
            trace.task = "constructor"
            published = [read(cpu, slot, 4) for slot in (0xC2E94, 0xC8A6C)]
            assert published == list(objects.semaphores)

    check_worker(image, 0, 0xE1AFE4, 127, (0, 23000), objects=objects, on_machine=observe_constructor, on_child=child)
    return outcome


def workers(image: bytes, trace: Trace, fault: bool, *,
            readings: list[tuple[datetime, tuple[float, float]]] | None = None,
            sleep_schedule: bool = False, fan_phase_ms: int = 0, receive_schedule: str | None = None) -> dict:
    """Run the fan loop between health scans on one persistent fixture."""
    capture = Path(__file__).resolve().parents[2] / "evidence/lifecycle/passive.json"
    fixture = json.loads(capture.read_text())
    rows = fixture["samples"]
    independent = readings is not None
    if readings is None:
        readings = [(datetime.fromisoformat(row["time"]), tuple(row["pci"])) for row in rows]
    context = None
    results = []
    writes: list[list[int]] = []
    origin = readings[0][0]
    next_fan_us = fan_phase_ms * 1000
    scan_events: list[dict] = []
    receives: list[dict] = []
    device_reads: list[dict[str, int]] = []
    message_ms = {"message": 1500, "late-message": 1900}.get(receive_schedule or "")

    def write(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Keep register transactions distinct from later cache reports."""
        fan = address - REGISTER + 4
        writes.append([fan, value])
        trace.record("peripheral", fan, value)

    def fan(run: OutputPasses, edges: tuple[int, ...]) -> None:
        """Resume the saved fan task and service a modeled reporting request."""
        nonlocal context, next_fan_us
        cpu = run.cpu
        index = len(results)
        if sleep_schedule:
            index = max(i for i, (stamp, _) in enumerate(readings)
                        if (stamp - origin).total_seconds() * 1000 <= trace.ms)
        else:
            trace.ms = round((readings[index][0] - origin).total_seconds() * 1000)
        temperatures = readings[index][1]
        scan_context = cpu.context_save()
        trace.task = "fan"
        if context is None:
            store(cpu, 0xC8A6C, 101, 4)  # synthetic fan semaphore handle
            if sleep_schedule:
                # Copy the initialized rate from the stock HEALTH data mapping.
                config = read(cpu, 0xE14ED0, 4)
                store(cpu, config + 4, stock_rate, 4)
            configure_rear_channels(cpu, captured_pieces(), include_front=True)
            # The passive session occupies the next archived PCI 3 segment throughout.
            cpu.mem_write(ZONE_RECORDS[0] + (0xC8 if independent else 0xC0), struct.pack("<BBhhBB", 2, 0, 3000, 3700, 100, 135))
            for channel, weights in enumerate(fixture["weights"]):
                record = read(cpu, TABLE + channel * 4, 4)
                for slot, weight in enumerate(weights):
                    store(cpu, record + 126 + slot * 4, weight)

            def acquired(machine: Uc, pc: int, size: int, data: object) -> None:
                """Return with the post-acquisition sensor records supplied by capture."""
                machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

            def transport(machine: Uc, pc: int, size: int, data: object) -> None:
                """Model unavailable notification transport."""
                machine.reg_write(UC_ARM_REG_R0, 1)
                machine.reg_write(UC_ARM_REG_PC, pc + 4)

            cpu.hook_add(unicorn.UC_HOOK_CODE, acquired, begin=0xE12C5C, end=0xE12C5C)
            cpu.hook_add(unicorn.UC_HOOK_CODE, transport, begin=0xE10950, end=0xE10950)
            cpu.hook_add(unicorn.UC_HOOK_MEM_WRITE, write, begin=REGISTER - 3, end=REGISTER + 2)
            cpu.reg_write(UC_ARM_REG_SP, 0x90000)
            start = 0xE150D0
        else:
            cpu.context_restore(context)
            start = cpu.reg_read(UC_ARM_REG_PC)
        for zone, temp in zip(ZONE_RECORDS, temperatures, strict=True):
            store(cpu, zone + 0x82, round(temp * 100), 2)
        writes.clear()
        execute(cpu, start, 0xE15458, instruction_limit=200000)
        sleep_us = cpu.reg_read(UC_ARM_REG_R0)
        if sleep_schedule:
            assert sleep_us > 0
            next_fan_us = trace.ms * 1000 + sleep_us
        # Model return from the sleep call. The following loop-back executes in ARM.
        cpu.reg_write(UC_ARM_REG_PC, 0xE1545C)
        context = cpu.context_save()
        trace.task = "report"
        report = rear_report(cpu)
        result = dict(ms=trace.ms, writes=writes.copy(), reported=report)
        if sleep_schedule:
            result.update(requested_sleep_us=sleep_us, sensor_row=index)
        elif not independent:
            result["observed"] = rows[index]["observed"]
        result["fault_edges"] = edges
        results.append(result)
        cpu.context_restore(scan_context)
        trace.task = "scan"
        if not sleep_schedule and len(results) < len(readings):
            trace.ms = round((readings[len(results)][0] - origin).total_seconds() * 1000)

    def after_scan(run: OutputPasses, scan: Scan) -> None:
        """Dispatch a due fan after the scanner releases its semaphore on a tie."""
        if not sleep_schedule:
            fan(run, scan.edges)
            return
        scan_events.append(dict(ms=trace.ms, fault_edges=scan.edges, flags=scan.global_flags))
        if trace.ms * 1000 == next_fan_us:
            fan(run, scan.edges)
        if receive_schedule is None:
            trace.ms += 1000

    def receive(run: OutputPasses, seconds: int, fraction: int) -> int | None:
        """Advance independent fan deadlines while the scan worker awaits a message."""
        assert (seconds, fraction) == (1, 0)
        start = trace.ms
        end = start + seconds * 1000
        message = None
        if message_ms is not None and start < message_ms < end:
            end = message_ms
            message = 0
        while next_fan_us < end * 1000:
            assert next_fan_us % 1000 == 0 and next_fan_us >= start * 1000
            trace.ms = next_fan_us // 1000
            fan(run, ())
        trace.ms = end
        receives.append(dict(start_ms=start, end_ms=end, timeout_seconds=seconds, message=message))
        return message

    def sample_fan_status() -> int:
        """Expose the same synthetic one-second failure at device acquisition in both runs."""
        status = int(not (fault and 1750 <= trace.ms < 2750))
        device_reads.append(dict(ms=trace.ms, status=status))
        return status

    trace.task = "scan"
    if sleep_schedule:
        mapped = Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_ARM)
        offset = 0x16596FC
        map_partition(mapped, image, offset - 0x3D85000, struct.unpack_from("<I", image, offset + 4)[0], 8)
        stock_rate = read(mapped, read(mapped, 0xE14ED0 - HEALTH_BIAS, 4) + 4, 4)
        assert stock_rate == 2
    samples = tuple(0 if fault and i == 1 else 1 for i in range(len(readings)))
    run_scans(image, samples, after_scan=after_scan, observe_cpu=trace.attach, retain_scans=not independent,
              periodic_sensor_count=3, on_receive=receive if receive_schedule else None,
              sample_fan_status=sample_fan_status if receive_schedule else None)
    for result in results:
        commands = result["writes"]
        if [pair[0] for pair in commands] != list(range(1, 7)):
            raise AssertionError(("incomplete channel dispatch", result))
        if [pair[1] for pair in commands[3:]] != list(result["reported"]):
            raise AssertionError(("rear report differs from issue", result))
    summary = dict(passes=results, synthetic_fault=fault)
    if sleep_schedule:
        summary.update(scans=scan_events, rate_seconds=stock_rate, fan_phase_ms=fan_phase_ms)
    if receive_schedule:
        summary.update(receives=receives, device_reads=device_reads,
                       fault_interval_ms=[1750, 2750] if fault else None)
    return summary


def main() -> None:
    """Write a deterministic stock run summary and optional event stream."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("startup", "startup-tags", "startup-error", "startup-cpu", "startup-region-accepted", "startup-region-error", "startup-clocks", "startup-file-absent", "startup-child", "startup-transfer", "startup-name", "startup-name-absent", "startup-priority-127", "startup-priority-255", "startup-timer", "startup-first-packet", "startup-boot-stack", "constructor", "sync-child", "workers"))
    parser.add_argument("--elf", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--budget", type=int, default=5000000)
    parser.add_argument("--fault", action="store_true")
    parser.add_argument("--sleep-schedule", action="store_true", help="pace workers by modeled idle receive and native fan sleep")
    parser.add_argument("--fan-phase-ms", type=int, choices=(0, 1000), default=0,
                        help="initial fan dispatch offset on the idle scan schedule")
    parser.add_argument("--receive-schedule", choices=("idle", "message", "late-message"),
                        help="run the scanner receive loop idle or deliver a message at 1500 or 1900 ms")
    parser.add_argument("--trace", nargs="*", choices=("instruction", "branch", "stack", "memory", "peripheral", "task", "kernel"), default=[])
    args = parser.parse_args()
    if (args.sleep_schedule and args.mode != "workers") or ((args.fan_phase_ms or args.receive_schedule) and not args.sleep_schedule):
        parser.error("fan timing options require workers mode with --sleep-schedule")
    image = args.elf.read_bytes()
    if hashlib.sha256(image).hexdigest() != IMAGE_HASH or args.budget < 1 or not __debug__:
        parser.error("requires stock v2.77, a positive budget and Python assertions")
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "events.ndjson").open("w") as stream:
        trace = Trace(stream, set(args.trace), args.budget)
        if args.mode == "workers":
            result = workers(image, trace, args.fault, sleep_schedule=args.sleep_schedule,
                             fan_phase_ms=args.fan_phase_ms, receive_schedule=args.receive_schedule)
        elif args.mode in ("constructor", "sync-child"):
            result = fan_constructor(image, trace, join_sync=args.mode == "sync-child")
        else:
            set_timer = args.mode in ("startup-timer", "startup-first-packet", "startup-boot-stack")
            apply_priority = set_timer or args.mode in ("startup-priority-127", "startup-priority-255")
            write_name = apply_priority or args.mode in ("startup-name", "startup-name-absent")
            child_creation = write_name or args.mode in ("startup-child", "startup-transfer")
            absent_file = child_creation or args.mode == "startup-file-absent"
            clocks = absent_file or args.mode == "startup-clocks"
            result = startup(image, trace, error_probe=args.mode == "startup-error",
                             tagged_launch=args.mode == "startup-tags", explore=clocks or args.mode in ("startup-cpu", "startup-region-accepted", "startup-region-error"),
                             reject_region=clocks or args.mode == "startup-region-error",
                             probe_clocks=clocks, missing_file=absent_file, transfer_first_child=write_name or args.mode == "startup-transfer",
                             write_child_name=write_name, omit_name_storage=args.mode == "startup-name-absent",
                             apply_child_priority=apply_priority, set_child_timer=set_timer,
                             complete_first_packet=args.mode in ("startup-first-packet", "startup-boot-stack"),
                             boot_stack_reserve=0 if args.mode == "startup-boot-stack" else None,
                             parent_scheduling=((255 if set_timer or args.mode == "startup-priority-255" else 127), 1) if child_creation else None, accept_region=args.mode == "startup-region-accepted")
    result.update(mode=args.mode, instructions=trace.count, sha256=IMAGE_HASH, unicorn=unicorn.__version__)
    (args.out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
