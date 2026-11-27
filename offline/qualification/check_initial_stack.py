"""Check HEALTH stack provenance and launch-SP sensitivity through child frame submission."""

import argparse
import hashlib
import json
import struct
from pathlib import Path

from check_startup_clocks import ExecutionTrace
from health_lifecycle import initial_stack, initial_task, startup
from stock_tail import IMAGE_HASH


class StackTrace(ExecutionTrace):
    """Track the lowest and highest SP seen immediately before a guest instruction."""

    def __init__(self) -> None:
        """Start with empty stack observations."""
        super().__init__()
        self.low = 0xFFFFFFFF
        self.high = 0

    def record(self, kind: str, *fields: int) -> None:
        """Retain the PC digest and collect observed SP extrema."""
        super().record(kind, *fields)
        if kind == "stack":
            _, sp = fields
            self.low = min(self.low, sp)
            self.high = max(self.high, sp)


def main() -> None:
    """Resolve all boot stacks and compare the first child across three launch stack reservations."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    image = parser.parse_args().elf.read_bytes()
    if not __debug__ or hashlib.sha256(image).hexdigest() != IMAGE_HASH:
        parser.error("requires assertions and the archived stock application ELF")
    offset = 0x16596FC
    translate = offset - 0x3D85000
    task_count = struct.unpack_from("<I", image, offset + 8)[0]
    stacks = [initial_stack(image, offset, translate, i) for i in range(task_count)]
    task_index, _ = initial_task(image, offset, translate)
    lower, upper, name = stacks[task_index]
    assert (lower, upper, name) == (0x152000, 0x157000, ".health.Initial.stack")
    runs = []
    for reserved in (0, 8, 64):
        trace = StackTrace()
        result = startup(image, trace, explore=True, reject_region=True, probe_clocks=True, missing_file=True,
                         parent_scheduling=(255, 1), transfer_first_child=True, write_child_name=True,
                         apply_child_priority=True, set_child_timer=True, complete_first_packet=True,
                         boot_stack_reserve=reserved)
        end = result["boundary"]
        child = end["prepared_context"]
        assert lower <= trace.low <= trace.high == upper - reserved
        assert lower <= child["frame"] and child["frame"] + 44 <= upper
        assert child["entry"] == end["constructor_events"][0]["requested_entry"]
        assert child["task"] == end["r0"] and end["r1"] == 179
        assert child["frame"] == end["operation_179"]["argument"]
        assert end["child_bounds"]["lower"] >= upper
        runs.append(dict(reserved=reserved, minimum_sp=trace.low, maximum_sp=trace.high,
                         frame=child["frame"], child_sp=child["initial_sp"], child_entry=child["entry"],
                         instructions=trace.count, pc_digest=trace.instructions.hexdigest()))
    assert len({run["pc_digest"] for run in runs}) == 1
    assert len({(run["child_sp"], run["child_entry"]) for run in runs}) == 1
    assert len({run["frame"] + run["reserved"] for run in runs}) == 1
    print(json.dumps(dict(task_stacks=len(stacks), section=name, lower=lower, upper=upper, runs=runs), indent=2))


if __name__ == "__main__":
    main()
