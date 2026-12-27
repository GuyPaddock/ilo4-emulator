"""Measure simulated time to the pending fan retry across contiguous saved checkpoints."""

from check_thermal_workers_trace import Rows, load_rows, matching
from check_provider_config import EXPECTED

FAN = 0x229EE000
TIMER = 407
PATH = ("eeprom-return", "eeprom-sync", "ilo-call", "ilo-endpoint", "ilo-client", "host-service",
        "host-monitors", "perstat", "media-boot-clear", "second-log", "provider-config", "board-wait", "ip-return",
        "power-host", "host-replies", "power-gpio", "uhci-power", "power-delay", "usb-listener", "usb-keyboard")


def pending_wait(through: str = PATH[-1]) -> tuple[dict, Rows]:
    rows = load_rows(EXPECTED.with_name(PATH[0] + ".ndjson.gz"))
    arm = matching(rows, "timer blocked into idle", task=FAN, partition=8, handle=TIMER)[-1]
    index = next(i for i, row in enumerate(rows) if row is arm)
    lookup, posted = rows[index-2:index]
    assert lookup["event"] == "HEALTH service lookup result" and lookup["task"] == FAN
    assert (lookup["name"], lookup["result"]) == ("pwrmgr_api", 138)
    assert (posted["operation"], posted["handle"], posted["status"]) == (70, TIMER, 0)
    later = rows[index+1:]
    for name in PATH[1:PATH.index(through) + 1]:
        later.extend(load_rows(EXPECTED.with_name(name + ".ndjson.gz")))
    return arm, later


def remaining(arm: dict, later: Rows) -> int:
    assert arm["remaining_q32"] == 1 << 29
    now = arm["deadline"] - arm["remaining_q32"]
    first = later[0]
    assert (first["event"], first["task"], first["handle"]) == ("idle clock delivery", FAN, TIMER)
    for row in later:
        assert row.get("next_task") != FAN and row.get("selected") != FAN
        assert row is first or row.get("task") != FAN
        if row["event"] == "idle clock delivery":
            assert now <= row["now"] < arm["deadline"]
            now = row["now"]
    return arm["deadline"] - now


if __name__ == "__main__":
    assert __debug__
    arm, later = pending_wait()
    gap = remaining(arm, later)
    for changed in (dict(event="idle clock delivery", now=arm["deadline"]),
                    dict(event="native task switch", next_task=FAN),
                    dict(event="timer blocked into idle", task=FAN)):
        try:
            remaining(arm, [*later, changed])
        except AssertionError:
            continue
        raise AssertionError(changed)
    print(f"Fan timer {TIMER} has {gap} Q32 units ({gap * 1000 / 2**32:.3f} simulated ms) "
          f"remaining at the last recorded idle delivery across {len(PATH)} traces.")
