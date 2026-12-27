"""Compare the stock 2.77 kernel's static region records to named replay expectations.

Record layout reference: Airbus iLO4 toolbox, scripts/iLO4/parse_mr.py (2.44.7).
Only the field layout is shared. The vector location and bounds below are for 2.77.
"""

import struct
import sys
from pathlib import Path

from runtime_lookup import PHYSICAL_RESOURCES
from verify_processor_query import load_kernel

BASE = 0x20001000
VECTOR = 0x200BE5B8
END = 0x200BE6F4
# Expected static and runtime bounds where the two catalogs disagree.
DIFFERENCES = {
    "MRVIDEORAM": ((0, 0xFFF), (0x67FFB000, 0x67FFBFFF)),
    "MRSHMW": ((0, 0x7FFF), (0x67FE0000, 0x67FE7FFF)),
    "MRDVCBUF": ((0, 0xFFFF), (0x67FC0000, 0x67FCFFFF)),
    "MRDVCCRC": ((0, 0x3FFFF), (0x67F00000, 0x67F3FFFF)),
    "MRFYIRAM": ((0, 0x3FFF), (0x67FF0000, 0x67FF3FFF)),
    "MREXROM": ((0, 0xFFFF), (0x67FB0000, 0x67FBFFFF)),
    "MRDOWNLOAD": ((0x207BC000, 0x221BC000), (0x607BC000, 0x621BC000)),
}
Bounds = tuple[int, int]


def regions(kernel: bytes) -> dict[str, Bounds]:
    """Read a bounded pointer vector, keeping the raw low and high words."""
    def word(address: int) -> int:
        assert address % 4 == 0 and 0 <= address - BASE <= len(kernel) - 4
        return struct.unpack_from("<I", kernel, address - BASE)[0]

    result = {}
    assert word(END) == 0
    for location in range(VECTOR, END, 4):
        record = word(location)
        start = word(record + 32) - BASE
        assert 0 <= start < len(kernel)
        stop = kernel.find(b"\0", start, start + 128)
        assert start < stop
        name = kernel[start:stop].decode("ascii")
        assert name.isprintable() and name not in result
        low, high = word(record + 8), word(record + 12)
        assert low <= high
        result[name] = low, high
    assert len(result) == 79
    return result


def compare(catalog: dict[str, Bounds], resources: dict[str, tuple[int, int, int]]) -> set[str]:
    """Require exact ranges or an explicitly documented pair of differing values."""
    changes = set()
    for name, (_, low, high) in resources.items():
        assert name in catalog
        if name in DIFFERENCES:
            assert (catalog[name], (low, high)) == DIFFERENCES[name]
            changes.add(name)
        else:
            assert catalog[name] == (low, high), (name, catalog[name], low, high)
    for name, address in (("MR80000", 0x800000BE), ("MR80200", 0x80200070),
                          ("MR802F0", 0x802F002C), ("MRSRAM_ASM", 0xD000027A)):
        assert name in resources and catalog[name][0] <= address <= catalog[name][1]
    return changes


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) == 2
    catalog = regions(load_kernel(Path(sys.argv[1])))
    changes = compare(catalog, PHYSICAL_RESOURCES)
    controls = ["MR80200", "MR802F0", "MRFYIRAM", "MRDOWNLOAD"]
    if "MREXROM" in PHYSICAL_RESOURCES:
        controls.append("MREXROM")
    if "MRDVCCRC" in PHYSICAL_RESOURCES:
        controls.append("MRDVCCRC")
    if "MRVIDEORAM" in PHYSICAL_RESOURCES:
        controls.extend(("MRVIDEORAM", "MR800EF"))
    for name in controls:
        low, high = catalog[name]
        try:
            compare(dict(catalog, **{name: (low, high ^ 1)}), PHYSICAL_RESOURCES)
        except AssertionError:
            continue
        raise AssertionError(name)
    print(f"Checked {len(catalog)} kernel records against {len(PHYSICAL_RESOURCES)} named replay ranges. "
          f"Expected differences in {sorted(changes)}. Rejected {len(controls)} altered bounds.")
