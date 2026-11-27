"""Trace stock HEALTH startup and a separately seeded thermal worker schedule."""

import argparse
import hashlib
import json
import struct
from datetime import datetime
from pathlib import Path
from typing import TextIO

import unicorn
from unicorn import Uc, UcError
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1

from curve_output import ZONE_RECORDS, captured_pieces
from integration import TABLE, REGISTER, OutputPasses, execute, read, store
from rear_fan_handover import configure_rear_channels, rear_report
from scan_history import Scan, run_scans
from stock_tail import IMAGE_HASH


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


def startup(image: bytes, trace: Trace) -> dict:
    """Load segment-backed HEALTH descriptors and probe the local text entry."""
    cpu = Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_ARM)
    offset = 0x16596FC
    translate = offset - 0x3D85000
    partitions = struct.unpack_from("<I", image, offset + 4)[0]
    count, table = struct.unpack_from("<II", image, translate + partitions + 8 * 64 + 4)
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
    cpu.mem_map(0x4000000, 8192, 3)
    cpu.reg_write(UC_ARM_REG_SP, 0x4002000)
    trace.attach(cpu)
    boundary = {}

    def kernel(machine: Uc, number: int, data: object) -> None:
        """Stop at the first unmodeled kernel operation with caller evidence."""
        boundary.update(interrupt=number, r0=machine.reg_read(UC_ARM_REG_R0),
                        r1=machine.reg_read(UC_ARM_REG_R1), lr=machine.reg_read(UC_ARM_REG_LR))
        machine.emu_stop()

    cpu.hook_add(unicorn.UC_HOOK_INTR, kernel)
    try:
        cpu.emu_start(0x10000, 0xffffffff, count=trace.budget)
        reason = "kernel interface" if boundary else "budget or end address"
    except UcError as error:
        reason = str(error)
    return dict(regions=regions, boundary=boundary, stop=reason, pc=cpu.reg_read(UC_ARM_REG_PC))


def workers(image: bytes, trace: Trace, fault: bool) -> dict:
    """Run the fan loop between health scans on one persistent fixture."""
    capture = Path(__file__).resolve().parents[2] / "evidence/lifecycle/passive.json"
    fixture = json.loads(capture.read_text())
    rows = fixture["samples"]
    context = None
    results = []
    writes: list[list[int]] = []
    origin = datetime.fromisoformat(rows[0]["time"])

    def write(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        """Keep register transactions distinct from later cache reports."""
        fan = address - REGISTER + 4
        writes.append([fan, value])
        trace.record("peripheral", fan, value)

    def fan(run: OutputPasses, scan: Scan) -> None:
        """Resume the saved fan task and service a modeled reporting request."""
        nonlocal context
        cpu = run.cpu
        scan_context = cpu.context_save()
        row = rows[len(results)]
        trace.ms = round((datetime.fromisoformat(row["time"]) - origin).total_seconds() * 1000)
        trace.task = "fan"
        if context is None:
            store(cpu, 0xC8A6C, 101, 4)  # synthetic fan semaphore handle
            configure_rear_channels(cpu, captured_pieces(), include_front=True)
            # The passive session occupies the next archived PCI 3 segment throughout.
            cpu.mem_write(ZONE_RECORDS[0] + 0xC0, struct.pack("<BBhhBB", 2, 0, 3000, 3700, 100, 135))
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
        for zone, temp in zip(ZONE_RECORDS, row["pci"], strict=True):
            store(cpu, zone + 0x82, round(temp * 100), 2)
        writes.clear()
        execute(cpu, start, 0xE15458, instruction_limit=200000)
        # Model return from the sleep call. The following loop-back executes in ARM.
        cpu.reg_write(UC_ARM_REG_PC, 0xE1545C)
        context = cpu.context_save()
        trace.task = "report"
        report = rear_report(cpu)
        results.append(dict(ms=trace.ms, writes=writes.copy(), reported=report,
                            observed=row["observed"], fault_edges=scan.edges))
        cpu.context_restore(scan_context)
        trace.task = "scan"
        if len(results) < len(rows):
            trace.ms = round((datetime.fromisoformat(rows[len(results)]["time"]) - origin).total_seconds() * 1000)

    trace.task = "scan"
    samples = tuple(0 if fault and i == 1 else 1 for i in range(len(rows)))
    run_scans(image, samples, after_scan=fan, observe_cpu=trace.attach)
    for result in results:
        commands = result["writes"]
        if [pair[0] for pair in commands] != list(range(1, 7)):
            raise AssertionError(("incomplete channel dispatch", result))
        if [pair[1] for pair in commands[3:]] != list(result["reported"]):
            raise AssertionError(("rear report differs from issue", result))
    return dict(passes=results, synthetic_fault=fault)


def main() -> None:
    """Write a deterministic stock run summary and optional event stream."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("startup", "workers"))
    parser.add_argument("--elf", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--budget", type=int, default=5000000)
    parser.add_argument("--fault", action="store_true")
    parser.add_argument("--trace", nargs="*", choices=("instruction", "branch", "stack", "memory", "peripheral"), default=[])
    args = parser.parse_args()
    image = args.elf.read_bytes()
    if hashlib.sha256(image).hexdigest() != IMAGE_HASH or args.budget < 1 or not __debug__:
        parser.error("requires stock v2.77, a positive budget and Python assertions")
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "events.ndjson").open("w") as stream:
        trace = Trace(stream, set(args.trace), args.budget)
        result = startup(image, trace) if args.mode == "startup" else workers(image, trace, args.fault)
    result.update(mode=args.mode, instructions=trace.count, sha256=IMAGE_HASH, unicorn=unicorn.__version__)
    (args.out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
