"""Observe the stock TCP/IP prerequisite in the root boot replay.

The short run stops at the board handoff. The longer run reaches HEALTH's first
platform request and checks that the same kernel service stayed unavailable.
"""

import argparse
import gzip
import hashlib
import json
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1

from board_record_producer import produce_board_page
from check_root_boot import check_root_boot
from health_device_readings import READINGS_MUTEX
from runtime_lookup import CLIENT_SERVICE
from stock_tail import IMAGE_HASH
from verify_processor_query import load_kernel
from xeplat_receive import HealthStartupBoundary


def check_network_startup(firmware: Path, elf: Path, through_health: bool,
                          explore_health_to: HealthStartupBoundary | None = None) -> list[dict[str, int | str]]:
    """Verify the stock launcher decision and, optionally, the client-visible result.

    Args:
        firmware: Pinned v2.77 firmware image.
        elf: Pinned stock application ELF.
        through_health: Continue to HEALTH's first request to xeplat.
        explore_health_to: Supply the observed platform reply and check the selected later boundary.

    Returns:
        Native instruction observations in execution order.
    """
    image = elf.read_bytes()
    assert __debug__ and hashlib.sha256(image).hexdigest() == IMAGE_HASH
    assert through_health or not explore_health_to
    events: list[dict[str, int | str]] = []
    exploration: list[dict[str, int | str]] = []

    def observe(cpu: Uc, pc: int, size: int, name: str) -> None:
        """Capture the lookup operand, service statuses and launcher flags.

        Args:
            cpu: Boot kernel machine.
            pc: Current instruction's linked address.
            size: Size of the instruction in bytes.
            name: Description of the observation.
        """
        assert size == 4
        row: dict[str, int | str] = dict(event=name, pc=pc)
        if pc == 0x20040BA0:
            row["name"] = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), 10)).rstrip(b"\0").decode("ascii")
        elif pc == 0x20040C2C:
            row.update(interface0_flags=cpu.reg_read(UC_ARM_REG_R0), interface1_flags=cpu.reg_read(UC_ARM_REG_R1))
        elif pc in (0x20040BA4, 0x20040938, 0x20044B74):
            row["status"] = cpu.reg_read(UC_ARM_REG_R0)
        events.append(row)

    def attach(cpu: Uc) -> None:
        """Install read-only observations before any kernel code executes.

        Args:
            cpu: Fresh boot kernel machine.
        """
        sites = {
            0x200967A4: "linked device initializer list",
            0x2001D994: "IODNETCFG initializer",
            0x20044B64: "InetServer launcher",
            0x20040BA0: "network configuration lookup",
            0x20040BA4: "network configuration lookup result",
            0x20040938: "network configuration read result",
            0x20040C2C: "native network flags",
            0x20044B74: "InetServer prerequisite result",
            0x20044B7C: "InetServer constructor call",
            0x20044FC4: "InetServer entry",
            0x200715B4: "TCP/IP client manager",
            0x20071774: "TCP/IP client publication",
        }
        for pc, name in sites.items():
            cpu.hook_add(UC_HOOK_CODE, observe, user_data=name, begin=pc, end=pc)

    with tempfile.TemporaryDirectory() as scratch:
        trace = Path(scratch) / "boot.ndjson"
        check_root_boot(
            load_kernel(firmware), image, trace, prepare=True, elf_source=True, iterate=True,
            board_mib=128, translation_tables=True, copy_stacks=True, boot_clocks=True,
            publish_request=True, startup_stage="image-buffer" if through_health else "board-outer",
            board_page=produce_board_page(firmware, 0x1B1C), hold_retry_clock=through_health,
            sram_fill=0 if through_health else None, i2c_inputs=(4, 5) if through_health else None,
            dhcp_counter=12885025344 if through_health else None, xeplat_selector=234 if through_health else None,
            attach_observers=attach, explore_health_to=explore_health_to,
        )
        if through_health:
            rows = [json.loads(line) for line in trace.read_text().splitlines()]
            lookup_replies = [
                row["response_word"] for row in rows
                if row.get("event") == "runtime resource lookup reply"
                and row.get("partition") == 8 and row.get("name") == CLIENT_SERVICE
            ]
            assert lookup_replies == [138] * 80
            if explore_health_to:
                model, = [row for row in rows if row.get("event") == "exploratory modeled HEALTH platform reply"]
                assert not any(row.get("event") == "HEALTH blocked on first xeplat request" for row in rows)
                continuation = rows[rows.index(model) + 1:]
                exploration.append(model)
                if explore_health_to == "blackbox":
                    native, = [row for row in continuation if row.get("name") == "BLACKBOX" and row.get("partition") == 8]
                    assert native["event"] == "runtime resource lookup reply" and native["response_word"] == 138
                    assert model["task"] == native["task"]
                    exploration.append(native)
                else:
                    failures = [row for row in continuation if row.get("event") == "exploratory modeled HEALTH logging failure"]
                    assert {row["name"] for row in failures} == {"BLACKBOX", "MRFYIRAM"}
                    native, = [row for row in continuation if row.get("event") == "native HEALTH device readings initialized"]
                    assert model["task"] == native["task"] and all(row["task"] == native["task"] for row in failures)
                    assert native["pc"] == 0x6ed90
                    assert native["stores"][0] == [0x6ece0, 0xbd000, 4]
                    assert native["stores"][-1] == [0x6ed8c, 0xbe271, 1]
                    exploration.extend((*failures, native))
                    if explore_health_to in ("device-mutex", "device-mutex-lookup"):
                        mutex, = [row for row in continuation if row.get("event") == "native HEALTH device-readings mutex registration reply"]
                        assert mutex["task"] == model["task"]
                        exploration.append(mutex)
                        if explore_health_to == "device-mutex-lookup":
                            resume, = [row for row in continuation if row.get("event") == "exploratory modeled HEALTH mutex resume"]
                            lookup, = [row for row in continuation if row.get("name") == READINGS_MUTEX]
                            assert lookup["task"] == resume["task"] == model["task"]
                            assert lookup["target"] == mutex["broker_record"] and lookup["response_word"] == 0
                            exploration.extend((resume, lookup))
            else:
                assert any(row.get("event") == "HEALTH blocked on first xeplat request" for row in rows)
                evidence = Path(__file__).resolve().parents[2] / "evidence/lifecycle/xeplat-selector.json.gz"
                assert hashlib.sha256(trace.read_bytes()).hexdigest() == json.loads(gzip.decompress(evidence.read_bytes()))["sha256"]
    assert events == [
        dict(event="InetServer launcher", pc=0x20044B64),
        dict(event="network configuration lookup", pc=0x20040BA0, name="IODNETCFG"),
        dict(event="network configuration lookup result", pc=0x20040BA4, status=138),
        *[dict(event="network configuration read result", pc=0x20040938, status=16)] * 4,
        dict(event="native network flags", pc=0x20040C2C, interface0_flags=0, interface1_flags=0),
        dict(event="InetServer prerequisite result", pc=0x20044B74, status=1),
    ]
    return events + exploration


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("elf", type=Path)
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument("--through-health", action="store_true", help="also verify the longer selector replay")
    stage.add_argument("--explore-health-reply", action="store_true", help="replay an observed platform reply and run the BLACKBOX lookup")
    stage.add_argument("--explore-device-readings", action="store_true", help="model logging failures and run the first HEALTH device-readings writes")
    stage.add_argument("--explore-device-mutex", action="store_true", help="also follow the device-readings mutex registration")
    stage.add_argument("--explore-device-mutex-lookup", action="store_true", help="model the caller's resume and verify the native mutex lookup")
    options = parser.parse_args()
    boundary: HealthStartupBoundary | None = None
    if options.explore_device_mutex_lookup:
        boundary = "device-mutex-lookup"
    elif options.explore_device_mutex:
        boundary = "device-mutex"
    elif options.explore_device_readings:
        boundary = "device-readings"
    elif options.explore_health_reply:
        boundary = "blackbox"
    for event in check_network_startup(options.firmware, options.elf, options.through_health or boundary is not None,
                                       explore_health_to=boundary):
        print(json.dumps(event))
