"""Check which startup decisions depend on the modeled parent scheduling pair."""

import sys
from hashlib import sha256
from io import StringIO
from pathlib import Path

from health_lifecycle import Trace, startup
from stock_tail import IMAGE_HASH


def check_child_request(image: bytes) -> None:
    """Vary each parent field and check the stock creator's observable requests."""
    if not __debug__ or sha256(image).hexdigest() != IMAGE_HASH:
        raise ValueError("requires assertions and the pinned stock application ELF")
    for scheduling in ((127, 1), (255, 1), (127, 255), (255, 255)):
        trace = Trace(StringIO(), set(), 100000)
        run = startup(image, trace, explore=True, reject_region=True, probe_clocks=True,
                      missing_file=True, parent_scheduling=scheduling)
        boundary = run["boundary"]
        request, allocation = boundary["constructor_events"]
        assert (request["name"], request["requested_priority"], request["requested_entry"],
                request["requested_stack"]) == ("AspaceErrorHandler", 190, 0xB2EE4, 512)
        assert allocation["parent"] == 4 and allocation["created"] != allocation["companion"]
        assert (boundary["r0"], boundary["r1"]) == (allocation["created"], 35)
        assert boundary["scheduling_transfer"] == {"source": 4, "first": scheduling[0], "second": 1}
        continued = startup(image, Trace(StringIO(), set(), 100000), explore=True,
                            reject_region=True, probe_clocks=True, missing_file=True,
                            parent_scheduling=scheduling, transfer_first_child=True)["boundary"]
        assert continued["transfer_result"] == {
            "child": (scheduling[0], 1), "parent": (scheduling[0], scheduling[1] - 1)}
        assert bytes.fromhex(continued["child_backing_request"]["bytes_hex"]) == b"AspaceErrorHandler"
        assert (continued["r0"], continued["r1"]) == (allocation["created"], 92)
    prepared = startup(image, Trace(StringIO(), set(), 100000), explore=True,
                       reject_region=True, probe_clocks=True, missing_file=True, parent_scheduling=(255, 1),
                       transfer_first_child=True, write_child_name=True, apply_child_priority=True,
                       set_child_timer=True, complete_first_packet=True)["boundary"]
    request, allocation = prepared["constructor_events"]
    context = prepared["prepared_context"]
    lower, upper = prepared["child_bounds"]["stored"]
    assert prepared["child_timer"]["task"] == context["task"] == allocation["created"]
    assert context["entry"] == request["requested_entry"]
    assert upper - lower == request["requested_stack"] and lower <= context["initial_sp"] <= upper
    assert context["initial_sp"] == upper & ~7
    assert context["frame"] == prepared["operation_179"]["argument"]
    assert prepared["operation_179"]["words"] == (257, 40, 0, 0)
    print("Matched child creation and transfer operands for four parent scheduling pairs")


if __name__ == "__main__":
    check_child_request(Path(sys.argv[1]).read_bytes())
