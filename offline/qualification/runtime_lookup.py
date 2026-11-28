"""Verify runtime service replies against each caller's saved stack descriptors."""

import struct
from dataclasses import dataclass

from unicorn import Uc

from cold_i2c_startup import I2C_DEVICE_NAMES, I2C_REGISTERED_NAMES
from retry_lookup import local_slot, namespace_slots, word


CLIENT_SERVICE = "__ghs_TCPIPClientConnection"
NETWORK_CONFIGURATION = "IODNETCFG"
EXPANSION_BUS = "IODEXPBUS"
ROOT_DEVICE_DRIVERS = {
    NETWORK_CONFIGURATION: 0x200f20a4,
    EXPANSION_BUS: 0x200ef934,
    **{name: 0x200f0098 + channel * 0x184 for channel, name in enumerate(I2C_REGISTERED_NAMES)},
}
PHYSICAL_RESOURCES = {"MRDOWNLOAD": (11, 0x607bc000, 0x621bc000),
                      "MRFYIRAM": (19, 0x67ff0000, 0x67ff3fff), "MR800F0": (30, 0x800f0000, 0x800f0fff),
                      "MRD1000": (122, 0xd1000000, 0xd1000fff), "MRC0000": (88, 0xc0000000, 0xc0000fff),
                      "MR80000": (25, 0x80000000, 0x80000fff),
                      "MR80200": (36, 0x80200000, 0x80200fff),
                      "MR802F0": (38, 0x802f0000, 0x802f0fff),
                      "MR80FC0": (72, 0x80fc0000, 0x80fc0fff),
                      "MRC0010": (101, 0xc0010000, 0xc0010fff),
                      "MRSRAM_ASM": (118, 0xd0000000, 0xd0007fff),
                      "MRSRAM_CFG": (120, 0xd000a000, 0xd003ffff)}

def launch_filenames(image: bytes) -> dict[int, str]:
    """Index application filenames by the owner in each stock launch record."""
    offset = 0x16596fc
    translate = offset - 0x3d85000
    count, table = struct.unpack_from("<II", image, offset + 8)
    names: dict[int, str] = {}
    for index in range(count):
        record = translate + table + index * 64
        owner, = struct.unpack_from("<I", image, record)
        pointer, = struct.unpack_from("<I", image, record + 36)
        start = translate + pointer
        assert 0 <= start < len(image)
        path = image[start:image.index(0, start, start + 256)].decode("ascii")
        name = path.rsplit(chr(92), 1)[-1]
        assert owner not in names and name.lower().endswith(".elf")
        names[owner] = name
    return names


@dataclass
class RuntimeLookup:
    """A submitted request and its untouched physical stack page."""

    name: str
    descriptor: int
    physical: int
    expected: bytearray
    free_handles: tuple[int, ...]
    service_endpoint: int
    linked_semaphore: int
    packet: bytes

    @classmethod
    def capture(cls, cpu: Uc, guest: Uc, task: int, prefix: int, local: int, physical: int,
                partition: int, filename: str, xeplat_endpoint: int = 0,
                semaphore: tuple[str, int, int] | None = None,
                health_service: str | None = None, tcpip_endpoint: int = 0,
                observe_cold_absence: bool = False) -> "RuntimeLookup":
        """Identify a bounded resource name and verify the caller's reply buffer before submission."""
        bottom, top = struct.unpack("<2I", cpu.mem_read(task + 0x1ec, 8))
        assert bottom <= local <= top - 48
        offset = local % 4096
        page = bytearray(guest.mem_read(prefix + local - offset, 4096))
        assert cpu.mem_read(physical, 4096) == page
        kind, payload, length, done = struct.unpack_from("<4I", page, offset)
        max_length = semaphore[2] if semaphore else 64
        assert (kind, done) == (65, 0) and 0 < length <= max_length and bottom <= payload <= top - length
        packet = bytes(guest.mem_read(prefix + payload, length))
        assert packet.endswith(bytes(1))
        verb, arguments = packet[:-1].split(b" ", 1)
        field = arguments.split(b" ", 1)[0]
        assert verb == b"procure" and field.startswith(b"name=")
        name = field[5:].decode("ascii")
        allowed = {CLIENT_SERVICE}
        allowed.update(f"__{part}_{filename}" for part in ("args", "env", "fds"))
        if partition in (1, 3, 10, 12, 13, 16, 22, 23, 31, 37, 38, 42, 44):
            allowed.add("MRFYIRAM")
        if partition in (1, 3, 12, 13, 16, 22, 31, 37, 42, 44):
            allowed.add("iLOEvents")
        if partition == 22:
            allowed.update(("MR80200", "MRC0000", "debug_fyi", "__ghs_VFSClientConnection"))
        if partition == 8:
            allowed.update(("MR80000", "MRD1000", "MR80200", "MRC0000", "xeplat_service"))
            if xeplat_endpoint:
                allowed.add("BLACKBOX")
            if health_service:
                allowed.add(health_service)
        if partition == 9:
            allowed.update(("MR800F0", "MRC0000", "MR80000", "MR80200"))
        if partition in (4, 9, 14, 23, 27, 38, 47, 49):
            allowed.add("xeplat_service")
        if partition in (11, 48):
            allowed.add("NetworkService")
        if partition in (3, 23):
            allowed.add("MRC0000")
        if partition == 23:
            allowed.add("CONGKIMG")
        if partition in (1, 48):
            allowed.update(("MRC0000", "MR80200"))
        if partition == 17:
            allowed.update(("debug_fyi", "TM_SVC", "MRD1000", "MR800F0", "MRC0000"))
        if partition == 48:
            allowed.add("MRD1000")
        if partition == 18:
            allowed.add("uefi_api")
        if tcpip_endpoint:
            allowed.update(PHYSICAL_RESOURCES)
            allowed.update(("xeplat_service", "iLOEvents", "NetworkService", "uefi_api"))
            if name == "MRDOWNLOAD":
                assert partition == 23 and xeplat_endpoint
            if partition == 25 or xeplat_endpoint and partition in (9, 29, 46, 47):
                allowed.add("debug_fyi")
            if partition in (2, 26):
                allowed.add(NETWORK_CONFIGURATION)
        if xeplat_endpoint:
            if tcpip_endpoint and partition == 9:
                allowed.update(I2C_DEVICE_NAMES)
            if tcpip_endpoint and partition == 32:
                allowed.add(EXPANSION_BUS)
            if tcpip_endpoint or partition in (4, 8, 9, 14, 23, 27, 38, 47, 49):
                allowed.add("BB_VCOM_MSG_Q")
            if partition in (2, 4, 5, 8, 9, 14, 27, 43, 47, 49):
                allowed.add("MRFYIRAM")
            if partition in (20, 28, 32, 39):
                allowed.add("xeplat_service")
            if partition == 25:
                allowed.add("MR80000")
        linked = 0
        if semaphore and name == semaphore[0]:
            assert length == semaphore[2] and word(cpu, semaphore[1]) & 63 == 9
            linked = semaphore[1]
        # Later stock peers can ask for an unlisted name. The completion check still
        # requires the native descriptor to prove absence or a recognized reference.
        assert (linked or length <= 64 and (name in allowed or observe_cold_absence))
        assert page[offset + 16:offset + 32] == bytes(16)
        free_handles = ()
        endpoint = {"xeplat_service": xeplat_endpoint, CLIENT_SERVICE: tcpip_endpoint}.get(name, 0)
        if observe_cold_absence and name == "romchf_service":
            directory = bytes(cpu.mem_read(word(cpu, 0x20009c00), 1024 * 100))
            key = name.encode("ascii") + bytes(1)
            offset, = (offset for offset in range(0, len(directory), 100) if directory.startswith(key, offset))
            registration, = struct.unpack_from("<I", directory, offset + 88)
            assert word(cpu, registration) & 63 == 3
            endpoint = word(cpu, registration + 4)
            assert word(cpu, endpoint) & 63 == 2
            peer = word(cpu, endpoint + 16)
            assert word(cpu, peer) & 63 == 2 and word(cpu, peer + 16) == endpoint
        if name in PHYSICAL_RESOURCES or name in ROOT_DEVICE_DRIVERS or name == "CONGKIMG" or endpoint or linked:
            namespace = word(cpu, task + 0x78)
            free_handles = tuple(handle for handle, slot in namespace_slots(cpu, namespace)
                                 if word(cpu, slot) == handle << 6)
            assert free_handles
        return cls(name, local, physical, page, free_handles, endpoint, linked, packet)

    def complete(self, cpu: Uc, task: int, request: int, partition: int,
                 include_physical_reference: bool = False) -> dict[str, int | str]:
        """Check the whole page, request ownership, cursor and any returned object binding."""
        assert word(cpu, task + 0x118) == request and word(cpu, request + 40) == 0
        offset = self.descriptor % 4096
        cursor = self.descriptor + 32
        status = 138
        if (self.name in PHYSICAL_RESOURCES or self.name in ROOT_DEVICE_DRIVERS or self.name == "CONGKIMG"
                or self.service_endpoint or self.linked_semaphore):
            status = 0
            kind, nested, length, done = struct.unpack_from("<4I", self.expected, offset + 32)
            assert (kind, length, done) == (5, 0, 0) and nested // 4096 == self.descriptor // 4096
            assert struct.unpack_from("<4I", self.expected, nested % 4096) == (130, 0, 0, 0)
            namespace = word(cpu, task + 0x78)
            handle = word(cpu, self.physical + nested % 4096 + 4)
            assert handle in self.free_handles
            slot = local_slot(cpu, namespace, handle)
            assert word(cpu, slot) == handle << 6 | 1 and word(cpu, slot + 16) == namespace
            target = word(cpu, slot + 32)
            if self.linked_semaphore:
                assert target == self.linked_semaphore and word(cpu, target) & 63 == 9
            elif self.service_endpoint:
                assert target == self.service_endpoint and word(cpu, target) & 63 == 2
            elif self.name == "CONGKIMG":
                assert word(cpu, target) & 63 == 2
            elif self.name in ROOT_DEVICE_DRIVERS:
                assert word(cpu, target) & 63 == 8 and word(cpu, target + 16) == word(cpu, 0x203b5670)
                driver = word(cpu, target + 28)
                assert driver == ROOT_DEVICE_DRIVERS[self.name]
                name, length = struct.unpack("<2I", cpu.mem_read(driver + 0x40, 8))
                assert length == len(self.name) and cpu.mem_read(name, length + 1) == self.name.encode("ascii") + bytes(1)
            else:
                index, lower, upper = PHYSICAL_RESOURCES[self.name]
                assert word(cpu, target) & 63 == 4
                table, count = struct.unpack("<2I", cpu.mem_read(0x203b5674, 8))
                assert index < count
                row = struct.unpack("<5I", cpu.mem_read(table + 20 * index, 20))
                encoded_name = self.name.encode("ascii") + bytes(1)
                assert cpu.mem_read(row[4], len(encoded_name)) == encoded_name
                assert row[2:4] == struct.unpack("<2I", cpu.mem_read(target + 24, 8)) == (lower, upper)
            struct.pack_into("<4I", self.expected, nested % 4096, 130, handle, 0, 1)
            cursor = nested + 16
        struct.pack_into("<4I", self.expected, offset + 16, 0, status, 1024, 1)
        assert word(cpu, request + 36) == cursor and cpu.mem_read(self.physical, 4096) == self.expected
        reply = dict(event="runtime resource lookup reply", task=task, partition=partition,
                    name=self.name, descriptor=self.descriptor, response_word=status)
        if self.name in ROOT_DEVICE_DRIVERS or self.name == "CONGKIMG" or self.service_endpoint or self.linked_semaphore or (
                (include_physical_reference or self.name == "MRDOWNLOAD") and self.name in PHYSICAL_RESOURCES):
            reply.update(handle=handle, reference=slot, target=target)
        return reply
