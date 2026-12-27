"""Observe the discovery service constructor, queue bounds and complete clear."""

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3

from initial_task_services import page_descriptor
from retry_lookup import word

TASK = 0x25093000
VIEW = 0x6000
START = 0x640C
END = 0x6C28


class DiscoveryFill:
    def __init__(self, cpu, guest, prefix, events):
        self.cpu = cpu
        self.prefix = prefix
        self.events = events
        self.region = None
        self.stores = []
        self.before = None
        self.finished = False
        for pc in (0x1216C, 0x1883B0C, 0x1883C48, 0x1883C4C):
            guest.hook_add(UC_HOOK_CODE, self.visit, begin=pc, end=pc)
        guest.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=prefix + VIEW, end=prefix + VIEW + 4095)

    def attach(self, region):
        assert self.region is None and region.owner == word(self.cpu, TASK + 0x78)
        assert region.page == self.prefix + VIEW
        assert word(self.cpu, region.source + 52) == word(self.cpu, region.destination + 48) == 0
        assert word(self.cpu, region.destination + 60) == 0
        self.region = region

    def visit(self, guest, pc, size, data):
        assert word(self.cpu, 0x203B5B4C) == TASK and size == 4
        args = [guest.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
        if pc == 0x1216C:
            assert args == [0x2F850, 0x120D8, 4, 196]
            pte = page_descriptor(self.cpu, self.prefix + 0x2F000)
            assert pte & 4095 in (0xFFE, 0xAAE)
            assert self.cpu.mem_read((pte & ~4095) + 0x850, 15) == b"discovery_svcs\0"
            self.events.append(dict(event="discovery service constructor", task=TASK, pc=pc, args=args))
            return
        region = self.region
        region.verify_mapping(self.cpu)
        assert page_descriptor(self.cpu, region.page) == region.physical | 0xFF2
        if pc == 0x1883B0C:
            assert args == [VIEW, 4096, 256, 4]
            self.events.append(dict(event="discovery queue bounds", task=TASK, pc=pc, args=args))
        elif pc == 0x1883C48:
            assert args[:2] == [START, END - START] and self.before is None
            self.before = bytes(self.cpu.mem_read(region.physical, 4096))
        else:
            assert self.before is not None and not self.finished
            assert self.stores == [(address, 4, 0) for address in range(START, END, 4)], (len(self.stores), self.stores[:2])
            expected = self.before[:START - VIEW] + bytes(END - START) + self.before[END - VIEW:]
            assert self.cpu.mem_read(region.physical, 4096) == guest.mem_read(region.page, 4096) == expected
            self.finished = True
            self.events.append(dict(event="discovery queue cleared", task=TASK, pc=pc, start=START, end=END,
                                    stores=len(self.stores), owner=region.owner, physical=region.physical))

    def store(self, guest, access, address, size, value, data):
        if not self.finished:
            assert self.before is not None
            self.stores.append((address - self.prefix, size, value))
