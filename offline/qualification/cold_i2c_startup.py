"""Model the observed cold I²C register accesses and verify the native task lifecycle."""

from dataclasses import dataclass, field

from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_PC

from initial_task_services import page_descriptor
from retry_lookup import local_slot, word


I2C_DEVICE_NAMES = tuple(f"IODI2C{channel}" for channel in range(8))
I2C_REGISTERED_NAMES = I2C_DEVICE_NAMES[:6]
I2C_WORKER_ENTRY = 0x14b2c
BOARD_PHYSICAL = 0xc0000000
BOARD_LOCAL = 0x1f10000
# Instruction PC, low register offset and written byte for one controller.
REGISTER_WRITES = ((0x13ce0, 12, 0x14), (0x13d24, 13, 0x32), (0x13d40, 14, 3),
                   (0x13d5c, 15, 0), (0x13e90, 9, 0), (0x13eac, 10, 0),
                   (0x13ec8, 8, 0xb0), (0x13ee0, 1, 0), (0x13efc, 8, 0x30), (0x13f18, 11, 0xff))
STARTUP_WRITES = tuple(
    (pc, 0x100 + channel * 16 + offset, value)
    for channel in range(8)
    for pc, offset, value in REGISTER_WRITES[int(channel >= len(I2C_REGISTERED_NAMES)):]
)


@dataclass
class ColdI2cStartup:
    """Track stock child activation and waits against the board fixture for this cold boot."""

    parent: int
    workers: dict[int, int] = field(default_factory=dict)
    results: dict[int, tuple[int, int]] = field(default_factory=dict)
    outcomes: set[int] = field(default_factory=set)
    register_writes: int = 0
    sampled_workers: set[int] = field(default_factory=set)

    def register_worker(self, cpu: Uc, task: int, name: bytes) -> None:
        """Check the new child's name, entry and priority in the stock saved frame."""
        assert task not in self.workers and len(self.workers) < len(I2C_DEVICE_NAMES)
        channel = len(self.workers)
        assert name == f"I2C{channel}_intTask".encode("ascii")
        assert word(cpu, task + 0x78) == word(cpu, self.parent + 0x78)
        assert (word(cpu, task + 28), word(cpu, task + 0x90)) == (I2C_WORKER_ENTRY, 190)
        self.workers[task] = channel

    def map_register_page(self, cpu: Uc, guest: Uc, task: int, page: int,
                          events: list[dict[str, int | str]]) -> None:
        """Admit the native startup byte accesses to the existing board fixture."""
        assert page_descriptor(cpu, page) == BOARD_PHYSICAL | 0xff2
        assert word(cpu, 0x203b5b4c) == task

        def read_sample(machine: Uc, offset: int, size: int, data: object) -> int:
            """Read one interrupt status byte from the synthetic board sample."""
            channel = self.workers[task]
            assert channel < len(I2C_REGISTERED_NAMES) and task not in self.sampled_workers
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert (pc, offset, size) == (0x14dd8, 0x1e0 + channel * 4, 1)
            value = cpu.mem_read(BOARD_PHYSICAL + offset, 1)[0]
            self.sampled_workers.add(task)
            events.append(dict(event="modeled cold I2C status sample", task=task, channel=channel,
                               pc=pc, physical=BOARD_PHYSICAL + offset, value=value))
            return value

        def record_write(machine: Uc, offset: int, size: int, value: int, data: object) -> None:
            """Verify each initialization store without supplying any peripheral effects."""
            assert task == self.parent and size == 1 and self.register_writes < len(STARTUP_WRITES)
            pc = machine.reg_read(UC_ARM_REG_PC)
            assert (pc, offset, value) == STARTUP_WRITES[self.register_writes]
            self.register_writes += 1
            events.append(dict(event="modeled cold I2C initialization write", task=task, pc=pc,
                               physical=BOARD_PHYSICAL + offset, value=value))

        guest.mmio_map(page, 4096, read_sample, None, record_write, None)

    def check_lookup(self, task: int, row: dict[str, int | str]) -> None:
        """Tie the native ResourceManager result to the child that requested it."""
        channel = self.workers[task]
        assert row["name"] == I2C_DEVICE_NAMES[channel] and task not in self.results
        if channel < len(I2C_REGISTERED_NAMES):
            assert row["response_word"] == 0
            self.results[task] = int(row["handle"]), int(row["target"])
        else:
            assert row["response_word"] == 138
            self.results[task] = (0, 0)

    def check_worker_yield(self, cpu: Uc, task: int, selected: int, handle: int,
                           operation: int) -> dict[str, int | str]:
        """Verify native waiting on the device reference or deactivation after a missing lookup."""
        assert selected == self.parent and task not in self.outcomes
        device_handle, target = self.results[task]
        state = word(cpu, task + 0x158)
        if device_handle:
            assert (handle, operation, state) == (device_handle, 153, 21)
            slot = local_slot(cpu, word(cpu, task + 0x78), handle)
            assert word(cpu, slot) == handle << 6 | 1 and word(cpu, slot + 32) == target
            assert word(cpu, target) & 63 == 8 and task in self.sampled_workers
            event = "native I2C worker waiting on device"
        else:
            assert (operation, state) == (55, 4) and task not in self.sampled_workers
            slot = local_slot(cpu, word(cpu, task + 0x78), handle)
            assert word(cpu, slot) == handle << 6 | 6 and word(cpu, slot + 16) == task
            event = "native I2C worker stopped after missing device"
        self.outcomes.add(task)
        return dict(event=event, task=task, channel=self.workers[task], target=target, selected=selected)

    def check_startup(self) -> None:
        """Verify the complete observed set of startup writes and child outcomes."""
        assert self.register_writes == len(STARTUP_WRITES)
        assert self.outcomes == self.results.keys() == self.workers.keys()
        assert len(self.outcomes) == len(I2C_DEVICE_NAMES)
        assert len(self.sampled_workers) == len(I2C_REGISTERED_NAMES)
