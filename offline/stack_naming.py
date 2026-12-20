"""Observe STACKVAS naming in place and compare a fork with isolated stock replies."""

import hashlib
import json
import os
import struct
import sys
import threading

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R11, UC_ARM_REG_SP,
)

from health_route import stack_words
from platform_rpc import ARGUMENTS, RECORD, run_handler
from retry_lookup import local_slot, word
from runtime_lookup import NETWORK_CONFIGURATION, ROOT_DEVICE_DRIVERS


def digest(data):
    return hashlib.sha256(data).hexdigest()


def configuration_driver(kernel, task, handle):
    """Resolve the live guest reference to the root-owned IODNETCFG device."""
    namespace = word(kernel, task + 0x78)
    ref = local_slot(kernel, namespace, handle)
    assert word(kernel, ref) == handle << 6 | 1 and word(kernel, ref + 16) == namespace
    target = word(kernel, ref + 32)
    assert word(kernel, target) & 63 == 8
    assert word(kernel, target + 16) == word(kernel, 0x203B5670)
    driver = word(kernel, target + 28)
    assert driver == ROOT_DEVICE_DRIVERS[NETWORK_CONFIGURATION]
    name, length = struct.unpack("<II", kernel.mem_read(driver + 64, 8))
    assert length == len(NETWORK_CONFIGURATION)
    assert kernel.mem_read(name, length + 1) == NETWORK_CONFIGURATION.encode() + bytes(1)
    return dict(reference=ref, target=target, driver=driver)


def check_request(request, lr):
    """Constrain the handler to the two observed reads, excluding unused stack padding."""
    assert len(request) == 268
    command, offset = struct.unpack_from("<II", request)
    if lr == 0x1EEFC:
        assert command == 29 and request[11] == 31
    else:
        assert lr == 0x1ED48 and command == 1 and offset == 0 and request[264] == 122
    return command


def isolated_reply(server, request, lr):
    command = check_request(request, lr)
    banks = [(RECORD, 4096), (0x1000, 32768)]
    snapshots = [server.mem_read(addr, size) for addr, size in banks]
    reply = run_handler(server, 0x13178, request, 268)
    assert snapshots == [server.mem_read(addr, size) for addr, size in banks]
    return command, reply


def fork_comparison(kernel, parent, platform, start):
    """Keep the control in the parent. The child owns all exploratory changes."""
    assert threading.active_count() == 1 and platform.released
    sys.stdout.flush()
    pid = os.fork()
    if not pid:
        return NetworkNaming(kernel, parent, platform.server, start)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    return NetworkNaming(kernel, parent, None, start)


class NetworkNaming:
    def __init__(self, kernel, parent, server, start):
        self.parent = parent
        self.start = start
        self.server = server
        self.rows = []
        self.record = None
        self.calls = []
        self.references = {}
        self.defaults = bytes(kernel.mem_read(0x200F1BC4, 608))
        self.bank_before = None

    def finish(self, events):
        case = "isolated" if self.server is not None else "control"
        report = dict(case=case, start=self.start, observations=self.rows)
        if self.server is not None:
            report["events"] = events[self.start:]
        print("STACK_NAMING", json.dumps(report), flush=True)
        if self.server is not None:
            os._exit(0)

    def lookup(self, kernel, guest, prefix):
        frames = stack_words(kernel, self.parent, prefix, guest.reg_read(UC_ARM_REG_R11))
        self.rows.append(dict(event="directory call frames", prefix=prefix,
                              returns=[lr for _, _, lr, _ in frames]))

    def bind(self, kernel, guest, prefix, task):
        if task != self.parent:
            return
        lo, hi = (word(kernel, task + offset) for offset in (0x1EC, 0x1F0))

        def stack(local, length):
            assert lo <= local <= hi - length
            return bytes(guest.mem_read(prefix + local, length))

        def observe(cpu, pc, size, data):
            sp = cpu.reg_read(UC_ARM_REG_SP)
            lr = cpu.reg_read(UC_ARM_REG_LR)
            first, second, third, fourth = (cpu.reg_read(reg) for reg in ARGUMENTS)
            row = dict(pc=pc, task=task, prefix=prefix, sp=sp, lr=lr)
            if pc == 0x101A8:
                kind, address, count = struct.unpack("<3I", stack(fourth, 12))
                assert (kind, count) == (129, 608)
                binding = configuration_driver(kernel, task, first)
                self.bank_before = bytes(kernel.mem_read(0xD0008000, 4096))
                self.read_address = address
                self.rows.append(dict(event="configuration read request", handle=first,
                                      address=address, length=count, **binding, **row))
            elif pc == 0x101AC:
                assert first == 0
                self.raw = stack(self.read_address, 608)
            elif pc == 0x108EC:
                assert first == 0
                self.record = stack(sp + 176, 608)
                flags = [struct.unpack_from("<I", self.record, pos)[0] for pos in (16, 312)]
                self.rows.append(dict(event="configuration read return", status=first, flags=flags,
                                      sha256=digest(self.record), default_sha256=digest(self.defaults),
                                      raw_sha256=digest(self.raw) if self.bank_before is not None else None,
                                      **row))
            elif pc == 0x188223C and lr in (0x1EEFC, 0x1ED48):
                assert guest.mem_read(prefix + first, 11) == b"iLOService\0"
                assert third == word(guest, prefix + sp) == 268
                assert second == sp + 272 and fourth == sp + 4
                request = stack(second, third)
                command = check_request(request, lr)
                self.calls.append(command)
                assert self.calls in ([29], [29, 1])
                self.rows.append(dict(event="iLOService request", command=command,
                                      request=digest(request), **row))
                if self.server is not None:
                    _, reply = isolated_reply(self.server, request, lr)
                    stack(fourth, len(reply))
                    guest.mem_write(prefix + fourth, reply)
                    cpu.reg_write(UC_ARM_REG_R0, 0)
                    cpu.reg_write(UC_ARM_REG_PC, lr)
                    self.rows.append(dict(event="isolated iLOService reply", transport=0,
                                          command=command, reply=digest(reply),
                                          first_word=struct.unpack_from("<I", reply)[0], **row))
            elif pc == 0x10A1C:
                record = stack(first, 608)
                assert first == sp + 176 and self.record is not None
                changes = [i for i, pair in enumerate(zip(self.record, record)) if pair[0] != pair[1]]
                expected = bytearray(self.record)
                for base in (0, 296):
                    expected[base + 19] |= 128
                    name = record[base + 124:base + 174]
                    assert name[0] and name.endswith(bytes(1))
                    expected[base + 124:base + 174] = name
                assert record == expected and record[124:174] == record[420:470]
                self.rows.append(dict(event="network name record prepared", changed=changes,
                                      name=record[124:174].split(bytes(1))[0].decode("ascii"),
                                      sha256=digest(record), **row))
            elif pc == 0x104A8:
                bank = bytes(kernel.mem_read(0xD0008000, 4096))
                assert bank[:1024] == self.bank_before[:1024] and bank[2240:] == self.bank_before[2240:]
                self.rows.append(dict(event="simulated network storage return", status=first,
                                      before=digest(self.bank_before), after=digest(bank),
                                      copies=[digest(bank[i:i+608]) for i in (1024, 1632)], **row))
            elif pc in (0x12628, 0x12630):
                name, = struct.unpack("<I", stack(sp, 4))
                assert guest.mem_read(prefix + name, 15) == b"VascomMsgSvcNw\0"
                self.rows.append(dict(event="network worker constructor", entry=second, priority=first,
                                      stack_bytes=fourth, **row))
            else:
                self.rows.append(dict(event="network naming instruction", result=first, **row))

        for pc in (0x126A4, 0x125F8, 0x101A8, 0x101AC, 0x108EC, 0x10924, 0x188223C, 0x1EEFC,
                   0x1ED48, 0x10A1C, 0x104A8, 0x10A20, 0x125FC, 0x12628, 0x12630, 0x1263C):
            guest.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)

    def remember(self, row):
        if row["name"] != "NetworkService" or row["response_word"] != 0:
            return
        key = row["task"], row["handle"]
        assert self.server is not None and key not in self.references
        assert all(endpoint == row["target"] for endpoint in self.references.values())
        self.references[key] = row["target"]

    def pending(self, cpu, task, handle, request, tasks):
        """Check the sender and the full pending tree, including all earlier waiters."""
        from provider_clients import queued

        endpoint = self.references[task, handle]
        slot = local_slot(cpu, word(cpu, task + 0x78), handle)
        assert word(cpu, slot) == (handle << 6) | 1 and word(cpu, slot + 32) == endpoint
        server = word(cpu, endpoint + 16)
        assert word(cpu, endpoint) & 63 == word(cpu, server) & 63 == 2
        assert word(cpu, server + 16) == endpoint
        senders = queued(cpu, server, tasks)
        assert senders[request] == task
        assert set(senders.values()) <= {client for client, _ in self.references}
        return dict(event="network request queued", task=task, handle=handle, request=request,
                    endpoint=endpoint, server=server, senders=sorted(senders.values()))
