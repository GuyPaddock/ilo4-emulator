"""Opt-in, isolated stock handlers for HEALTH's synchronous platform requests."""

import json
import os
import struct
import sys

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
    UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_SP,
)

from check_provider_i2c import execute, mapping
from retry_lookup import local_slot, word

ARGUMENTS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
RECORD = 0x1000000
REQUEST, RESPONSE, COUNT = 0x1001000, 0x1002000, 0x1002800
LOCK_SLOTS = (0xc2eac, 0xc2e94, 0xc8a6c)


def run_handler(cpu, entry, request, length):
    """Use the isolated mapping's scratch pages and require a completed ARM return."""
    cpu.mem_write(REQUEST, request)
    cpu.mem_write(RESPONSE, b"\xa5" * length)
    cpu.mem_write(COUNT, bytes(4))
    for reg, value in zip(ARGUMENTS, (REQUEST, RESPONSE, COUNT, 0), strict=True):
        cpu.reg_write(reg, value)
    cpu.reg_write(UC_ARM_REG_SP, 0x1003ff0)
    cpu.reg_write(UC_ARM_REG_LR, 0x1004000)
    execute(cpu, entry, 0x1004000, 15000)
    assert word(cpu, COUNT) == length
    return bytes(cpu.mem_read(RESPONSE, length))


def branch_cases(image, health, asm_sram, events):
    """Fork sequential independent controls from the single-threaded replay, then continue the parent."""
    sys.stdout.flush()
    for case in (*range(256), "blank", "apm"):
        pid = os.fork()
        if not pid:
            return PlatformRpc(image, health, case, len(events))
        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == 0, (case, status)
    rpc = PlatformRpc(image, health, "asm", len(events))
    rpc.bind_asm(bytes(asm_sram))
    return rpc


class PlatformRpc:
    def __init__(self, image, health, case, start):
        self.health = health
        self.case = case
        self.start = start
        self.locks = ()
        self.server = mapping(image, 25)
        self.server.mem_write(0x69c58, struct.pack("<I", RECORD))
        if case != "blank":
            flags = case if isinstance(case, int) else 0
            payload = b"APM" + bytes([flags])
            self.server.mem_write(RECORD + 32, payload)
            checksum = -int.from_bytes(payload, "little") & 0xffffffff
            self.server.mem_write(RECORD + 4092, struct.pack("<I", checksum))
        self.pmci = None
        self.pending = None
        self.uefi_handle = None

    def bind_asm(self, raw):
        # Separate byte bank. Both outcomes of the feature-51 remap read zero here.
        assert len(raw) == 0x8000 and raw[5] == raw[80] == 0
        self.server.mem_map(0x1000, len(raw))
        self.server.mem_write(0x1000, raw)
        self.server.mem_write(0x69c54, struct.pack("<I", 0x1000))
        self.server.mem_write(0x69c74, struct.pack("<I", len(raw) - 1))
        self.server.mem_write(0x69c7c, b"\x01\x00")

    def query(self, image, request):
        if self.pmci is None:
            self.pmci = mapping(image, 49)
            # Synthetic uncontended mutex and local task identity for the stock table lookup.
            self.pmci.mem_write(0x8e844, struct.pack("<I", RECORD + 0x300))
            self.pmci.reg_write(UC_ARM_REG_R4, RECORD + 0x400)
            self.pmci.mem_write(RECORD + 0x4e4, struct.pack("<I", 0x52))
        assert len(request) == 3212 and struct.unpack_from("<II", request) == (4, 0)
        first, index, last, suffix = struct.unpack_from("<IIIH", request, 264)
        assert (first, last, suffix) == (0, 0, 0) and 1 <= index <= 16
        reply = run_handler(self.pmci, 0x16f18, request, 2024)
        assert self.pmci.mem_read(RECORD + 0x300, 8) == bytes(8)
        return index, reply

    def exchange(self, request, asm=False):
        assert len(request) == 268
        op, offset = struct.unpack_from("<II", request)
        if asm:
            assert self.case == "asm" and (op, offset) == (5, 80)
        else:
            assert op in (7, 8) and 32 <= offset <= 35
        reply = run_handler(self.server, 0x13178, request, 268)
        if op == 8:
            assert self.server.mem_read(RECORD + offset, 1)[0] == request[8]
            assert sum(struct.unpack("<1024I", self.server.mem_read(RECORD, 4096))) % 2**32 == 0
        return op, offset, reply

    def observe_locks(self, guest, prefix, kernel, task, events):
        def returned(cpu, pc, size, data):
            events.append(dict(event="HEALTH fan initializer reached", task=task, pc=pc,
                               result=cpu.reg_read(UC_ARM_REG_R0), flags=self.server.mem_read(RECORD + 35, 1)[0]))

        def allocated(cpu, pc, size, data):
            assert task == self.health and not self.locks
            self.locks = tuple(word(cpu, prefix + addr) for addr in LOCK_SLOTS)
            assert len(set(self.locks)) == 3
            self.check_locks(kernel, False)
            events.append(dict(event="HEALTH fan semaphores", pc=pc, task=task, handles=self.locks,
                               fan=self.locks[2], platform=word(cpu, prefix + 0xd63f4)))

        guest.hook_add(UC_HOOK_CODE, returned, begin=0x15580, end=0x15580)
        guest.hook_add(UC_HOOK_CODE, allocated, begin=0x64484, end=0x64484)

    def check_locks(self, kernel, held):
        assert len(self.locks) == 3
        for handle in self.locks:
            slot = local_slot(kernel, word(kernel, self.health + 0x78), handle)
            assert word(kernel, slot) == handle << 6 | 9
            assert (word(kernel, slot + 28), word(kernel, slot + 32)) == (
                (1, self.health) if held else (0, 0))

    def bind(self, guest, prefix, task, events, image):
        def service(cpu, pc, size, data):
            name, source, length, dest = (cpu.reg_read(r) for r in ARGUMENTS)
            sp = cpu.reg_read(UC_ARM_REG_SP)
            lr = cpu.reg_read(UC_ARM_REG_LR)
            if task == self.health and name == 0xa3a98:
                assert lr == 0xa3cec and cpu.mem_read(prefix + name, 20) == b"pmci_device_service\0"
                assert length == 3212 and word(cpu, prefix + sp) == 2024
                if isinstance(self.case, int):
                    return  # Let the real ResourceManager handle the control.
                index, reply = self.query(image, bytes(cpu.mem_read(prefix + source, length)))
                events.append(dict(event="exploratory PMCI lookup", task=task, index=index,
                                   status=struct.unpack_from("<I", reply, 2020)[0]))
            elif name == (0x7f930 if task == self.health else 0x19ad0):
                assert cpu.mem_read(prefix + name, 11) == b"iLOService\0"
                assert length == word(cpu, prefix + sp) == 268 and source == sp + 272 and dest == sp + 4
                request = bytes(cpu.mem_read(prefix + source, length))
                asm = task != self.health
                if asm:
                    assert lr == 0x19bbc and struct.unpack_from("<II", request) == (5, 80)
                    events.append(dict(event="UEFI platform dependency", task=task, command=5, offset=80))
                    if self.case != "asm":
                        return
                op, offset, reply = self.exchange(request, asm)
                assert lr == {5: 0x19bbc, 7: 0x7faa8, 8: 0x7faf0}[op]
                events.append(dict(event="exploratory platform call", task=task, lr=lr, command=op,
                                   offset=offset, byte=request[8] if op == 8 else reply[4]))
            else:
                return
            cpu.mem_write(prefix + dest, reply)
            cpu.reg_write(UC_ARM_REG_R0, 0)
            cpu.reg_write(UC_ARM_REG_PC, lr)

        guest.hook_add(UC_HOOK_CODE, service, begin=0x188223c, end=0x188223c)

    def checkpoint(self, kernel, events, partition):
        last = events[-1]
        if partition == 8 and last.get("name") == "uefi_api":
            assert last["response_word"] == 0 and last["task"] == self.health
            self.uefi_handle = last["handle"]
        if isinstance(self.case, int):
            if partition != 8 or last["event"] != "native peer timer wait":
                return False
            self.check_locks(kernel, False)
        else:
            if partition != 46:
                return False
            if self.case == "asm":
                if last.get("name") != "SpiService":
                    return False
            elif last["event"] != "native peer timer wait":
                return False
            self.check_locks(kernel, True)
            tx, rx = self.pending
            assert word(kernel, self.health + 0x124) == tx and word(kernel, self.health + 0x158) == 21
            assert word(kernel, tx + 40) == rx and word(kernel, rx + 40) == tx
        events.append(dict(event="exploratory fan checkpoint", case=self.case, task=self.health,
                           held=not isinstance(self.case, int), fan=self.locks[2]))
        if self.case == "asm":
            return True
        print("PLATFORM_CASE", json.dumps(events[self.start:]), flush=True)
        os._exit(0)
