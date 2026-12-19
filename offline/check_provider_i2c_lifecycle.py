"""Check the nested service transaction and isolated tick arithmetic while the EEPROM read waits."""

import gzip
import json
from pathlib import Path
import struct
import sys
import unittest


def check_continuation(rows):
    def only(event, **fields):
        matches = [r for r in rows if r["event"] == event and all(r.get(k) == v for k, v in fields.items())]
        assert len(matches) == 1, (event, fields, len(matches))
        return matches[0]

    pair = rows[0]
    assert pair["event"] == "I2C request at provider tick wait"
    assert pair["peer"] == pair["rx"] and pair["reverse"] == pair["request"] == pair["tx"]
    assert pair["state"] == pair["health_state"] == pair["server_state"] == 21
    assert not any(r.get("task") in (pair["task"], pair["health"], pair["worker"]) for r in rows[1:])
    before, during, after = [r for r in rows if r["event"] == "pending EEPROM clocks"]
    assert rows[1] is before and rows[-1] is after
    for sample in (before, during, after):
        assert (sample["client"], sample["worker"]) == (pair["task"], pair["worker"])
        assert sample["standard"] < sample["tick_deadline"]
        assert sample["high_res"] < sample["health_deadline"] < sample["i2c_deadline"]
        for field in ("ticker", "tick_deadline", "i2c_deadline", "health_deadline"):
            assert sample[field] == before[field]
    assert before["tick_deadline"] - before["standard"] == 3600 << 32
    assert before["standard"] == during["standard"]
    assert after["standard"] - during["standard"] == (1 << 32) // 1000
    for left, right in ((before, during), (during, after)):
        delta_us = right["counter"] - left["counter"]
        assert delta_us > 0
        error = ((right["high_res"] - left["high_res"]) * 1000000) - (delta_us << 32)
        assert abs(error) < 1000000

    lookup = only("runtime resource lookup reply", name="iLOEvents")
    assert lookup["response_word"] == 0 and lookup["partition"] == 34
    request = only("nested event delivery")
    send = only("native iLOEvents send")
    reply = only("nested event reply")
    release = only("original log sender selected")
    assert lookup["task"] == send["task"] == request["task"] == reply["receiver"] == release["worker"]
    assert lookup["handle"] == send["handle"] == 131 and lookup["target"] == send["endpoint"]
    assert send["receiver"] == request["receiver"] == reply["task"]
    assert request["tx"] == send["sender"] == reply["rx"]
    assert request["rx"] == send["paired"] == reply["tx"]
    assert request["log"] == reply["log"] == release["request"]
    assert request["peer"] == reply["peer"] == release["receive"]
    assert len({pair["tx"], pair["rx"], request["log"], request["peer"], request["tx"], request["rx"]}) == 6
    assert (request["advance"], request["value"], reply["advance"], reply["value"]) == (32, 40, 0, 22)
    assert release["resume"] == 0x1780A28
    log = next(r for r in reversed(rows[:rows.index(lookup)]) if r["event"] == "provider BLACKBOX delivery")
    assert (log["task"], log["worker"]) == (release["task"], release["worker"])
    assert log["length"] == 4164
    queued = only("provider IdleTask queued before kernel idle")
    started = only("partition resumed with verified initial mapping", task=queued["task"])
    assert started["entry"] == 0x104E8 and queued["priority"] == 1
    first, second = [r for r in rows if r["event"] == "idle clock delivery"]
    assert first["idle"] == second["idle"] != queued["task"]
    assert first["task"] == queued["task"] and first["handle"] == queued["handle"] == 195
    assert first["counter"] == during["counter"] + 1 and first["operation"] == 152
    assert second["counter"] == first["counter"] + 1000 == after["counter"]
    assert second["now"] == after["high_res"] and first["now"] >= first["deadline"]
    resumed = rows[rows.index(release) + 1]
    assert resumed["event"] == "partition resumed with verified initial mapping"
    assert (resumed["task"], resumed["entry"]) == (release["task"], release["resume"])
    wait = only("native peer timer wait", task=release["task"], handle=196)
    assert wait["remaining_q32"] == 60 << 32
    sequence = (before, log, lookup, request, send, during, started, queued, first, second, reply, release, resumed, wait, after)
    positions = {id(row): index for index, row in enumerate(rows)}
    indices = [positions[id(r)] for r in sequence]
    assert indices == sorted(set(indices)), indices


def check_event_history(rows):
    """Associate receive operations with the task actually dispatched on each turn."""
    active = rows[0]["task"]
    workers = {r["name"]: r["child"] for r in rows if r["event"] == "provider activation request"}
    owner = workers["EventServiceTask"]
    callback = None
    receives = []
    callback_count = 0
    for index, row in enumerate(rows):
        kind = row["event"]
        if kind == "partition resumed with verified initial mapping":
            assert callback is None
            active = row["task"]
        if kind == "provider callback entry":
            assert active == owner == row["task"] and callback is None
            assert row["operation"] == 59 and row["handle"] == 180
            callback = row
        if kind == "provider callback return":
            assert active == owner == row["task"] and callback and callback["event"] == "provider callback entry"
            assert row["operation"] == 168 and row["pc"] == callback["resume"] and row["sp"] == callback["saved_sp"]
            callback = row
        if kind == "nested event reply":
            assert active == owner == row["task"]
            assert rows[index + 1]["event"] == "initial task supervisor reply"
            assert (rows[index + 1]["operation"], rows[index + 1]["handle"]) == (66, 110)
        if kind != "initial task supervisor reply" or row["partition"] != 25:
            continue
        handle, operation = row["handle"], row["operation"]
        if handle == 180 and operation == 64:
            assert active == owner and callback and callback["event"] == "provider callback return"
            assert row["status"] == 0
            callback = None
            callback_count += 1
        elif handle == 110 and operation in (59, 66):
            assert active == owner and row["status"] == 0
            if operation == 59:
                assert row["r3"] == 108
            receives.append(operation)
        elif handle == 107 and operation == 59:
            assert active == workers["tmon_service"]
    assert callback is None and callback_count == 7
    # One repost has no intervening observed 66. Counting requests cannot prove their current states.
    assert receives == [59, 66, 59, 66, 59, 66, 59, 59, 66, 59, 66, 59]


def check_tick(kernel):
    """Run the clock getter and one native tick, ending before deadline processing."""
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP
    from verify_processor_query import make_service_machine, UC_CPU_ARM_926

    cpu = make_service_machine(kernel, UC_CPU_ARM_926)
    cpu.mem_map(0x203B6000, 4096, 3)
    tick, output = 0x203B65B4, 0x10000
    # The fixture supplies the increment and fractional correction seen in the clock record.
    increment, residual = 0x418937, 0x4BC6A7EF
    for seconds, fraction, correction, mode in ((93, 0x3958106, 0x24DCDFAA, 0),
                                                 (93, 0xFFFF0000, 0xFFFFFFFF, 0),
                                                 (93, 0x3958106, 0, 1)):
        cpu.mem_write(0x203B6694, struct.pack("<I", mode))
        cpu.mem_write(tick + 0x5C, struct.pack("<4I", 1, seconds, fraction, correction))
        cpu.mem_write(tick + 0x78, struct.pack("<3I", 0, increment, residual))
        cpu.reg_write(UC_ARM_REG_SP, 0x11F00)
        cpu.reg_write(UC_ARM_REG_R0, tick)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        end = 0x11000 if mode else 0x200B6B34
        cpu.emu_start(0x200B6ADC, end, count=256)
        assert cpu.reg_read(UC_ARM_REG_PC) == end
        expected = (seconds << 32) + fraction
        if not mode:
            expected += increment + ((correction + residual) >> 32)
            correction = (correction + residual) & 0xFFFFFFFF
        assert cpu.mem_read(tick + 0x68, 4) == struct.pack("<I", correction)
        cpu.reg_write(UC_ARM_REG_SP, 0x11F00)
        cpu.reg_write(UC_ARM_REG_R0, tick)
        cpu.reg_write(UC_ARM_REG_R1, output)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(0x200B69AC, 0x11000, count=32)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 1
        assert struct.unpack("<2I", cpu.mem_read(output, 8)) == (expected >> 32, expected & 0xFFFFFFFF)
    print("Verified isolated standard clock reads, correction carry, seconds rollover and mode gate.")


class PendingRead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "evidence/lifecycle/health-provider-i2c.ndjson.gz"
        with gzip.open(path, "rt") as stream:
            cls.rows = [json.loads(line) for line in stream]
        with gzip.open(path.with_name("health-provider-tasks.ndjson.gz"), "rt") as stream:
            earlier = [json.loads(line) for line in stream]
        assert earlier[-1] == cls.rows[0]
        cls.history = earlier + cls.rows[1:]

    def test_receive_history_across_dispatches(self):
        check_event_history(self.history)
        for event in ("provider callback entry", "provider callback return", "nested event reply"):
            rows = self.history.copy()
            index = next(i for i, row in enumerate(rows) if row["event"] == event)
            frame = max(i for i in range(index) if rows[i]["event"] == "partition resumed with verified initial mapping")
            rows[frame] = rows[frame] | {"task": self.history[0]["task"]}
            with self.subTest(event=event), self.assertRaises(AssertionError):
                check_event_history(rows)

    def test_original(self):
        check_continuation(self.rows)

    def test_mismatched_links_and_clocks(self):
        for event, field in (
            ("I2C request at provider tick wait", "reverse"),
            ("pending EEPROM clocks", "tick_deadline"),
            ("pending EEPROM clocks", "high_res"),
            ("nested event delivery", "rx"),
            ("nested event delivery", "peer"),
            ("native iLOEvents send", "endpoint"),
            ("nested event reply", "log"),
            ("nested event reply", "value"),
            ("provider IdleTask queued before kernel idle", "priority"),
            ("idle clock delivery", "counter"),
            ("original log sender selected", "request"),
            ("original log sender selected", "resume"),
        ):
            rows = self.rows.copy()
            index = next(i for i, r in enumerate(rows) if r["event"] == event)
            rows[index] = rows[index] | {field: rows[index][field] ^ 16}
            with self.subTest(event=event, field=field), self.assertRaises(AssertionError):
                check_continuation(rows)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--kernel":
        from verify_processor_query import load_kernel
        check_tick(load_kernel(Path(sys.argv[2])))
        del sys.argv[1:3]
    unittest.main()
