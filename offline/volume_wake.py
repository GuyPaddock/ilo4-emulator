"""Check event service ownership and HEALTH's released table on the populated schedule."""

from hashlib import sha256
import struct

from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from cold_startup_peers import peer_wait
from fan_volume import FanVolume
from platform_data import BASE
from provider_clients import owner, queued
from retry_lookup import local_slot, word
from root_timer import q32


def inspect_provider_timer(cpu: Uc, send: dict[str, int], tasks: dict[int, int]) -> dict:
    """Link the actual sleeping provider to the event waiting on its endpoint.

    Args:
        cpu: Kernel paused at the Idle exception return.
        send: Observed HEALTH queue submission with its bound worker.
        tasks: Active task to partition assignments.

    Returns:
        The provider frame, timer slot and remaining interval in Q32 seconds.
    """
    worker, task = send["worker"], send["task"]
    assert (tasks[worker], tasks[task]) == (25, 8)
    assert queued(cpu, send["server"], tasks) == {send["request"]: task}
    namespace = word(cpu, worker + 0x78)
    timer = local_slot(cpu, namespace, 167)
    request = word(cpu, worker + 0x124)
    assert request and word(cpu, timer + 12) == request and owner(cpu, request) == worker
    assert word(cpu, request + 60) & ~3 == timer + 12
    wait = peer_wait(cpu, worker, 167, timer)
    assert wait["remaining_q32"] == 429496
    frame = list(struct.unpack("<2I", cpu.mem_read(worker + 24, 8)))
    return dict(event="iLOEvents timer at HEALTH submission", task=worker, handle=167,
                timer=timer, request=request, frame=frame, remaining_q32=wait["remaining_q32"],
                now=q32(cpu, 0x200EF3DC), deadline=q32(cpu, timer + 32), counter=word(cpu, 0xC0000098))


def observe_index(cpu: Uc, volume: FanVolume, events: list[dict], stage: str) -> None:
    """Sample the same physical pages used during reload.

    Args:
        cpu: Persistent kernel with physical DRAM backing.
        volume: Occupied reload observer owning the page translations.
        events: Schedule receiving a table digest and the indexed register numbers.
        stage: Scheduler boundary associated with this sample.
    """
    assert volume.released
    volume.check_locks(cpu, False)
    table = b"".join(cpu.mem_read(volume.pages[BASE + offset], 4096) for offset in range(0, 16384, 4096))
    first, count = struct.unpack_from("<HH", table, 0x1F4E)
    offsets = list(struct.unpack_from("<7I", table, first * 4))
    assert all(0 < pos <= len(table) - 128 and table[pos] == 3 for pos in offsets)
    events.append(dict(event="HEALTH released index sample", task=volume.health, stage=stage, first=first,
                       count=count, offsets=offsets, registers=[table[pos + 54] for pos in offsets],
                       table=sha256(table).hexdigest(), counter=word(cpu, 0xC0000098)))


def observe_wake(cpu: Uc, wait: dict, selected: int, events: list[dict]) -> None:
    """Check a provider resumption against its saved timer frame and task record.

    Args:
        cpu: Kernel after exception return, before executing the next task.
        wait: Timer and saved registers observed at the outstanding HEALTH send.
        selected: Task actually selected by the native scheduler.
        events: Chronological replay observations.
    """
    task, timer = wait["task"], wait["timer"]
    assert selected == task and local_slot(cpu, word(cpu, task + 0x78), wait["handle"]) == timer
    assert q32(cpu, timer + 32) == wait["deadline"] <= q32(cpu, 0x200EF3DC)
    assert word(cpu, task + 0x158) == 0 and word(cpu, timer + 12) != wait["request"]
    frame = list(struct.unpack("<2I", cpu.mem_read(task + 24, 8)))
    assert frame == wait["frame"]
    assert frame == [cpu.reg_read(UC_ARM_REG_SP), cpu.reg_read(UC_ARM_REG_PC)]
    events.append(dict(event="iLOEvents provider resumed", task=task, timer=timer, frame=frame,
                       counter=word(cpu, 0xC0000098), now=q32(cpu, 0x200EF3DC), status=cpu.reg_read(UC_ARM_REG_R0)))


def platform_record(cpu: Uc, pages: dict[int, int], message: bytes) -> dict:
    """Match a copied BLACKBOX payload against the live released HEALTH table.

    Args:
        cpu: Kernel paused after copying the logger's request.
        pages: Physical backing of the original four HEALTH pages.
        message: Transferred bytes including the 68-byte envelope.

    Returns:
        Only structural fields and the matching table offset, without payloads.
    """
    assert len(message) == 4164
    length, _, tag = struct.unpack_from("<3I", message, 16)
    index = struct.unpack_from("<I", message, 48)[0]
    table = b"".join(cpu.mem_read(pages[BASE + off], 4096) for off in range(0, 16384, 4096))
    offsets = struct.unpack_from("<30I", table)
    records = [pos for pos in offsets if table[pos] + 10 == tag]
    assert index < len(records)
    pos = records[index]
    assert 0 < length == table[pos + 1] * 16 and pos + length <= len(table)
    assert message[68:68 + length] == table[pos:pos + length]
    return dict(offset=pos, kind=table[pos], index=index, size=length)
