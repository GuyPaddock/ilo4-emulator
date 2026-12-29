"""Construct unindexed test records using only captured register primitives."""

from hashlib import sha256
from pathlib import Path
import struct

CAPTURE = Path(__file__).resolve().parents[1] / "evidence/approved-ilo-reset/fan-info-p.txt"
CAPTURE_HASH = "0d9c00b13a5a256b327d1c322aac1421f1ed1734d65ce70627e08a12b0c7a8a9"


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


def records_for_index(slots: int = 7, global_flags: int = 0x1000, initial: bytes = b"", groups: bytes = b"") -> bytes:
    """Build a synthetic stream. Only isolated decision tests supply duty markers."""
    assert 0 <= slots <= 7 and (len(initial), len(groups)) in ((0, 0), (1, 6))
    payload = bytearray(96 + slots * 128 + 16)
    payload[:2] = bytes([1, 6])
    physical = descriptors()
    for index in range(slots):
        offset = 96 + index * 128
        struct.pack_into("<BBHH", payload, offset, 3, 8, index + 1, global_flags if index == 6 else 0)
        if index < 6:
            payload[offset + 48:offset + 64] = physical[index]
            if groups:
                payload[offset + 92:offset + 94] = initial + groups[index:index+1]
    payload[-16] = 255
    return bytes(payload)
