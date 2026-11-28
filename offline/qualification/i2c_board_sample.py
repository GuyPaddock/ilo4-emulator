"""Measure the i2c startup calculation in a private copy of the suspended task."""

from unicorn import UC_ARCH_ARM, UC_ERR_READ_UNMAPPED, UC_HOOK_MEM_UNMAPPED, UC_MEM_READ_UNMAPPED, UC_MODE_ARM, Uc, UcError
from unicorn.arm_const import UC_ARM_REG_PC, UC_CPU_ARM_926

from initial_task_services import page_descriptor
from retry_lookup import word


def check_board_sample(cpu: Uc, guest: Uc, prefix: int, lower: int, upper: int,
                       sample: int) -> dict[str, int | str]:
    """Supply one synthetic halfword and observe the result and the next peripheral request."""
    probe = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    probe.ctl_set_cpu_model(UC_CPU_ARM_926)
    probe.context_restore(guest.context_save())
    entry = probe.reg_read(UC_ARM_REG_PC)
    assert entry == 0x37624 and 0 <= sample <= 0xffff
    result_page = page_descriptor(cpu, prefix + 0x6c000)
    assert result_page & 4095 == 0xffe
    backing = (result_page & ~4095) + 0xa24
    original = word(cpu, backing)
    reads: list[tuple[int, int, int]] = []
    next_reads: list[int] = []

    def read_sample(machine: Uc, offset: int, size: int, data: object) -> int:
        """Expose only the halfword requested by this firmware instruction."""
        reads.append((machine.reg_read(UC_ARM_REG_PC), offset, size))
        assert reads == [(entry, 12, 2)]
        return sample

    def reject_write(machine: Uc, offset: int, size: int, value: int, data: object) -> None:
        """An unexpected peripheral write invalidates this calculation."""
        raise AssertionError(f"Unexpected board register write at offset {offset:#x}")

    def map_page(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> bool:
        """Copy translated DRAM and stop on the first request to the other device."""
        page = address & ~4095
        assert page & ~0x1ffffff == prefix
        descriptor = page_descriptor(cpu, page)
        physical = descriptor & ~4095
        if descriptor == 0x800f0ff2:
            assert access == UC_MEM_READ_UNMAPPED and size == 1 and address == prefix + 0x1f01008
            assert machine.reg_read(UC_ARM_REG_PC) == 0x16500
            next_reads.append(physical + address % 4096)
            return False
        if descriptor == 0xc0000ff2:
            assert page == prefix + 0x1f10000 and access == UC_MEM_READ_UNMAPPED
            machine.mmio_map(page, 4096, read_sample, None, reject_write, None)
        else:
            assert lower <= physical <= upper - 4096
            machine.mem_map(page, 4096, {0xaae: 5, 0xffe: 3}[descriptor & 4095])
            machine.mem_write(page, bytes(cpu.mem_read(physical, 4096)))
        return True

    probe.hook_add(UC_HOOK_MEM_UNMAPPED, map_page)
    try:
        probe.emu_start(entry, 0, count=4096)
    except UcError as error:
        if error.errno != UC_ERR_READ_UNMAPPED or next_reads != [0x800f0008]:
            raise
    assert next_reads == [0x800f0008] and reads == [(entry, 12, 2)]
    result = word(probe, prefix + 0x6ca24)
    assert word(cpu, backing) == original and guest.reg_read(UC_ARM_REG_PC) == entry
    assert result == ((sample >> 2) & 255) * 1000 + (sample & 3) * 1000 // 3
    return dict(event="isolated i2c board sample", sample=sample, result=result,
                result_local=0x6ca24, next_physical=next_reads[0], next_size=1)
