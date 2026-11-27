"""Audit local CP046020 files by content without loading or executing candidate code."""

import argparse
import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path
from struct import unpack_from


# Trusted input identities are independent of candidate filenames and metadata.
IMAGE_SHA256 = "17d8fd850806f8bd6bc288920e3e9d5e88ae3df9dde88bb0cc3e1dccee59fbb9"
ELF_SHA256 = "da585ee0e4b7c3a222db3f57809972cb0b74969bff85945cacd80318eeecc3dc"
PACKAGE_SHA256 = "164f8402806602642e88db55969653ae047cb3a59b4c44291d95b3429006c5c1"
# File coordinates in the pinned stock ELF, never taken from the candidate.
HEALTH_TEXT = (0x3791FC, 0x426144)
# Reviewed ELF-file intervals, with exact SHA-256 of the approved postimage bytes.
# No fan-hold code has been approved. A proposal cannot supply its own policy.
APPROVED_SPANS: tuple[tuple[int, int, str], ...] = ()
APPLICATION_RECORD = 0x1F5C


def digest(data: bytes) -> str:
    """Return the SHA-256 identity of an artifact or bounded file slice."""
    return hashlib.sha256(data).hexdigest()


def read_regular(path: Path, max_size: int) -> bytes:
    """Read a bounded local regular file. Reject special files and oversize inputs."""
    if not path.is_file() or path.stat().st_size > max_size:
        raise ValueError(f"expected a regular file of at most {max_size} bytes: {path}")
    with path.open("rb") as source:
        data = source.read(max_size + 1)
    if len(data) > max_size:
        raise ValueError("file exceeded the input limit while reading")
    return data


def check_spans(original: bytes, candidate: bytes, code: tuple[int, int],
                approved: tuple[tuple[int, int, str], ...]) -> None:
    """Reject changes outside reviewer-owned spans or with unexpected contents.

    Args:
        original: Independently pinned reference bytes.
        candidate: Complete proposed artifact in the same file representation.
        code: Hard upper bound on approvable file offsets, end exclusive.
        approved: Ordered, disjoint half-open intervals and exact postimage digests.

    Raises:
        ValueError: A policy interval is invalid or the candidate fails comparison.
    """
    if len(original) != len(candidate) or not 0 <= code[0] <= code[1] <= len(original):
        raise ValueError("artifact size or policy boundary mismatch")
    cursor = 0
    for start, end, expected in approved:
        if not (cursor <= start and code[0] <= start < end <= code[1]):
            raise ValueError("invalid or overlapping approved span")
        if candidate[cursor:start] != original[cursor:start]:
            raise ValueError("changed bytes outside approved spans")
        if digest(candidate[start:end]) != expected:
            raise ValueError("approved span has a different postimage")
        cursor = end
    if candidate[cursor:] != original[cursor:]:
        raise ValueError("changed bytes outside approved spans")


def compare(original: bytes, candidate: bytes) -> str:
    """Verify target identity and reject any unauthorized candidate bytes."""
    identity = digest(original)
    if identity == ELF_SHA256:
        check_spans(original, candidate, HEALTH_TEXT, APPROVED_SPANS)
    elif identity in (IMAGE_SHA256, PACKAGE_SHA256):
        check_spans(original, candidate, (0, 0), ())
    else:
        raise ValueError("unrecognized reference SHA-256")
    return digest(candidate)


def decode_payload(packed: bytes, expected_size: int) -> bytes:
    """Decode a pinned stock iLO 4 component to verify its logical payload digest.

    Args:
        packed: Original compressed stream after the four-byte length.
        expected_size: Uncompressed byte count from the pinned component header.
    """
    output = bytearray(4096)  # initial zero-filled history in the Airbus decoder
    limit = len(output) + expected_size
    index = 0
    while index < len(packed):
        flags = packed[index]
        index += 1
        for bit in range(7, -1, -1):
            if index == len(packed):
                break
            first = packed[index]
            index += 1
            if flags & (1 << bit):
                if len(output) >= limit:
                    raise ValueError("literal exceeds decoded size")
                output.append(first)
            else:
                count = (first >> 4) + 3
                if index == len(packed) or len(output) + count > limit:
                    raise ValueError("incomplete or oversized compressed token")
                distance = ((first & 15) << 8) + packed[index] + 1
                index += 1
                for _ in range(count):
                    output.append(output[-distance])
    if len(output) != 4096 + expected_size:
        raise ValueError("decoded size disagrees with stock component header")
    return bytes(output[4096:])


def inventory(image: bytes) -> dict[str, object]:
    """Hash the complete pinned update and each file interval, including gaps.

    Only a known stock image enters the decoder. The inventory contains offsets
    in the update file and the application ELF, never host flash addresses.
    """
    if digest(image) != IMAGE_SHA256:
        raise ValueError("inventory requires the pinned stock update")
    # Confirm record sizes from their own headers. Keep every intervening byte.
    records = [("application", APPLICATION_RECORD), ("main_kernel", 0xEF1B1C),
               ("recovery_kernel", 0xF71B1C)]
    regions = [("signed wrapper, certificates, HPIMAGE and target", 0, 0x1B1C),
               ("outer boot header", 0x1B1C, 0x1F5C)]
    decoded: dict[str, str] = {}
    elf_spans: dict[str, str] = {}
    cursor = 0x1F5C
    for name, start in records:
        if cursor < start:
            regions.append((f"padding before {name}", cursor, start))
        size, stored = unpack_from("<II", image, start + 0x2C)
        end = start + stored
        stream = start + 0x444
        if unpack_from("<I", image, stream - 4)[0] != end - stream:
            raise ValueError("stock length prefix mismatch")
        regions.extend([(name + " header and length", start, stream),
                        (name + " compressed payload", stream, end)])
        raw = decode_payload(image[stream:end], size)
        decoded[name] = digest(raw)
        if name == "application":
            if decoded[name] != ELF_SHA256:
                raise ValueError("decoded application differs from the analysis ELF")
            for section, offset, length in (
                ("spi.text", 0x313670, 0x3648), ("spi.data", 0x316CB8, 0x2FC),
                ("health.text", HEALTH_TEXT[0], HEALTH_TEXT[1] - HEALTH_TEXT[0]),
                ("health.data", 0x426144, 0x2E8C),
                ("fum.text", 0x96C2F8, 0x39D78), ("fum.data", 0x9A6070, 0x10FC),
                ("boottable", 0x16596FC, 0x86C80),
            ):
                elf_spans[section] = digest(raw[offset:offset + length])
        cursor = end
    boot_start = len(image) - unpack_from("<I", image, len(image) - 0x40 + 0x24)[0]
    regions.extend([("padding before boot block", cursor, boot_start),
                    ("boot block body and padding", boot_start, len(image) - 0x440),
                    ("boot block trailer", len(image) - 0x440, len(image) - 0x40),
                    ("boot footer", len(image) - 0x40, len(image))])
    cursor = 0
    manifest = []
    for name, start, end in regions:
        if start != cursor or not start < end <= len(image):
            raise ValueError("incomplete or overlapping stock image inventory")
        data = image[start:end]
        if name.startswith("padding") and data.count(255) != len(data):
            raise ValueError("unexpected bytes within padding")
        manifest.append(dict(name=name, start=hex(start), end_exclusive=hex(end),
                             bytes=len(data), sha256=digest(data)))
        cursor = end
    return dict(package_sha256=PACKAGE_SHA256, image_sha256=IMAGE_SHA256,
                complete_boot_block_sha256=digest(image[boot_start:]), image_regions=manifest,
                decoded_sha256=decoded, elf_sections_sha256=elf_spans)


def verify_reference(package: bytes, image: bytes, elf: bytes) -> dict[str, object]:
    """Trace the replay ELF to the locally supplied, digest-pinned installer.

    Args:
        package: Complete CP046020 Smart Component.
        image: Local update used as the stock reference.
        elf: Decoded application used by the emulator.

    Returns:
        The verified component inventory, suitable for comparison to the saved baseline.

    Raises:
        ValueError: The package identity, embedded update or replay ELF disagrees.
    """
    if digest(package) != PACKAGE_SHA256:
        raise ValueError("installer differs from pinned CP046020")
    # Gzip archive start in the pinned package. Read the one regular member in memory.
    with tarfile.open(fileobj=io.BytesIO(package[8627:]), mode="r:gz") as archive:
        member = archive.getmember("ilo4_277.bin")
        if not member.isfile() or member.size != len(image):
            raise ValueError("installer update member has a different type or size")
        stream = archive.extractfile(member)
        if stream is None:
            raise ValueError("installer update member is unreadable")
        with stream as payload:
            if payload.read() != image:
                raise ValueError("local update differs from the installer member")
    result = inventory(image)
    if digest(elf) != ELF_SHA256:
        raise ValueError("replay ELF differs from the decoded installer application")
    return result


def audit_pair(reference_image: bytes, reference_elf: bytes, image: bytes, elf: bytes) -> dict[str, object]:
    """Verify proposed packed and decoded artifacts against the pinned fixed-layout reference."""
    if digest(reference_image) != IMAGE_SHA256 or digest(reference_elf) != ELF_SHA256:
        raise ValueError("paired audit requires the pinned update and ELF in their respective roles")
    size, stored = unpack_from("<II", reference_image, APPLICATION_RECORD + 0x2C)
    start = APPLICATION_RECORD + 0x444
    end = APPLICATION_RECORD + stored
    if len(image) != len(reference_image) or image[APPLICATION_RECORD:start] != reference_image[APPLICATION_RECORD:start]:
        raise ValueError("candidate has an unreviewed container size or application record header")
    decoded = decode_payload(image[start:end], size)
    approved_elf = True
    try:
        check_spans(reference_elf, elf, HEALTH_TEXT, APPROVED_SPANS)
    except ValueError:
        approved_elf = False
    matches = decoded == elf
    # Packed approvals currently require byte identity, including the signature and all gaps.
    approved_image = image == reference_image
    return {
        "packed_sha256": digest(image), "supplied_elf_sha256": digest(elf),
        "reextracted_elf_sha256": digest(decoded), "reextracted_matches_supplied": matches,
        "packed_bytes_approved": approved_image, "supplied_elf_bytes_approved": approved_elf,
        "file_scope_pass": approved_image and approved_elf and matches,
    }


def main() -> int:
    """Print the comparison result or stock inventory. Failure exits nonzero."""
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    audit = actions.add_parser("inventory")
    audit.add_argument("image", type=Path)
    check = actions.add_parser("compare")
    check.add_argument("reference", type=Path)
    check.add_argument("candidate", type=Path)
    verify = actions.add_parser("verify-reference")
    verify.add_argument("package", type=Path)
    verify.add_argument("image", type=Path)
    verify.add_argument("elf", type=Path)
    pair = actions.add_parser("audit-pair")
    for name in ("reference_image", "reference_elf", "image", "elf"):
        pair.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        if args.action == "inventory":
            print(json.dumps(inventory(read_regular(args.image, 16784156)), indent=2))
        elif args.action == "verify-reference":
            result = verify_reference(read_regular(args.package, 24800000),
                                      read_regular(args.image, 16784156),
                                      read_regular(args.elf, 24800000))
            print(json.dumps(result, indent=2))
        elif args.action == "audit-pair":
            report = audit_pair(read_regular(args.reference_image, 16784156), read_regular(args.reference_elf, 24800000),
                                read_regular(args.image, 16784156), read_regular(args.elf, 24800000))
            print(json.dumps(report, indent=2))
            return 0 if report["file_scope_pass"] else 1
        else:
            original = read_regular(args.reference, 24800000)
            proposed = read_regular(args.candidate, len(original))
            print("PASS file-scope comparison", compare(original, proposed))
    except (ValueError, OSError) as error:
        print(f"REJECT {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
