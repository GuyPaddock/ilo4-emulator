"""Compare explicitly synthetic inputs at the board RAM handoff after root's wait loop."""

import hashlib
import struct

from unicorn import UC_HOOK_BLOCK, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_SP


def compare_board_copy(cpu: Uc, patterned: bool, events: list[dict[str, int | str]]) -> None:
    """Verify the stock copy directions and control flow for one synthetic input page."""
    base = 0x20000000
    assert cpu.mem_read(0x200beb80, 8) == struct.pack("<II", base, base + 4095)
    page = bytes(range(256)) * 16 if patterned else bytes(4096)
    cpu.mem_map(base, 4096, 3)
    cpu.mem_write(base, page)
    cpu.mem_map(0x20112000, 4096, 3)
    cpu.mem_write(0x201129c0, b"\xff" * 64)
    published = bytes(cpu.mem_read(0x20111d38, 60))
    assert published != page[128:188]
    blocks = hashlib.sha256()
    count = 0

    def record_block(machine: Uc, address: int, size: int, data: object) -> None:
        """Record the sequence of executed basic-block addresses."""
        nonlocal count
        blocks.update(struct.pack("<I", address))
        count += 1

    observer = cpu.hook_add(UC_HOOK_BLOCK, record_block)
    try:
        cpu.emu_start(0x20035234, 0x20035324, count=100000)
    finally:
        cpu.hook_del(observer)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x20035324
    assert bytes(cpu.mem_read(0x201129c0, 64)) == page[:28] + page[32:68]
    assert bytes(cpu.mem_read(base, 4096)) == page[:128] + published + page[188:]
    events.append(dict(phase="synthetic board page", pattern="ascending" if patterned else "zero",
                       first_copy=28, second_copy=36, published_bytes=60, blocks=count,
                       block_addresses_sha256=blocks.hexdigest(), stop=cpu.reg_read(UC_ARM_REG_PC)))
    cpu.emu_start(0x20035324, 0x20035348, count=20000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x20035348
    sp = cpu.reg_read(UC_ARM_REG_SP)
    fields = tuple(bytes(cpu.mem_read(sp + offset, 16)).split(b"\0", 1)[0] for offset in (256, 240))
    expected = (b"39.45.0\x07", b"40.27.24'") if patterned else (b"0.00.0", b"0.00.0")
    assert fields == expected
    events.append(dict(phase="formatted board fields", first_hex=fields[0].hex(), second_hex=fields[1].hex(),
                       stop=cpu.reg_read(UC_ARM_REG_PC)))
