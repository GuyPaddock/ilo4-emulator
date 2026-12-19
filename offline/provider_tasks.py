"""Witness task startup between the svcsILO directory loop and service initialization."""

from dataclasses import dataclass
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP,
)


@dataclass(frozen=True)
class Launch:
    name: str
    entry: int
    priority: int
    stack: int
    callers: tuple[int, int]


MONITOR = Launch("TASK_MONITOR", 0x1E888, 190, 4096, (0x1F164, 0x1F16C))
SERVICE = Launch("tmon_service", 0x1EDD8, 127, 4096, (0x1F1DC, 0x1F1E4))
MESSAGING = Launch("VascomMsgSvcIlo", 0x136B0, 127, 4352, (0x137A8, 0x137B0))
CONSTRUCTORS = (0x17A54D8, 0x17A5C90)
CALLS = {0x110A8: 0x1D230, 0x110AC: 0x16F54, 0x110B0: 0x19AF8, 0x110B4: 0x13768}
REGISTERS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
STOP = "provider reached service call"


def constructor(cpu, prefix, pc, lr, task):
    """Check the live ABI at a constructor entry, before the callee executes."""
    priority, entry, argument, stack = (cpu.reg_read(reg) for reg in REGISTERS)
    expected, = (item for item in (MONITOR, SERVICE, MESSAGING) if entry == item.entry)
    assert lr == expected.callers[CONSTRUCTORS.index(pc)]
    assert (priority, argument, stack) == (expected.priority, 0, expected.stack)
    sp = cpu.reg_read(UC_ARM_REG_SP)
    name, output = struct.unpack("<II", cpu.mem_read(prefix + sp, 8))
    assert cpu.mem_read(prefix + name, len(expected.name) + 1) == expected.name.encode() + bytes(1)
    assert output == (0x66AF4 if expected == MONITOR else sp + 8)
    return dict(event="provider constructor arguments", task=task, pc=pc, lr=lr, sp=sp,
                name=expected.name, entry=entry, priority=priority, stack=stack, output=output)


def observe_provider(guest, prefix, task, events):
    """Record only observed calls. Leave register, memory and scheduling decisions to ARM."""

    def observe(machine, pc, size, data):
        lr = machine.reg_read(UC_ARM_REG_LR)
        sp = machine.reg_read(UC_ARM_REG_SP)
        if pc in CONSTRUCTORS:
            if lr not in MONITOR.callers + SERVICE.callers + MESSAGING.callers:
                return
            row = constructor(machine, prefix, pc, lr, task)
        elif pc in CALLS:
            row = dict(event="provider startup call returned", task=task, pc=pc, sp=sp)
        elif pc in CALLS.values():
            if CALLS.get(lr - 4) != pc:
                return
            assert events[-1]["event"] == "provider startup call returned"
            assert events[-1]["pc"] == lr - 4 and events[-1]["sp"] == sp
            row = dict(event="provider startup call entered",
                       task=task, pc=pc, lr=lr, sp=sp)
        elif pc == 0x1880BE4:
            if lr != 0x13744:
                return
            name, handler, priority, capacity = (machine.reg_read(reg) for reg in REGISTERS)
            assert machine.mem_read(prefix + name, 11) == b"iLOService\0"
            assert (handler, priority, capacity) == (0x13178, 127, 16384)
            assert struct.unpack("<III", machine.mem_read(prefix + sp, 12)) == (2, 268, 268)
            row = dict(event=STOP, task=task, pc=pc, lr=lr, sp=sp, name="iLOService",
                       handler=handler, priority=priority, stack=capacity)
        else:
            assert pc in (MONITOR.entry, SERVICE.entry, MESSAGING.entry)
            row = dict(event="provider child first instruction", task=task, pc=pc, sp=sp)
        events.append(row)
        print("PROVIDER_LIFECYCLE", row, flush=True)
        if row["event"] == STOP:
            machine.emu_stop()

    for pc in (*CONSTRUCTORS, *CALLS, *CALLS.values(), MONITOR.entry, SERVICE.entry, MESSAGING.entry, 0x1880BE4):
        guest.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)


def only(records, label):
    assert len(records) == 1, (label, len(records))
    return records[0]


def check_launch(rows, parent, launch):
    """Connect caller registers, the task object, its activation and any first dispatch."""
    arguments = only([r for r in rows if r["event"] == "provider constructor arguments"
                  and r["name"] == launch.name], "arguments")
    assert arguments["task"] == parent and arguments["lr"] == launch.callers[CONSTRUCTORS.index(arguments["pc"])]
    assert (arguments["entry"], arguments["priority"], arguments["stack"]) == (
        launch.entry, launch.priority, launch.stack)
    activation = only([r for r in rows if r["event"] == "provider activation request" and r["name"] == launch.name], "activation")
    child, handle = activation["child"], activation["handle"]
    assert child and handle and parent != child and activation["task"] == parent
    assert (activation["entry"], activation["priority"], activation["state"]) == (launch.entry, launch.priority, 4)
    assert activation["bottom"] <= activation["sp"] <= activation["top"]
    created = only([r for r in rows if r["event"] == "provider task operation completed" and r["child"] == child
                and r["operation"] == 24], "created")
    assert (created["task"], created["handle"], created["state"]) == (parent, handle, 4)
    assert rows.index(arguments) < rows.index(created) < rows.index(activation)
    subsequent = rows[rows.index(activation)+1:]
    completion = only([
        r for r in subsequent if r["event"] in ("native task switch", "provider task operation completed")
        and r["operation"] == 54 and r["handle"] == handle and r["task"] == parent], "completion")
    if completion["event"] == "native task switch":
        assert (completion["next_task"], completion["pc"], completion["sp"]) == (
            child, launch.entry, activation["sp"])
    else:
        assert (completion["child"], completion["state"]) == (child, 0)
    before_dispatch = subsequent[:subsequent.index(completion)]
    assert not any(r.get("task") == child and r["event"] != "cold startup peer scheduled" for r in before_dispatch)
    starts = [r for r in subsequent if r["event"] == "provider child first instruction" and r["task"] == child]
    if starts or completion["event"] == "native task switch":
        first = only(starts, "first dispatch")
        assert first["pc"] == launch.entry and first["sp"] == activation["sp"]
        switch = next((r for r in subsequent if r["event"] == "native task switch" and r["next_task"] == child), None)
        assert switch
        assert switch["pc"] == first["pc"] and switch["sp"] == first["sp"]
        assert subsequent.index(switch) < subsequent.index(first)
    return child


def check_lifecycle(rows):
    """Check the observed monitor setup relative to the original provider frame."""
    handoff = rows[0]
    parent = handoff["task"]
    assert handoff["pc"] == 0x1F10C and handoff["lr"] == 0x110A8
    writes = [(r["pc"], r["physical"], r["size"], r["value"]) for r in rows
              if r["event"] == "exploratory svcsILO board write" and r["task"] == parent]
    assert writes[:2] == [(0x1F124, 0xC0000090, 2, 30000), (0x1F130, 0xC0000096, 1, 1)]
    def matching(event, task=None):
        return [r for r in rows if r["event"] == event and (task is None or r.get("task") == task)]

    assert not matching(STOP)
    returned = matching("provider startup call returned", parent)
    entered = matching("provider startup call entered", parent)
    assert [r["pc"] for r in returned] == list(CALLS)
    assert [(r["pc"], r["lr"]) for r in entered] == [(target, pc + 4) for pc, target in CALLS.items()]
    assert all(r["sp"] == handoff["sp"] for r in returned + entered)
    activations = matching("provider activation request", parent)
    children = {r["name"]: r["child"] for r in activations}
    assert len(activations) == len(children) == len(set(children.values())) == 12
    assert len({r["handle"] for r in activations}) == 12
    runs = matching("partition resumed with verified initial mapping")
    for activation in activations:
        child = activation["child"]
        frames = [r for r in runs if r["task"] == child]
        if activation["name"] == "IdleTask":
            assert not frames and activation["priority"] == 1
        else:
            assert frames and frames[0]["entry"] == activation["entry"]
            assert rows.index(activation) < rows.index(frames[0])
    monitor = check_launch(rows, parent, MONITOR)
    service = check_launch(rows, parent, SERVICE)
    client = check_launch(rows, parent, MESSAGING)
    assert monitor != service != client
    timer = only(matching("native peer timer wait", monitor), "monitor wait")
    assert (timer["handle"], timer["remaining_q32"]) == (78, 30 << 32)
    assert only(matching("runtime resource lookup reply", monitor), "driver")["name"] == "IODKCFG"
    link = only(matching("native task list insertion above PJFS stack", parent), "task list")
    log = only([r for r in activations if r["name"] == "LogMsgSvcTask"], "log stack")
    diag = only([r for r in activations if r["name"] == "diag"], "diag stack")
    assert (link["client"], link["address"], link["after"]) == (log["child"], log["top"] + 304, diag["top"] + 300)
    assert only(matching("TM_SVC registration reply", service), "monitor service")["response_word"] == 0
    event_task = children["EventServiceTask"]
    assert only(matching("iLOEvents registration reply", event_task), "events")["response_word"] == 0
    event_client = only(matching("runtime resource lookup reply", children["ILOEVENTS BB Feeder"]), "events lookup")
    sends = matching("native iLOEvents send")
    assert len(sends) == 5 and all(r["endpoint"] == event_client["target"] for r in sends)
    assert [r["receiver"] for r in sends] == [event_task, 0, 0, 0, 0]
    callbacks = [r for r in rows if r["event"].startswith("provider callback ")]
    assert len(callbacks) == 10
    for entry, done in zip(callbacks[::2], callbacks[1::2]):
        assert entry["task"] == done["task"] == event_task
        assert (entry["operation"], entry["pc"], done["operation"]) == (59, 0x17A3F04, 168)
        assert (entry["resume"], entry["saved_sp"]) == (done["pc"], done["sp"])
        assert entry["saved_sp"] - entry["sp"] == 76
    assert len(matching("provider BLACKBOX delivery")) == 6
    replies = matching("runtime resource lookup reply", client)
    assert [(r["name"], r["response_word"]) for r in replies] == [("I2CService", 0), ("BB_VCOM_MSG_Q", 138)]
    tx = only(matching("native single-page service copy", client), "I2C transfer")
    worker = tx["worker"]
    assert tx["declared"] == tx["length"] == 1116 and (tx["advance"], tx["reply"]) == (32, 0)
    send = matching("native task switch", client)[-1]
    assert (send["handle"], send["operation"], send["state"]) == (replies[0]["handle"], 152, 21)
    assert [r["physical"] for r in matching("I2C service counter sample", worker)] == [0xC0000098, 0xC000009C] * 2
    assert len(matching("modeled I2C service byte read", worker)) == 20
    assert len(matching("discarded I2C service store", worker)) == 9
    waits = matching("native peer timer wait", worker)
    assert [(r["handle"], r["remaining_q32"]) for r in waits] == [(47, 4294)] * 3 + [(47, 1 << 32)]
    tick, pending = rows[-2:]
    assert tick["event"] == "provider standard tick wait" and tick["clock"] == 0x203B65B4
    assert pending["event"] == "I2C request at provider tick wait" and pending["retries"] == 196
    assert pending["state"] == pending["server_state"] == pending["health_state"] == 21
    assert pending["request"] == pending["reverse"] == tx["tx"] and pending["peer"] == tx["rx"]
    assert (pending["task"], pending["worker"]) == (client, worker)
    print("Verified 12 provider child activations, 11 child entries, five callbacks and the outstanding I2C request.")


def observe_task_link(guest, prefix, task, sends, events, word, translate):
    """Account for a stock list insertion above a suspended PJFS client's stack."""
    from dataclasses import replace
    from unicorn.arm_const import UC_ARM_REG_R5, UC_ARM_REG_R6

    def observe(machine, pc, size, data):
        previous = machine.reg_read(UC_ARM_REG_R0)
        entry = machine.reg_read(UC_ARM_REG_R5)
        root = machine.reg_read(UC_ARM_REG_R6)
        for index, client in enumerate(sends):
            if client.path != b"i:/vol0/logs\0" or previous // 4096 != client.descriptor // 4096:
                continue
            assert pc == 0x17A68D4 and word(client.task + 0x158) == 21
            assert word(client.task + 0x124) == client.request and task != client.task
            assert previous == word(client.task + 0x1F0) + 300
            base = previous & ~4095
            assert translate(prefix + base) == client.physical | 0xFFE
            before = struct.unpack_from("<I", client.page, previous % 4096 + 4)[0]
            assert before == root + 4 and entry != previous
            assert struct.unpack("<II", machine.mem_read(prefix + entry + 4, 8)) == (before, previous)
            assert struct.unpack("<I", machine.mem_read(prefix + root + 12, 4))[0] == entry
            expected = bytearray(client.page)
            struct.pack_into("<I", expected, previous % 4096 + 4, entry)
            assert machine.mem_read(prefix + base, 4096) == expected
            sends[index] = replace(client, page=bytes(expected))
            events.append(dict(event="native task list insertion above PJFS stack", task=task, client=client.task,
                               pc=pc - 4, address=previous + 4, before=before, after=entry))
            print("TASK_LINK", events[-1], flush=True)

    guest.hook_add(UC_HOOK_CODE, observe, begin=0x17A68D4, end=0x17A68D4)


def verify_queue(word, server, request, tasks):
    """Check the native pending tree, including each request's owner and backlink."""
    pending_nodes = [(word(server + 12) & ~63, server + 12)]
    visible = set()
    while pending_nodes:
        node, back = pending_nodes.pop()
        assert node and node not in visible and word(node + 40) == 127
        assert word(node + 60) & ~3 == back
        sender = (word(node + 32) << 9) & 0xFFFFFFFF
        assert tasks[sender] == 25 and word(sender + 0x124) == node
        visible.add(node)
        for offset in (52, 56):
            link = word(node + offset)
            if link:
                assert link & 63 == 52
                pending_nodes.append((link & ~63, node + 52))
    assert request in visible
    return len(visible)
