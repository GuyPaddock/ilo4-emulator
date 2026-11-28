"""Follow the stock network boot modules through TCP/IP service registration."""

import struct
from dataclasses import dataclass, field

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R12, UC_ARM_REG_SP

from check_root_boot import check_root_handoff
from retry_lookup import local_slot, word
from root_timer import deliver_clock_interrupt
from runtime_lookup import CLIENT_SERVICE


# Idle and publication are the two permitted stopping points during the root replay.
IDLE = 0x200b72fc
PUBLISH_RETURN = 0x20071778
SIDEBAND_NIC_UNRESPONSIVE = 0x2002e718
COUNTER = 0xc0000098


@dataclass
class BoardCounter:
    """Supply deterministic counter samples at the native counter load.

    Attributes:
        is_delivering_interrupt: Hold the requested counter value during a callback.
    """

    is_delivering_interrupt: bool = False

    def advance(self, cpu: Uc, pc: int, size: int, data: object) -> None:
        """Advance 100 microseconds for an ordinary stock counter read."""
        if not self.is_delivering_interrupt:
            value, = struct.unpack("<Q", cpu.mem_read(COUNTER, 8))
            cpu.mem_write(COUNTER, struct.pack("<Q", value + 100))

    def deliver(self, cpu: Uc, counter: int) -> None:
        """Run the stock callback with the specified timestamp held stable."""
        self.is_delivering_interrupt = True
        try:
            deliver_clock_interrupt(cpu, counter)
        finally:
            self.is_delivering_interrupt = False


def q32(cpu: Uc, address: int) -> int:
    """Read the native seconds and fraction at a clock or timer record."""
    seconds, fraction = struct.unpack("<II", cpu.mem_read(address, 8))
    return seconds << 32 | fraction


def dispatch_timer(cpu: Uc, idle: int, counter: BoardCounter) -> int:
    """Deliver the first representable counter tick at the stock timer deadline.

    Args:
        cpu: Root boot machine at the Idle task entry.
        idle: Address of the native Idle task.
        counter: Model for ordinary samples and interrupt delivery.

    Returns:
        Counter value in microseconds at which native deferred work was queued.
    """
    assert word(cpu, 0x203b5b4c) == idle and word(cpu, 0x203b5b54) == 0
    assert cpu.reg_read(UC_ARM_REG_PC) == IDLE and word(cpu, 0x200ef3c0) == 0x200ef3c8
    now, = struct.unpack("<Q", cpu.mem_read(COUNTER, 8))
    counter.deliver(cpu, now)
    deadline = q32(cpu, 0x200ef3c8)
    interval_q32 = deadline - q32(cpu, 0x200ef3dc)
    assert interval_q32 > 0 and word(cpu, 0x203b5b54) == 0
    estimate = now + ((interval_q32 * 1000000 + (1 << 32) - 1) >> 32)
    # Converting the difference between two Q32 values can miss the native tick by one count.
    before = max(now, estimate - 2)
    counter.deliver(cpu, before)
    assert q32(cpu, 0x200ef3dc) < deadline and word(cpu, 0x203b5b54) == 0
    for tick in range(before + 1, estimate + 2):
        counter.deliver(cpu, tick)
        queued = word(cpu, 0x203b5b54)
        assert word(cpu, 0x203b5b4c) == idle
        if queued:
            assert queued == 0x200ef360 and q32(cpu, 0x200ef3dc) >= deadline
            return tick
        assert q32(cpu, 0x200ef3dc) < deadline
    raise AssertionError("Native deadline fell outside the clock conversion bracket")


@dataclass
class NetworkServiceTrace:
    """Observe UMAC results, the TCP/IP prerequisite and service registration.

    Attributes:
        events: Native milestones in call order.
        dispatch_counts: Indirect MAC calls counted by record and callback address.
        server_task: Task that owns the InetServer entry and registration call.
        queue: Native publication argument retained for checking the directory entry.
    """

    events: list[dict[str, int | str]] = field(default_factory=list)
    dispatch_counts: dict[tuple[int, int], int] = field(default_factory=dict)
    server_task: int = 0
    queue: int = 0

    def observe(self, cpu: Uc, pc: int, size: int, event: str) -> None:
        """Record callback destinations, return values and owner at the native call sites."""
        result = cpu.reg_read(UC_ARM_REG_R0)
        if pc == 0x20011f18:
            key = (result, cpu.reg_read(UC_ARM_REG_R12))
            self.dispatch_counts[key] = self.dispatch_counts.get(key, 0) + 1
            return
        task = word(cpu, 0x203b5b4c)
        entry: dict[str, int | str] = dict(event=event, pc=pc, task=task, r0=result)
        if pc == SIDEBAND_NIC_UNRESPONSIVE:
            message = b"%s%d: sideband NIC unresponsive; check firmware version of the sideband NIC\n\0"
            address = cpu.reg_read(UC_ARM_REG_R1)
            assert bytes(cpu.mem_read(address, len(message))) == message
            entry["channel"] = cpu.reg_read(UC_ARM_REG_R3)
            entry["counter"], = struct.unpack("<Q", cpu.mem_read(COUNTER, 8))
        elif pc == 0x20044fc4:
            assert not self.server_task and word(cpu, task + 0x90) == 200
            assert bytes(cpu.mem_read(word(cpu, task + 0xc4), word(cpu, task + 0xc8))) == b"InetServer"
            self.server_task = task
        elif pc == 0x20071774:
            assert task == self.server_task and not self.queue
            name = cpu.reg_read(UC_ARM_REG_R1)
            assert bytes(cpu.mem_read(name, len(CLIENT_SERVICE) + 1)) == CLIENT_SERVICE.encode("ascii") + b"\0"
            entry["name"] = CLIENT_SERVICE
            self.queue = result
        elif pc == PUBLISH_RETURN:
            assert task == self.server_task and self.queue and result == 0
        self.events.append(entry)

    def verify_directory(self, cpu: Uc) -> dict[str, int | str]:
        """Check the native registration entry and the bucket that points to it."""
        base = word(cpu, 0x20009c00)
        directory = bytes(cpu.mem_read(base, 1024 * 100))
        name = CLIENT_SERVICE.encode("ascii") + b"\0"
        offset = directory.index(name)
        index, alignment = divmod(offset, 100)
        assert not alignment and directory.count(name) == 1
        buckets = struct.unpack("<128H", cpu.mem_read(word(cpu, 0x2000955c), 256))
        bucket, = (number for number, head in enumerate(buckets) if head == index)
        entry = base + offset
        registration = word(cpu, entry + 88)
        assert registration and word(cpu, registration) & 63 == 3
        return dict(event="published TCP/IP directory entry", name=CLIENT_SERVICE, bucket=bucket,
                    slot=index, entry=entry, registration=registration)


def check_kernel_network_service(cpu: Uc, namespace: int, counter: BoardCounter) -> NetworkServiceTrace:
    """Continue the EEPROM-only early boot on the same machine through publication.

    Args:
        cpu: Completed root construction with both MAC callback tables installed.
        namespace: Native root object table.
        counter: Board counter model already attached to the CPU.

    Returns:
        Registration evidence and the native task that owns the service.
    """
    first_task = 128 + word(cpu, 0x203b5b0c)
    initial = word(cpu, local_slot(cpu, namespace, first_task) + 16)
    idle = word(cpu, local_slot(cpu, namespace, first_task + 2) + 16)
    cpu.mem_map(0x1800000, 0x4000, 3)
    cpu.reg_write(UC_ARM_REG_SP, 0x1804000)
    cpu.emu_start(0x2009edac, 0x2009d6e0, count=100000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009d6e0 and word(cpu, 0x203b5b4c) == initial
    handoff = check_root_handoff(cpu, initial, idle, None, "manager-resume", None, has_boot_bss=True)
    assert handoff is not None
    witness = NetworkServiceTrace(events=handoff)
    hooks: list[int] = []
    for pc, name in ((0x2002f6a4, "IODNETCFG lookup returned"), (0x2002f720, "IODNETCFG read returned"),
                     (0x20011f18, "MAC callback"), (0x20030a74, "UMAC channel 0 returned"),
                     (SIDEBAND_NIC_UNRESPONSIVE, "native unresponsive sideband NIC diagnostic branch"),
                     (0x20030a88, "UMAC channel 1 returned"), (0x20044b74, "TCP/IP prerequisite returned"),
                     (0x20044fc4, "native InetServer entry"), (0x20071774, "TCP/IP registration requested"),
                     (PUBLISH_RETURN, "TCP/IP registration returned")):
        hooks.append(cpu.hook_add(UC_HOOK_CODE, witness.observe, name, begin=pc, end=pc))

    def stop(cpu: Uc, pc: int, size: int, data: object) -> None:
        """Stop at the native Idle context or completed publication."""
        cpu.emu_stop()

    for pc in (IDLE, PUBLISH_RETURN):
        hooks.append(cpu.hook_add(UC_HOOK_CODE, stop, begin=pc, end=pc))
    try:
        observed_name = CLIENT_SERVICE.encode("ascii") + b"\0"
        assert observed_name not in cpu.mem_read(word(cpu, 0x20009c00), 1024 * 100)
        cpu.emu_start(cpu.reg_read(UC_ARM_REG_PC), 0, count=4000000)
        assert cpu.reg_read(UC_ARM_REG_PC) == IDLE and word(cpu, initial + 0x158) == 21
        for _ in range(64):
            due = dispatch_timer(cpu, idle, counter)
            cpu.reg_write(UC_ARM_REG_R0, idle)
            witness.events.append(dict(event="modeled clock interrupt at native deadline", counter=due))
            cpu.emu_start(0x200b0a00, 0, count=4000000)
            assert cpu.reg_read(UC_ARM_REG_PC) in (IDLE, PUBLISH_RETURN) and word(cpu, 0x203b5b54) == 0
            if cpu.reg_read(UC_ARM_REG_PC) == PUBLISH_RETURN:
                break
    finally:
        for hook in hooks:
            cpu.hook_del(hook)
    assert cpu.reg_read(UC_ARM_REG_PC) == PUBLISH_RETURN
    assert witness.dispatch_counts == {(0x200c1884, 0x2002f028): 16, (0x200c2110, 0x200054dc): 16}
    for event in ("IODNETCFG lookup returned", "IODNETCFG read returned"):
        assert [row["r0"] for row in witness.events if row.get("event") == event] == [0, 0]
    sideband, = (index for index, row in enumerate(witness.events) if row.get("pc") == SIDEBAND_NIC_UNRESPONSIVE)
    assert witness.events[sideband]["task"] == initial and witness.events[sideband]["channel"] == 1
    assert witness.events[sideband - 1]["event"] == "modeled clock interrupt at native deadline"
    assert witness.events[sideband - 1]["counter"] == witness.events[sideband]["counter"]
    assert witness.events[sideband + 1]["event"] == "UMAC channel 1 returned"
    assert witness.events[sideband + 1]["r0"] == 0
    assert [row["r0"] for row in witness.events if row.get("event") == "TCP/IP prerequisite returned"] == [0]
    witness.events.extend(dict(event="native MAC callback dispatches", record=record, callback=callback, count=count)
                          for (record, callback), count in witness.dispatch_counts.items())
    witness.events.append(witness.verify_directory(cpu))
    return witness
