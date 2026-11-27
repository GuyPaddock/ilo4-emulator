"""Compare stock-produced and synthetic inputs at the root task board RAM handoff."""

import hashlib
import struct

from unicorn import UC_HOOK_BLOCK, Uc
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

from board_record_producer import BoardHandoff
from root_image_resource import check_image_resource


def compare_board_copy(cpu: Uc, stage: str, events: list[dict[str, int | str]], board_page: BoardHandoff | None) -> None:
    """Verify the stock copy directions, content and immediate use for one fixture page."""
    base = 0x20000000
    assert cpu.mem_read(0x200beb80, 8) == struct.pack("<II", base, base + 4095)
    patterned = stage == "board-pattern"
    page = bytes(range(256)) * 16 if patterned else bytes(4096)
    if board_page is not None:
        page = board_page.page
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
    phase = "stock board record writers" if board_page is not None else "synthetic board page"
    pattern = stage if board_page is not None else ("ascending" if patterned else "zero")
    events.append(dict(phase=phase, pattern=pattern,
                       first_copy=28, second_copy=36, published_bytes=60, blocks=count,
                       block_addresses_sha256=blocks.hexdigest(), stop=cpu.reg_read(UC_ARM_REG_PC)))
    cpu.emu_start(0x20035324, 0x20035348, count=20000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x20035348
    sp = cpu.reg_read(UC_ARM_REG_SP)
    fields = tuple(bytes(cpu.mem_read(sp + offset, 16)).split(b"\0", 1)[0] for offset in (256, 240))
    expected = (b"39.45.0\x07", b"40.27.24'") if patterned else (b"0.00.0", b"0.00.0")
    if board_page is not None:
        expected = (b"0.01.79+", b"2.77.2" if stage != "board-kernel" else b"0.08.42")
    assert fields == expected, fields
    events.append(dict(phase="formatted board fields", first_hex=fields[0].hex(), second_hex=fields[1].hex(),
                       stop=cpu.reg_read(UC_ARM_REG_PC)))

    if board_page is not None:
        check_board_startup(cpu, board_page, events)
        if stage in ("board-resource", "bank-empty", "bank-copy", "image-buffer"):
            check_image_resource(cpu, events, stage)


def check_board_startup(cpu: Uc, handoff: BoardHandoff, events: list[dict[str, int | str]]) -> None:
    """Follow ILOMAIN using stock flash data up to the first unbacked RAM clear."""
    cpu.mem_map(0xf9000000, len(handoff.flash), 1)
    cpu.mem_write(0xf9000000, handoff.flash)
    for page in (0x200f5000, 0x200c3000, 0x200f9000):
        cpu.mem_map(page, 4096, 3)
    cpu.emu_start(0x20035348, 0x2003569c, count=100000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x2003569c
    source = cpu.reg_read(UC_ARM_REG_R1)
    size = cpu.reg_read(UC_ARM_REG_R2)
    assert (cpu.reg_read(UC_ARM_REG_R0), source, size) == (0x20112a20, 0xf9fffbbc, 0x404)
    cpu.emu_start(0x2003569c, 0x200220cc, count=1000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200220cc
    assert bytes(cpu.mem_read(0x20112a20, size)) == handoff.flash[source - 0xf9000000:source - 0xf9000000 + size]
    events.append(dict(phase="stock flash readback", source=source, size=size, header_offset=handoff.header_offset))
    priority, entry, stack = (cpu.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3))
    assert (priority, entry, stack) == (127, 0x20021bdc, 12288)
    cpu.emu_start(0x200220cc, 0x200220d0, count=100000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200220d0 and cpu.reg_read(UC_ARM_REG_R0) == 0
    events.append(dict(phase="kernel task create returned", priority=priority, entry=entry, stack=stack, status=0))
    cpu.emu_start(0x200220d0, 0x200a6f84, count=1000000)
    assert cpu.reg_read(UC_ARM_REG_PC) == 0x200a6f84
    destination, value, length = (cpu.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
    assert (destination, value, length) == (0x67ff0000, 0, 128)
    events.append(dict(phase="unbacked RAM clear requested", destination=destination, value=value, length=length))
