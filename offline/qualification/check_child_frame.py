"""Replay stock HEALTH's first child frame through the normal kernel context handler."""

import argparse
import gzip
import hashlib
import json
import struct
from collections.abc import Callable
from functools import partial
from pathlib import Path

from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R7

from filesystem_reply import FilesystemReply
from child_association import ChildAssociation
from health_lifecycle import Trace, startup
from stock_tail import IMAGE_HASH
from verify_processor_query import load_kernel, make_service_machine, query_empty_service_directory


def run_frame(image: bytes, kernel: bytes, trace: Trace, initialize: bool, linked: bool | None = None, parent_priority: int = 255,
              initial_handle: int = 7, map_child_stack: bool = True, explore_message: bool = False, object_limit: int = 291,
              model_space_owner: bool = False, region_attributes: int | None = None, unbound_service: bool = False,
              service_unavailable: bool = False, high_res_class: int = 0, set_clock_epoch: bool = False,
              observe_service: Callable[[bytes], None] | None = None, filesystem_reply: FilesystemReply | None = None) -> dict:
    """Check acceptance of the stock error-handler frame with the native table or a zero-page control."""
    cpu = make_service_machine(kernel, None)
    target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 179)
    assert (target, adapter, kind) == (0x200ADF24, 5, 6)
    if initialize:
        table_base = struct.unpack_from("<I", kernel, 0xB1D2C)[0]
        cpu.reg_write(UC_ARM_REG_R7, table_base)
        cpu.emu_start(0x200B2BF8, 0x200B2C94, count=5000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200B2C94
    child = 0x10A00  # Native task record pointers can be encoded in 512-byte units.
    for address, value in ((0x10810, child), (0x203B5B40, 0x10d00), (0x10d20, 0x10400 >> 9),
                           (0x10478, 0x12000 if linked is not None else 0x10300), (child + 0x158, 4)):
        cpu.mem_write(address, struct.pack("<I", value))
    # Fields established earlier on this specific successful constructor path.
    cpu.mem_write(child + 0x90, struct.pack("<4I", 190, 255, 1, 1))
    cpu.mem_write(child + 0xac, struct.pack("<II", 190, 1))
    cpu.mem_write(child + 0xbc, struct.pack("<I", 1))
    cpu.mem_write(child + 0xdc, struct.pack("<II", 0, 23000))
    cpu.mem_write(child + 0x1ec, struct.pack("<II", 1405060, 1405572))
    cpu.mem_write(child + 0x244, struct.pack("<I", 1405572))
    lower, upper = 0x152000, 0x157000
    cpu.mem_map(lower, upper - lower, 3)
    evidence = {}

    def submit(guest: Uc, first: int, frame: int) -> tuple[int, int]:
        """Run both constructor requests against the same kernel objects and caller stack."""
        assert lower <= first <= upper - 16 and lower <= frame <= upper - 128
        stack_image = bytes(guest.mem_read(lower, upper - lower))
        cpu.mem_write(lower, stack_image)
        cpu.mem_write(first, struct.pack("<4I", 384, 40, 0, 0))
        packet = bytes(guest.mem_read(frame, 128))
        rows = list(struct.iter_unpack("<4I", packet))
        assert [row[0] for row in rows] == [257] * 6 + [259, 391]
        assert (rows[1][2], rows[2][2]) == (0xB2EE4, 0x157280)
        assert lower <= rows[6][1] <= upper - 4 and rows[6][2] == 4
        saved_input = bytes(guest.mem_read(rows[6][1], 4))
        for address in (first, frame):
            cpu.reg_write(UC_ARM_REG_R0, association.task_object if association else 0x10800)
            cpu.reg_write(UC_ARM_REG_R1, address)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(target, 0x11000, count=8000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0, (address, cpu.reg_read(UC_ARM_REG_R0))
            if address == first:
                assert cpu.mem_read(first, 16) == struct.pack("<4I", 384, 40, 0, 1)
                # The parent reused this part of its stack between the two calls.
                cpu.mem_write(lower, stack_image)
        reply = bytes(cpu.mem_read(frame, 128))
        replies = list(struct.iter_unpack("<4I", reply))
        assert all(row[3] == 1 for row in replies)
        assert replies[6][1:3] == (rows[6][1] + 4, 0)
        current = bytes(cpu.mem_read(lower, upper - lower))
        expected = bytearray(stack_image)
        offset = frame - lower
        expected[offset:offset + len(reply)] = reply
        assert current == expected
        sp, entry = struct.unpack("<II", cpu.mem_read(child + 0x18, 8))
        evidence.update(request=packet.hex(), reply=reply.hex(), indirect_word=saved_input.hex(),
                        saved_entry=entry, saved_sp=sp, initialized=initialize)
        if not initialize:
            assert (entry, sp) == (0, 0)
            raise MissingChildContext
        assert (entry, sp) == (rows[1][2], rows[2][2])
        assert cpu.mem_read(child + 0x14, 4) == struct.pack("<I", rows[4][2])
        assert cpu.mem_read(child + 0x3c, 4) == struct.pack("<I", rows[5][2])
        active_request = struct.unpack("<I", cpu.mem_read(0x203B5B40, 4))[0]
        assert cpu.mem_read(active_request + 0x24, 4) == struct.pack("<I", frame + 112)
        assert cpu.mem_read(active_request + 0x28, 4) == cpu.mem_read(child + 0x138, 4) == bytes(4)
        guest.mem_write(frame, reply)
        return entry, sp

    def set_stack_register(upper: int) -> None:
        """Apply the observed child R4 setup to the same native record as the accepted frame."""
        setter, setter_adapter, setter_kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 52)
        assert (setter, setter_adapter, setter_kind) == (0x200AC87C, 17, 6)
        assert initialize and upper == 1405572
        expected = bytearray(cpu.mem_read(child, 0x264))
        struct.pack_into("<I", expected, 14 * 4, upper)
        cpu.reg_write(UC_ARM_REG_R0, association.task_object if association else 0x10800)
        cpu.reg_write(UC_ARM_REG_R1, 4)
        cpu.reg_write(UC_ARM_REG_R2, upper)
        cpu.reg_write(UC_ARM_REG_R3, 1)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(setter, 0x11000, count=128)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(child, len(expected)) == expected

    association = ChildAssociation(cpu, kernel, child, linked, parent_priority, initial_handle, map_child_stack, object_limit) if linked is not None else None
    if model_space_owner:
        assert association is not None and object_limit == 291
        # The populated slot pages already exist. Only their used count and owner are modeled.
        cpu.mem_map(0x1c000, 4096, 3)
        owner_record = 0x1c000
        cpu.mem_write(owner_record, struct.pack("<I", 3))
        cpu.mem_write(owner_record + 16, struct.pack("<I", association.space))
        cpu.mem_write(association.space, struct.pack("<I", owner_record))
        cpu.mem_write(association.space + 0x4c, struct.pack("<I", object_limit - association.direct_count))

    if association:
        # Model HEALTH as the current space in slot zero, with its five initial stack pages.
        stack_pages = 0x18000
        cpu.mem_map(stack_pages, 4096, 3)
        cpu.mem_write(0x203B5BE0, struct.pack("<I", association.space))
        cpu.mem_write(association.space + 0x64, struct.pack("<I", stack_pages))
        for page in range(lower, upper, 4096):
            cpu.mem_write(stack_pages + 4 * (page >> 12), struct.pack("<I", page | 0xFFE))
    try:
        assert not (service_unavailable and observe_service)
        result = startup(image, trace, explore=True, reject_region=True, probe_clocks=True,
                         missing_file=True, parent_scheduling=(255, 1), transfer_first_child=True, clock_classes=(0, high_res_class),
                         write_child_name=True, apply_child_priority=True, set_child_timer=True,
                         complete_first_packet=True, boot_stack_reserve=0, submit_child_frame=submit, set_child_stack_register=set_stack_register,
                         child_association=association, explore_message=explore_message, model_space_owner=model_space_owner,
                         region_attributes=region_attributes, unbound_service=unbound_service, set_clock_epoch=set_clock_epoch, filesystem_reply=filesystem_reply,
                         broker_reply=partial(query_empty_service_directory, kernel) if service_unavailable else observe_service)
    except MissingChildContext:
        assert not initialize and evidence
        return evidence
    assert initialize and result["boundary"]["accepted_frame"]["task"] == 276
    return dict(kernel=evidence, application=result["boundary"], stop=result["stop"],
                pc=result["pc"], instruction_events=trace.count)


class MissingChildContext(Exception):
    """Stop the zero-table control before acknowledging an unusable saved context."""


def parent_continuation(trace: Path, interrupted: bool) -> list[int]:
    """Read parent instruction addresses after activation returns or the child yields."""
    addresses = []
    recording = False
    with gzip.open(trace, "rt") as stream:
        for line in stream:
            _, task, kind, *fields = json.loads(line)
            if interrupted:
                recording = task == "resumed-parent"
            elif kind == "kernel" and fields[1:3] == [276, 54]:
                recording = True
            if recording and kind == "instruction" and task in ("startup", "resumed-parent"):
                addresses.append(fields[0])
    return addresses


def main() -> None:
    """Run both fixtures and retain the successful application instruction and service trace."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--companion", action="store_true", help="compare linked and missing child companion requests")
    args = parser.parse_args()
    image = args.elf.read_bytes()
    if not __debug__ or hashlib.sha256(image).hexdigest() != IMAGE_HASH:
        parser.error("requires the archived stock application ELF and assertions")
    kernel = load_kernel(args.firmware)
    args.output.mkdir(parents=True, exist_ok=True)
    if args.companion:
        results = {}
        for linked, name, priority, stop in ((False, "missing", 255, (4, 162)),
                                             (True, "linked", 255, (285, 59)),
                                             (True, "child-selected", 127, (278, 152))):
            with gzip.open(args.output / f"companion-{name}.ndjson.gz", "wt") as stream:
                result = run_frame(image, kernel, Trace(stream, {"instruction", "task", "kernel"}, 100000),
                                   True, linked, priority)
            boundary = result["application"]
            assert (boundary["r0"], boundary["r1"]) == stop
            results[name] = result
        parent = results["linked"]["application"]
        child = results["child-selected"]["application"]
        assert parent["dispatch_transfer"]["selected_task"] == 0x10400
        assert child["dispatch_transfer"]["selected_task"] == 0x10a00
        assert parent["first_descriptor"] == child["first_descriptor"]
        with gzip.open(args.output / "missing-stack-page.ndjson.gz", "wt") as stream:
            missing_page = run_frame(image, kernel, Trace(stream, {"task", "kernel"}, 100000),
                                     True, True, 127, map_child_stack=False)
        results["missing_stack_page"] = missing_page["application"]["first_descriptor"]
        messages = []
        for priority in (127, 255):
            with gzip.open(args.output / f"message-{priority}.ndjson.gz", "wt") as stream:
                result = run_frame(image, kernel, Trace(stream, {"instruction", "task", "kernel"}, 100000),
                                   True, True, priority, explore_message=True, object_limit=292)
            assert result["stop"] == "kernel interface"
            message = result["application"]["exploratory_message"]
            assert [item["r3"] for item in message["allocations"]] == [290, 291, 292]
            assert message["completion"]["returned_words"] == [128, 0, 0, 1]
            parent_calls = [call for call in message["after_completion"] if call["task"] == 4]
            assert [call["operation"] for call in parent_calls] == [57, 133, 141, 104, 93]
            assert message["completion"]["task"] == (0x10a00 if priority == 127 else 0x10400)
            if priority == 127:
                assert [wait["task"] for wait in message["child_waits"]] == [0x10a00, 0x10400]
            messages.append(message)
        assert messages[0]["rows"] == messages[1]["rows"]
        assert messages[0]["returned"]["r5"] == messages[1]["event"]["r5"] == 81
        assert messages[0]["allocations"] == messages[1]["allocations"]
        results["exploratory_messages"] = messages
        with gzip.open(args.output / "message-exhausted.ndjson.gz", "wt") as stream:
            exhausted = run_frame(image, kernel, Trace(stream, {"instruction", "task", "kernel"}, 100000),
                                  True, True, 127, explore_message=True)
        assert exhausted["stop"] == "kernel interface"
        control = exhausted["application"]["exploratory_message"]
        assert control["allocation_error"]["status"] == 3 and len(control["allocations"]) == 2
        assert (control["child_calls"][-1]["handle"], control["child_calls"][-1]["operation"]) == (1, 0)
        results["exhausted_message"] = control
        for priority in (127, 255):
            with gzip.open(args.output / f"growth-{priority}.ndjson.gz", "wt") as stream:
                growth = run_frame(image, kernel, Trace(stream, {"instruction", "task", "kernel"}, 100000),
                                   True, True, priority, explore_message=True, model_space_owner=True)
            message = growth["application"]["exploratory_message"]
            assert [item["handle"] for item in message["parent_semaphores"]] == [293, 294, 295]
            assert [item["r3"] for item in message["allocations"]] == [290, 291, 292]
            assert message["region_queries"] == [dict(handle=257, index=0, status=0, r3=4096, r5=65535)]
            stop = message["after_completion"][-1]
            assert (stop["task"], stop["handle"], stop["operation"]) == (4, 257, 8)
            results.setdefault("modeled_growth", []).append(message)
        region_runs = []
        for attributes in (0, 7):
            for priority in (127, 255):
                with gzip.open(args.output / f"regions-{attributes}-{priority}.ndjson.gz", "wt") as stream:
                    result = run_frame(image, kernel, Trace(stream, {"instruction", "task", "kernel"}, 100000),
                                       True, True, priority, explore_message=True, model_space_owner=True,
                                       region_attributes=attributes)
                message = result["application"]["exploratory_message"]
                handles = list(range(257, 272))
                assert [query["handle"] for query in message["region_queries"]] == handles
                assert message["attribute_queries"] == [dict(handle=h, attributes=attributes) for h in handles]
                assert message["noncontiguous_pairs"] == [[h, h - 1, 39] for h in handles[1:]]
                assert message["null_region_pairs"] == [[0, h, 16] for h in handles[1:]]
                assert [item["handle"] for item in message["parent_semaphores"]] == list(range(293, 298))
                assert message["space_fields"] == [[1, 0], [0, 796968], [2, 64], [1, 7]]
                request = message["initial_service_message"]
                assert (request["verb"], request["name"]) == ("procure", "PJFSClientConnection")
                region_runs.append(dict(attributes=attributes, priority=priority, region_queries=message["region_queries"],
                                        space_fields=message["space_fields"], service_request=request))
        results["exploratory_regions"] = region_runs
        with gzip.open(args.output / "service-unbound.ndjson.gz", "wt") as stream:
            result = run_frame(image, kernel, Trace(stream, {"instruction", "task", "kernel"}, 100000),
                               True, True, 255, explore_message=True, model_space_owner=True,
                               region_attributes=7, unbound_service=True)
        message = result["application"]["exploratory_message"]
        stop = message["after_completion"][-1]
        assert (stop["handle"], stop["operation"]) == (4, 162)
        results["unbound_service"] = dict(status=message["unbound_service_status"], next_request=stop)
        for label, clock_class, epoch, status in (("service-unavailable", 0, False, 68),
                                                  ("retry-clock-unset", 7, False, 118),
                                                  ("retry-clock-armed", 7, True, 0)):
            with gzip.open(args.output / f"{label}.ndjson.gz", "wt") as stream:
                result = run_frame(image, kernel, Trace(stream, {"instruction", "task", "kernel"}, 100000),
                                   True, True, 255, explore_message=True, model_space_owner=True,
                                   region_attributes=7, service_unavailable=True, high_res_class=clock_class,
                                   set_clock_epoch=epoch)
            message = result["application"]["exploratory_message"]
            stop = message["after_completion"][-1]
            assert result["stop"] == "kernel interface"
            assert message["retry_interval"] == [0, 0x10000000] and message["retry_clock_class"] == clock_class
            assert message["timer_program_status"] == status and message["retry_timer"] == dict(handle=298, clock=6)
            assert (stop["handle"], stop["operation"]) == ((298, 153) if epoch else (4, 162))
            outcome = dict(reply=message["experimental_service_reply"], interval=message["retry_interval"],
                           clock_class=clock_class, epoch_initialized=epoch, timer=message["retry_timer"],
                           program_status=status, next_request=stop)
            if epoch:
                wait, expiry = message["timer_wait"], message["timer_expiry"]
                assert expiry["before"] == dict(task_state=21, selected=wait["selected"])
                assert expiry["after"] == dict(task_state=0, selected=wait["parent"])
                outcome.update(wait=wait, expiry=expiry)
            results[label.replace("-", "_")] = outcome
        resumed = parent_continuation(args.output / "companion-child-selected.ndjson.gz", True)
        uninterrupted = parent_continuation(args.output / "companion-linked.ndjson.gz", False)
        assert resumed == uninterrupted and len(resumed) == 353
        results["matched_parent_instructions"] = len(resumed)
        with gzip.open(args.output / "parent-alternate.ndjson.gz", "wt") as stream:
            alternate = run_frame(image, kernel, Trace(stream, {"instruction", "task", "kernel"}, 100000),
                                  True, True, 255, 8)
        assert alternate["application"]["initial_companion"] == 8
        assert parent_continuation(args.output / "parent-alternate.ndjson.gz", False) == uninterrupted
        original_words = results["linked"]["application"]["parent_peer_request"]["words"]
        alternate_words = alternate["application"]["parent_peer_request"]["words"]
        differences = [(i, old, new) for i, (old, new) in enumerate(zip(original_words, alternate_words, strict=True))
                       if old != new]
        assert differences == [(26, 7, 8)]
        results["alternate_parent"] = alternate
        print(json.dumps(results, indent=2))
        return
    with gzip.open(args.output / "frame-events.ndjson.gz", "wt") as stream:
        control = run_frame(image, kernel, Trace(stream, set(), 100000), False)
        continuation = run_frame(image, kernel, Trace(stream, {"instruction", "task", "kernel"}, 100000), True)
    print(json.dumps(dict(zero_table=control, continuation=continuation), indent=2))


if __name__ == "__main__":
    main()
