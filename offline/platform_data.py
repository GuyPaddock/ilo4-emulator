"""Exploratory read-only inputs for the cold HEALTH reload. No backing device."""

import hashlib
import json
import os
import struct
import sys

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from platform_rpc import ARGUMENTS, PlatformRpc
from retry_lookup import local_slot, word
from root_timer import q32

WINDOW = range(0x800000, 0x1000000, 0x10000)
BASE = 0x18f000
TIMER_WAIT = "native peer timer wait"


def start_reload(image, health, asm_sram, events):
    """Use the same checkpoint as the flag sweep with a preinitialized zero-flag record."""
    sys.stdout.flush()
    for mode in ("wait", "retry"):
        pid = os.fork()
        if not pid:
            break
        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == 0, (mode, status)
    else:
        mode = "empty"
    rpc = ReloadRpc(image, health, "asm", len(events))
    rpc.bind_asm(bytes(asm_sram))
    rpc.configure(mode)
    return rpc


class ReloadRpc(PlatformRpc):
    def configure(self, mode):
        self.mode = mode
        self.deadline = 0
        self.queries = 0
        self.response = None
        self.scans = 0
        self.index = 0
        self.retried = False
        self.host_request = False
        self.writes = hashlib.sha256()
        self.stores = 0
        self.pages = {}
        self.released = False

    def submitted(self, kernel, tx, prefix, pages, packet):
        """Keep the sender's stack translation across application prefix reassignment."""
        local = word(kernel, tx + 36)
        assert word(kernel, self.health + 0x1ec) <= local <= word(kernel, self.health + 0x1f0) - 16
        self.reply_pte = pages[prefix + (local & ~4095)]
        self.reply_local = local
        self.submit_prefix = prefix
        self.queries += 1
        assert struct.unpack_from("<I", packet)[0] == (1 if self.queries == 1 else 2)
        self.scans = 0

    def reply_page(self, kernel, rx, address, pte):
        assert word(kernel, rx + 36) == self.reply_local
        assert (address & 0x1ffffff) == self.reply_local and pte == self.reply_pte
        assert pte & 4095 == 0xffe
        return address & ~0x1ffffff

    def observe_reply(self, kernel, physical, pointer, length, events):
        assert length == 152 and physical == (self.reply_pte & ~4095)
        assert pointer // 4096 == self.reply_local // 4096 and pointer % 4096 + length <= 4096
        if self.queries > 1:
            assert self.index == self.deadline == 0 and self.scans == 3
            payload = bytes(kernel.mem_read(physical + pointer % 4096, length))
            self.response = payload
            events.append(dict(event="UEFI lookup response", query=self.queries, physical=physical,
                               status=struct.unpack_from("<I", payload)[0], digest=hashlib.sha256(payload).hexdigest()))

    def read_header(self, request, events):
        """Accept only the observed client read format, in its native scan order."""
        assert len(request) == 276 and request[9:12] == b"\x01\x0b\x01"
        assert request[272:274] == b"\xee\0"
        address, length = struct.unpack_from("<II", request)
        assert self.index < len(WINDOW) and (address, length) == (WINDOW[self.index], 64)
        status = int(self.mode == "retry" and self.index == 0 and not self.retried)
        events.append(dict(event="modeled UEFI header read", query=self.queries, scan=self.scans,
                           address=address, length=length, status=status))
        if status:
            self.retried = True
        else:
            self.index += 1
        return bytes([status]) + b"\xff" * length

    def bind(self, guest, prefix, task, events, image, kernel):
        super().bind(guest, prefix, task, events, image)

        def service(cpu, pc, size, data):
            name, source, length, dest = (cpu.reg_read(r) for r in ARGUMENTS)
            sp = cpu.reg_read(UC_ARM_REG_SP)
            lr = cpu.reg_read(UC_ARM_REG_LR)
            if task != self.health and name == 0x22248:
                self.check_locks(kernel, True)
                assert cpu.mem_read(prefix + name, 11) == b"SpiService\0" and lr == 0x21f04
                assert length == 276 and word(cpu, prefix + sp) == 1032
                payload = self.read_header(cpu.mem_read(prefix + source, length), events)
                # Only supply the status byte and 64 bytes consumed by this caller.
                cpu.mem_write(prefix + dest + 4, payload)
                cpu.reg_write(UC_ARM_REG_R0, 0)
                cpu.reg_write(UC_ARM_REG_PC, lr)
            elif task == self.health and name == 0x79784:
                assert cpu.mem_read(prefix + name, 12) == b"hostService\0" and lr == 0x79a90
                assert length == 4360 and word(cpu, prefix + sp) == 4364
                assert word(cpu, prefix + source) == 9 and cpu.mem_read(prefix + source + 4, 7) == b"CQSBKT\0"
                assert word(cpu, prefix + dest + 4) == 1 and not self.host_request
                self.check_locks(kernel, True)
                self.host_request = True
                events.append(dict(event="HEALTH host request", command=9, key="CQSBKT", initial_status=1,
                                   transport=None if self.mode == "wait" else 12))
                if self.mode != "wait":
                    # Explicitly failed transport. Preserve the guest's own response buffer.
                    cpu.reg_write(UC_ARM_REG_R0, 12)
                    cpu.reg_write(UC_ARM_REG_PC, lr)

        guest.hook_add(UC_HOOK_CODE, service, begin=0x188223c, end=0x188223c)
        if task != self.health:
            def scanned(cpu, pc, size, data):
                assert self.index == len(WINDOW)
                sp = cpu.reg_read(UC_ARM_REG_SP)
                retry, delay = struct.unpack("<II", cpu.mem_read(prefix + sp + 64, 8))
                events.append(dict(event="UEFI scan before sleep", query=self.queries, scan=self.scans,
                                   result=cpu.reg_read(UC_ARM_REG_R0), retries=retry, delay=delay))
                self.scans += 1
                self.index = 0

            guest.hook_add(UC_HOOK_CODE, scanned, begin=0x10e18, end=0x10e18)
            return

        def mark(cpu, pc, size, data):
            if pc == 0x99ff8:
                reply = cpu.reg_read(UC_ARM_REG_SP) + 12
                assert cpu.mem_read(prefix + reply, 152) == self.response
                events.append(dict(event="HEALTH received UEFI data", query=self.queries,
                                   sender_prefix=self.submit_prefix, resumed_prefix=prefix,
                                   status=word(cpu, prefix + reply)))
            elif pc == 0x69658:
                self.check_locks(kernel, True)
                events.append(dict(event="HEALTH platform load return", result=cpu.reg_read(UC_ARM_REG_R0)))
            elif pc == 0x699c8:
                self.check_locks(kernel, False)
                assert self.host_request and set(self.pages) == {BASE, BASE + 4096, BASE + 8192}
                table = bytes(cpu.mem_read(prefix + BASE, 12288))
                assert all(kernel.mem_read(pa, 4096) == table[va - BASE:va - BASE + 4096]
                           for va, pa in self.pages.items())
                assert table == bytes(0x1f40) + b"\x01" + bytes(len(table) - 0x1f41)
                self.released = True
                events.append(dict(event="HEALTH reload locks released", handles=self.locks, stores=self.stores,
                                   writes=self.writes.hexdigest(), table=hashlib.sha256(table).hexdigest(),
                                   nonzero=sum(bool(b) for b in table), descriptor=word(cpu, prefix + BASE + 0x1f50)))
            elif pc == 0x699cc:
                assert self.released
                events.append(dict(event="HEALTH event call", code=cpu.reg_read(UC_ARM_REG_R0)))

        for site in (0x99ff8, 0x69658, 0x699c8, 0x699cc):
            guest.hook_add(UC_HOOK_CODE, mark, begin=site, end=site)

    def map_platform(self, kernel, guest, prefix, address, physical, size, events):
        local = address - prefix
        pc = guest.reg_read(UC_ARM_REG_PC)
        expected = {0x9e080: (0x190f50, 2), 0x9e734: (0x190f84, 2),
                    0x688c0: (0x18f001, 1), 0x68514: (0x191000, 1)}
        assert (local, size) == expected[pc]
        self.check_locks(kernel, True)
        page = local & ~4095
        value = int.from_bytes(kernel.mem_read(physical + local % 4096, size), "little")
        events.append(dict(event="HEALTH locked platform read", task=self.health, local=local,
                           physical=physical, value=value))
        if pc == 0x9e080:
            self.first_page = physical
            return 1
        assert physical == self.first_page + page - 0x190000 and page not in self.pages
        self.pages[page] = physical

        def store(cpu, access, addr, width, value, data):
            assert not self.released and page <= addr - prefix <= page + 4096 - width
            self.check_locks(kernel, True)
            self.writes.update(struct.pack("<IIIQ", cpu.reg_read(UC_ARM_REG_PC), addr - prefix, width, value))
            self.stores += 1

        guest.hook_add(UC_HOOK_MEM_WRITE, store, begin=prefix + page, end=prefix + page + 4095)
        return 3

    def after_turn(self, kernel, turn, events, task, partition, seen):
        if partition == 8 and turn[-1].get("name") == "uefi_api":
            # Retain the original ResourceManager binding before matching any UEFI transfers.
            assert turn[-1]["response_word"] == 0 and task == self.health and self.uefi_handle is None
            self.uefi_handle = turn[-1]["handle"]
        if partition == 46 and turn[-1]["event"] == TIMER_WAIT:
            timer = local_slot(kernel, word(kernel, task + 0x78), turn[-1]["handle"])
            assert not self.deadline
            self.deadline = q32(kernel, timer + 32)
            assert self.deadline - q32(kernel, 0x200ef3dc) == turn[-1]["remaining_q32"]
            seen.clear()
        if task != self.health or not self.host_request:
            return False
        if not any(r["event"] == "native task switch" and (r["handle"], r["operation"]) == (66, 153)
                   for r in turn):
            return False
        self.check_locks(kernel, not self.released)
        assert self.released == (self.mode != "wait")
        events.append(dict(event="exploratory reload checkpoint", mode=self.mode, task=task,
                           released=self.released, counter=word(kernel, 0xc0000098)))
        if self.mode == "empty":
            return True
        print("RELOAD_CASE", json.dumps(events[self.start:]), flush=True)
        os._exit(0)
