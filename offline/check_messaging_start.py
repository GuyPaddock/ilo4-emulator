"""Run the svcsILO messaging entry on isolated ARM mappings with synthetic I/O."""

from pathlib import Path
import struct
import sys

from unicorn import UC_HOOK_CODE, UC_HOOK_INTR, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R3, UC_ARM_REG_R11, UC_ARM_REG_SP

from check_eeprom_frames import check_stack
from check_health_route import application
from check_power_service import arguments
from check_provider_i2c import check_payload, mapping
from provider_tasks import CONSTRUCTORS, MESSAGING

# Synthetic handles, disjoint from the scratch mapping and each other.
CACHE, CHILD, CLIENT, DIRECTORY = range(901, 905)
DESCRIPTORS = 0x1000100
REGISTRATION = b"reglink name=SVCSILO_CLNT_SEM\0"
SERVICE = 0x1880BE4
ALLOCATE = 0x17B85E8
LOGGERS = (0x450AC, 0x450E4, 0x45148, 0x452BC)


def words(cpu: Uc, address: int, count: int) -> tuple[int, ...]:
    return struct.unpack(f"<{count}I", cpu.mem_read(address, count * 4))


def store(cpu: Uc, address: int, value: int) -> None:
    cpu.mem_write(address, struct.pack("<I", value))


class Messaging:
    """Keep conditional service outcomes local to one isolated child context."""

    def __init__(self, image: bytes, selector: int, acknowledge: int | None = None):
        self.cpu = mapping(image, 25)
        self.top = self.cpu.reg_read(UC_ARM_REG_SP)
        self.cpu.reg_write(UC_ARM_REG_LR, 0x17A3EE4)
        self.selector = selector
        self.acknowledge = acknowledge
        self.reads = self.polls = 0
        self.delays = []
        self.locked = False
        self.stages = []
        self.operations = []
        self.allocated = False
        store(self.cpu, 0x17D81DC, selector)
        store(self.cpu, 0x17D8740, DIRECTORY)

    def supervisor(self, cpu: Uc, interrupt: int, data: object) -> None:
        """Execute the stock syscall wrappers and model only the observed SVC outcomes."""
        handle, op, site, arg = arguments(cpu)
        assert interrupt == 2
        self.operations.append((op, site))
        status = 0
        if op == 85:
            assert handle == arg == 1 and site in (0x17D2C, 0x136D8)
            cpu.reg_write(UC_ARM_REG_R3, CACHE if site == 0x17D2C else CLIENT)
        elif op in (153, 88):
            assert handle == CACHE and self.locked == (op == 88)
            self.locked = op == 153
        elif op == 54:
            assert handle == CHILD and site == 0x181C0
            self.stages.append("activate")
        else:
            assert (handle, op, site, arg) == (DIRECTORY, 152, 0x17A353C, DESCRIPTORS)
            record = words(cpu, arg, 12)
            assert record == (1, record[1], len(REGISTRATION), 0, 66, CLIENT, 0, 0, 128, 0, 0, 0)
            assert cpu.mem_read(record[1], len(REGISTRATION)) == REGISTRATION
            self.stages.append("reglink")
            # A synthetic nonzero transport status avoids granting a link.
            status = 138
        cpu.reg_write(UC_ARM_REG_R0, status)

    def transfer(self, cpu: Uc) -> None:
        name, source, length, reply = arguments(cpu)
        assert self.locked and cpu.mem_read(name, 11) == b"I2CService\0"
        assert length == 1116 and source == reply + 1032
        assert words(cpu, cpu.reg_read(UC_ARM_REG_SP), 1) == (1032,)
        packet = cpu.mem_read(source, length)
        if self.acknowledge and self.polls == self.acknowledge:
            # Stop before answering the first data request following a successful ACK.
            assert struct.unpack_from("<4I", packet, 4) == (2, 160, 0, 9)
            assert packet[20] == 0 and packet[21:29] == cpu.mem_read(0x625F8, 8)
            assert packet[1044:1071] == b"eeprom/eeprom_rw_writeback\0"
            assert struct.unpack_from("<I", packet, 1108) == (315,)
            self.stages.append("write request")
            cpu.emu_stop()
            return
        check_payload(packet)
        if packet[1044:1067] == b"eeprom/eeprom_ack_poll\0":
            assert self.reads == 3 and self.polls < 10
            self.polls += 1
        else:
            assert not self.polls and self.reads < 3
            self.reads += 1
        status = 0 if self.polls == self.acknowledge else 29
        cpu.mem_write(reply, struct.pack("<I", status) + bytes(1028))
        cpu.reg_write(UC_ARM_REG_R0, 0)

    def boundary(self, cpu: Uc, pc: int, size: int, data: object) -> None:
        lr = cpu.reg_read(UC_ARM_REG_LR)
        sp = cpu.reg_read(UC_ARM_REG_SP)
        a, b, c, d = arguments(cpu)
        if pc == 0x175EC:
            # Reconstruct the isolated callers independently of the kernel page walker.
            frames = []
            fp = cpu.reg_read(UC_ARM_REG_R11)
            while fp:
                assert sp + 12 <= fp < self.top and len(frames) < 5
                parent, saved_sp, link, saved_pc = words(cpu, fp - 12, 4)
                frames.append((fp, saved_sp, link, saved_pc))
                fp = parent
            check_stack(frames, self.top, sp, entry=False)
            return
        if pc == 0x188223C:
            assert lr == 0x24D1C
            self.transfer(cpu)
            if self.stages == ["write request"]:
                return
        elif pc == 0x17A532C:
            self.delays.append((lr, a))
        elif pc in CONSTRUCTORS:
            assert pc == CONSTRUCTORS[self.selector] and lr == (0x18198, 0x181A0)[self.selector]
            assert (a, b, c, d) == (127, 0x185A0, 0, 5888)
            label, output = words(cpu, sp, 2)
            assert output == sp + 20 and cpu.mem_read(label, 15) == b"eeprom SN sync\0"
            assert words(cpu, 0x69C40, 3) == (0xAD, 1, CACHE)
            assert words(cpu, 0x5C0B8, 2) == (0x8000, 0x8000)
            self.stages.append("create")
            store(cpu, output, CHILD)
            cpu.reg_write(UC_ARM_REG_R0, 0)
        elif pc == 0x17B8614:
            assert (a, b, lr) == (12, 16, 0x17A35BC) and not self.allocated
            assert cpu.mem_read(DESCRIPTORS, a * b) == bytes(a * b)
            self.allocated = True
            cpu.reg_write(UC_ARM_REG_R0, DESCRIPTORS)
        elif pc == 0x17B86F4:
            assert a == DESCRIPTORS and self.allocated
            self.allocated = False
        elif pc == SERVICE:
            assert lr == 0x13744 and cpu.mem_read(a, 11) == b"iLOService\0"
            assert (b, c, d) == (0x13178, 127, 16384) and words(cpu, sp, 3) == (2, 268, 268)
            self.stages.append("service")
            return
        elif pc == 0x179C8:
            assert a == 1 and self.polls == 10
            self.stages.append("exhausted")
            return
        else:
            assert pc in LOGGERS
            if lr == 0x13720:
                assert a == 138
        cpu.reg_write(UC_ARM_REG_PC, lr)

    def run(self) -> None:
        cpu = self.cpu
        cpu.hook_add(UC_HOOK_INTR, self.supervisor)
        for site in (*LOGGERS, *CONSTRUCTORS, 0x188223C, 0x17A532C, 0x175EC, 0x17B8614, 0x17B86F4, SERVICE, 0x179C8):
            cpu.hook_add(UC_HOOK_CODE, self.boundary, begin=site, end=site)
        cpu.emu_start(MESSAGING.entry, ALLOCATE, count=100000)
        failures = self.acknowledge - 1 if self.acknowledge else 10
        assert self.delays == [(0x17540, 50000)] * 3 + [(0x17600, 5000)] * failures
        assert self.reads == 3 and self.polls == (self.acknowledge or 10)
        assert not self.allocated
        if self.acknowledge:
            assert self.stages == ["write request"] and self.locked
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x188223C
            return
        assert self.stages == ["exhausted", "create", "activate", "reglink", "service"]
        assert not self.locked and cpu.reg_read(UC_ARM_REG_PC) == ALLOCATE
        assert arguments(cpu)[0] == 128 and cpu.reg_read(UC_ARM_REG_LR) == 0x188085C
        assert self.operations == [
            (85, 0x17D2C), (153, 0x174F0), (88, 0x175A0), (153, 0x17468), (88, 0x174C0),
            (153, 0x17948), (88, 0x179D4), (153, 0x173E8), (88, 0x17440),
            (54, 0x181C0), (85, 0x136D8), (152, 0x17A353C),
        ]


if __name__ == "__main__":
    assert __debug__
    image = application(Path(sys.argv[1]))
    for branch in (0, 1):
        Messaging(image, branch).run()
    for attempt in (1, 10):
        Messaging(image, 0, attempt).run()
    print("Verified isolated polling exhaustion through service allocation and two ACK controls.")
