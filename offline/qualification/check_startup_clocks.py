"""Compare every clock-class pair through submission of the first HEALTH child frame."""

import argparse
import hashlib
import struct
from io import StringIO
from pathlib import Path

from health_lifecycle import Trace, startup
from stock_tail import IMAGE_HASH


class ExecutionTrace(Trace):
    """Digest ordered guest instruction addresses while retaining the instruction budget."""

    def __init__(self) -> None:
        """Start one independent startup trace."""
        super().__init__(StringIO(), set(), 100000)
        self.instructions = hashlib.sha256()

    def record(self, kind: str, *fields: int) -> None:
        """Accumulate the address and width of each executed instruction."""
        if kind == "instruction":
            self.instructions.update(struct.pack("<II", *fields))


def main() -> None:
    """Compare control flow and frame contents across the two three-bit clock replies."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    image = parser.parse_args().elf.read_bytes()
    if not __debug__ or hashlib.sha256(image).hexdigest() != IMAGE_HASH:
        parser.error("requires assertions and the archived stock application ELF")
    baseline = None
    for standard in range(8):
        for high_res in range(8):
            trace = ExecutionTrace()
            result = startup(image, trace, explore=True, reject_region=True, probe_clocks=True, missing_file=True,
                             parent_scheduling=(255, 1), transfer_first_child=True, write_child_name=True,
                             apply_child_priority=True, set_child_timer=True, complete_first_packet=True,
                             clock_classes=(standard, high_res))
            end = result["boundary"]
            observed = (trace.instructions.hexdigest(), trace.count, end["r0"], end["r1"], end["prepared_context"],
                        end["operation_179"], end["child_timer"], end["allocated_semaphores"])
            if baseline is None:
                assert (end["r1"], end["prepared_context"]["entry"]) == (179, 0xB2EE4)
                baseline = observed
            assert observed == baseline, (standard, high_res, observed)
    print(f"64 clock-class pairs reached the same child frame in {baseline[1]} instructions. PC trace {baseline[0]}")


if __name__ == "__main__":
    main()
