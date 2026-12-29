"""Build a channel index with stock HEALTH code and consume it in the same ARM memory."""

from hashlib import sha256
from pathlib import Path
import struct
import sys

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from check_fan_output_count import BANK, GROUPS, INITIAL, MODE, TABLE, check_decision
from check_health_route import application
from check_provider_i2c import execute, mapping
from fan_platform import PlatformReader
from platform_rpc import PlatformRpc
from stock_tail import FAN_BANK_SLOT

CAPTURE = Path(__file__).resolve().parents[1] / "evidence/approved-ilo-reset/fan-info-p.txt"
CAPTURE_HASH = "0d9c00b13a5a256b327d1c322aac1421f1ed1734d65ce70627e08a12b0c7a8a9"
RETURN = 0x41000


def descriptors() -> list[bytes]:
    """Retain the exact physical register primitives, without copying measured duty to demand."""
    raw = CAPTURE.read_bytes()
    assert sha256(raw).hexdigest() == CAPTURE_HASH
    assert [line.split()[0] for line in raw.decode().splitlines() if "0x1000" in line] == ["6", "6"]
    result = []
    for line in raw.decode().splitlines():
        if "(Fan Register [" in line:
            index = len(result) % 6
            assert int(line.split()[0]) == index and f"(Fan Register [{16 + index}])" in line
            primitive = bytes.fromhex(line.split(" -  ")[1].split("(")[0])
            assert len(primitive) == 16 and primitive[6] == 16 + index
            result.append(primitive)
    assert len(result) == 12 and result[:6] == result[6:]
    return result[:6]


def load_records(image: bytes, guest: Uc, payload: bytes, reader_case: str) -> bool:
    """Run the load routine from entry through its first possible index build."""
    reader = PlatformReader(PlatformRpc(image, 0, 0, 0), payload, missing=reader_case == "missing",
                            fail_at={"second": 64, "last": 960}.get(reader_case))
    guest.mem_map(0x1100000, 0x10000)
    guest.reg_write(UC_ARM_REG_SP, 0x110F000)
    hook = guest.hook_add(UC_HOOK_CODE, reader.request, begin=0x188223C, end=0x188223C)
    execute(guest, 0x645B8, 0x6489C, 100000)
    guest.hook_del(hook)
    assert reader.queries == 2 and reader.flags == 8
    assert reader.failed == (reader_case != "present")
    copied = {"missing": 0, "second": 64, "last": 960, "present": 1008}[reader_case]
    assert reader.consumed == copied
    assert guest.mem_read(TABLE + 0x2000, 1008) == payload[:copied] + bytes(1008 - copied)
    assert guest.mem_read(0xC2818, 1) == (b"\0" if reader.failed else b"\x04")
    # Stop before the later lookup. The caller restores the separate fan fixture's context.
    return not reader.failed


def check(image: bytes, mode: int, slots: int, *, initialized: bool = True,
          global_flags: int = 0x1000, reader_case: str | None = None) -> None:
    """Create records only. Leave counts, group starts and offset slots to the native builder."""
    guest = mapping(image, 8)
    guest.mem_map(0x1F00000, 4096)
    for slot, address in ((0xD63F4, TABLE), (0xC305C, TABLE), (FAN_BANK_SLOT, BANK), (MODE, mode)):
        guest.mem_write(slot, struct.pack("<I", address))
    guest.mem_write(0x1503B8, bytes([initialized]))
    guest.mem_write(BANK + 16, bytes([INITIAL]) * 6)
    # Synthetic type-1 header and type-3 records. Lengths are in units of 16 bytes.
    payload = bytearray(96 + slots * 128 + 16)
    payload[:2] = bytes([1, 6])
    records = [TABLE + 0x2060 + i * 128 for i in range(slots)]
    physical = descriptors()
    for index in range(slots):
        offset = 96 + index * 128
        struct.pack_into("<BBHH", payload, offset, 3, 8, index + 1, global_flags if index == 6 else 0)
        if index < 6:
            payload[offset + 48:offset + 64] = physical[index]
            payload[offset + 92:offset + 94] = bytes([INITIAL, GROUPS[index]])
    payload[-16] = 255

    counts, offsets = [], []

    def publication(machine: Uc, kind: int, address: int, width: int, value: int, data: object) -> None:
        pc = machine.reg_read(UC_ARM_REG_PC)
        if address == TABLE + 0x1F50:
            counts.append((pc, width, value))
        if pc == 0x9D068:
            offsets.append((address - TABLE, width, value))

    hook = guest.hook_add(UC_HOOK_MEM_WRITE, publication, begin=TABLE, end=TABLE + 0x1FFF)
    stack = guest.reg_read(UC_ARM_REG_SP)
    assert guest.mem_read(TABLE, 8192) == bytes(8192)
    if reader_case is None:
        guest.mem_write(TABLE + 0x2000, bytes(payload))
        guest.reg_write(UC_ARM_REG_LR, RETURN)
        execute(guest, 0x9D3D4, RETURN, 100000)
        assert guest.reg_read(UC_ARM_REG_R0) == (0 if initialized else 6)
    else:
        assert slots == 7 and initialized
        context = guest.context_save()
        loaded = load_records(image, guest, bytes(payload), reader_case)
        guest.context_restore(context)
        if not loaded:
            guest.hook_del(hook)
            assert not counts and not offsets and guest.mem_read(TABLE, 8192) == bytes(8192)
            return
    guest.hook_del(hook)
    assert guest.reg_read(UC_ARM_REG_SP) == stack
    expected = [(0x1782B9C, 4, 0)]
    if not initialized:
        assert counts == expected and not offsets and guest.mem_read(TABLE, 8192) == bytes(8192)
        return
    expected.extend((0x9CD08, 2, n) for n in range(1, slots + 1))
    expected.append((0x9CDFC, 2, 0))
    expected.extend((0x9D05C, 2, n) for n in range(1, slots + 1))
    if slots:
        expected.append((0x9D608, 2, slots - 1))
    assert counts == expected, counts
    assert offsets == [(0, 4, 0x2000)] + [
        (4 * i, 4, address - TABLE) for i, address in enumerate(records, 1)]
    count = max(0, slots - 1)
    assert struct.unpack("<HH", guest.mem_read(TABLE + 0x1F4E, 4)) == (1, count)
    for index, address in enumerate([*records[:count], 0]):
        guest.reg_write(UC_ARM_REG_R0, index)
        guest.reg_write(UC_ARM_REG_LR, RETURN)
        execute(guest, 0x9DFB0, RETURN)
        assert guest.reg_read(UC_ARM_REG_R0) == address
    guest.reg_write(UC_ARM_REG_LR, RETURN)
    execute(guest, 0x9E064, RETURN)
    assert guest.reg_read(UC_ARM_REG_R0) == (records[-1] if count else 0)
    if slots >= 6:
        check_decision(guest, mode, count, records[:6])


if __name__ == "__main__":
    assert __debug__
    image = application(Path(sys.argv[1]))
    check(image, 1, 7, initialized=False)
    for slots in (0, 1, 6, 7):
        check(image, 1, slots)
    check(image, 1, 7, global_flags=0)
    check(image, 3, 7)
    for case in ("missing", "second", "last", "present"):
        check(image, 1, 7, reader_case=case)
    check(image, 3, 7, reader_case="present")
    print("Checked seven direct index cases, five loader paths and six isolated fan decisions.")
