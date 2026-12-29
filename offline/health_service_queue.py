"""Check native service queues without supplying allocations or writes."""

from dataclasses import dataclass

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3

from initial_task_services import page_descriptor
from provider_syslog import queue_region, referenced_queue_region
from retry_lookup import word
from startup_region import StartupRegion


@dataclass(frozen=True)
class Service:
    name: str
    task: int
    call: int
    args: tuple[int, int, int, int]
    view: int
    slots: int
    width: int
    header: int
    length: int


HEALTH = Service("HEALTH", 0x229DB000, 0x29448, (0x294C0, 0x28C28, 1092, 1100), 0xF000, 1, 2048, 16, 2080)
PECI = Service("PECI", 0x229D6000, 0x630EC, (0x63200, 0x627B8, 368, 300), 0xBF000, 4, 512, 28, 2092)
SYSINFO = Service("LIBSYSINFO_SRV", 0x2614F000, 0x16B6C, (0x16C38, 0x168F8, 16, 4936),
                  0xF000, 128, 16, 524, 2588)
PLATFORM = Service("platDefService", 0x229CF000, 0x29478, (0x294D0, 0x6C428, 100, 160), 0x1FA000, 16, 128, 76, 2140)
THRESHOLD = Service("USERDEF_TEMP_THRES_ALERT", 0x229C2000, 0x7600C, (0x760B8, 0x29188, 3, 3),
                    0x209000, 256, 4, 1036, 2076)


class HealthQueue:
    def __init__(self, cpu: Uc, guest: Uc, prefix: int, events: list[dict], service: Service) -> None:
        self.cpu = cpu
        self.prefix = prefix
        self.events = events
        self.service = service
        self.region: StartupRegion | None = None
        self.before: bytes | None = None
        self.finished = False
        self.stores: list[tuple[int, int, int]] = []
        for pc in (service.call, 0x1883B0C, 0x1883C48, 0x1883C4C):
            guest.hook_add(UC_HOOK_CODE, self.visit, begin=pc, end=pc)
        page = prefix + service.view
        guest.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=page, end=page + 4095)

    def before_map(self, source: int, view: int, low: int, high: int) -> StartupRegion:
        cpu, service = self.cpu, self.service
        assert self.region is None and word(cpu, 0x203B5B4C) == service.task
        capture = queue_region if service in (PLATFORM, THRESHOLD) else referenced_queue_region
        region = capture(cpu, service.task, self.prefix, source, view, self.events, low, high)
        assert region.owner == word(cpu, service.task + 0x78) and region.page == self.prefix + service.view
        assert word(cpu, region.source + 52) == word(cpu, region.destination + 48) == 0
        assert word(cpu, region.destination + 60) == 0
        self.events.append(dict(event="service queue view", task=service.task, namespace=region.owner,
                                source=source, handle=view, target=region.destination))
        self.region = region
        return region

    def visit(self, guest: Uc, pc: int, size: int, data: object) -> None:
        service = self.service
        assert word(self.cpu, 0x203B5B4C) == service.task and size == 4
        args = tuple(guest.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
        if pc == service.call:
            assert args == service.args
            descriptor = page_descriptor(self.cpu, self.prefix + (args[0] & ~4095))
            assert descriptor & 4095 == 0xAAE
            name = service.name.encode("ascii") + bytes(1)
            assert self.cpu.mem_read((descriptor & ~4095) + (args[0] & 4095), len(name)) == name
            self.events.append(dict(event="service constructor", task=service.task, name=service.name, pc=pc, args=args))
            return
        region = self.region
        assert region is not None
        region.verify_mapping(self.cpu)
        start = service.header
        end = start + service.length
        if pc == 0x1883B0C:
            assert args == (service.view, 4096, service.slots, service.width)
            self.events.append(dict(event="service queue bounds", task=service.task, pc=pc, args=args))
        elif pc == 0x1883C48:
            assert args[:2] == (service.view + start, service.length) and self.before is None
            self.before = bytes(self.cpu.mem_read(region.physical, 4096))
        else:
            assert self.before is not None and not self.finished
            assert self.stores == [(offset, 4, 0) for offset in range(start, end, 4)]
            expected = self.before[:start] + bytes(service.length) + self.before[end:]
            assert self.cpu.mem_read(region.physical, 4096) == guest.mem_read(region.page, 4096) == expected
            self.finished = True
            self.events.append(dict(event="service queue cleared", task=service.task, pc=pc,
                                    start=service.view + start, end=service.view + end,
                                    stores=len(self.stores), owner=region.owner, physical=region.physical))

    def store(self, guest: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
        if not self.finished:
            assert self.before is not None
            self.stores.append((address - self.prefix - self.service.view, size, value))
