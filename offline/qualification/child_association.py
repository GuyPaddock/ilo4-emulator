"""Exercise HEALTH's first child companion publication and lookup in the stock kernel."""

import struct

from unicorn import UC_HOOK_CODE, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_SP)


class ChildAssociation:
    """Retain the modeled allocation and stock list state for one libc child."""

    def __init__(self, cpu: Uc, kernel: bytes, child: int, linked: bool, parent_priority: int = 255) -> None:
        """Use the existing child machine and select the missing-link control when requested."""
        self.cpu = cpu
        self.parent_request: bytes | None = None
        self.parent_priority = parent_priority
        self.child = child
        self.linked = linked
        self.handle = 0
        self.companion = 0
        self.page = 0x13000
        self.space = 0x12000
        self.target, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 116)
        assert (self.target, adapter, kind) == (0x200A5904, 4, 6)
        self.setter, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 57)
        assert (self.setter, adapter, kind) == (0x200AB450, 5, 6)
        self.companion_setter, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 133)
        assert (self.companion_setter, adapter, kind) == (0x200A6550, 5, 5)
        self.pair_setter, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 141)
        assert (self.pair_setter, adapter, kind) == (0x200AD27C, 2, 6)
        self.mask_setter, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 137)
        assert (self.mask_setter, adapter, kind) == (0x200ACDCC, 2, 6)
        self.pair_allocator, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 58)
        assert (self.pair_allocator, adapter, kind) == (0x200A6774, 24, 3)
        self.child_allocator, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 63)
        assert (self.child_allocator, adapter, kind) == (0x200A4130, 8, 6)
        self.peer_request, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 59)
        assert (self.peer_request, adapter, kind) == (0x200A44D4, 2, 5)
        self.wait_request, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 56)
        assert (self.wait_request, adapter, kind) == (0x200A5948, 23, 3)
        self.activate, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 54)
        assert self.activate == 0x200AC68C and kind == 6
        cpu.mem_map(self.space, 6 * 4096, 3)

    def create(self, task: int, handle: int) -> None:
        """Run the constructor tail with its allocator returning the reserved companion slot."""
        assert (task, handle) == (276, 277) and self.handle == 0
        self.handle = handle
        cpu = self.cpu
        # Model 21 directly indexed slots and five 64-object pages, with three free slots following the companion.
        direct = 21
        companion = self.page + (handle - 1 - direct) * 64
        self.companion = companion
        cpu.mem_write(self.space + 8, struct.pack("<I", 1))
        page_table = self.space + 0x100
        cpu.mem_write(self.space + 0x38, struct.pack("<5I", handle + 3, self.space + 0x200, direct, page_table, 2))
        cpu.mem_write(self.space + 0x54, struct.pack("<I", 6))
        cpu.mem_write(page_table, struct.pack("<5I", *(self.page + i * 4096 for i in range(5))))
        cpu.mem_write(0x203B5B50, struct.pack("<I", self.space))
        saved = cpu.context_save()
        stack = 0x11F00
        cpu.reg_write(UC_ARM_REG_SP, stack)
        cpu.reg_write(UC_ARM_REG_R5, self.child)
        cpu.reg_write(UC_ARM_REG_R9, self.space)
        cpu.mem_write(stack + 16, struct.pack("<I", 0x10100))
        allocated = []

        def allocate(machine: Uc, pc: int, size: int, data: object) -> None:
            """Supply one class-five allocation while preserving its native ownership setup."""
            assert machine.reg_read(UC_ARM_REG_R0) == self.space
            assert machine.reg_read(UC_ARM_REG_R1) == 0x10100 and machine.reg_read(UC_ARM_REG_R2) == 5
            allocated.append(companion)
            machine.mem_write(companion, struct.pack("<I", handle << 6 | 5))
            machine.mem_write(0x10100, struct.pack("<I", handle))
            machine.reg_write(UC_ARM_REG_R0, companion)
            machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

        hook = cpu.hook_add(UC_HOOK_CODE, allocate, begin=0x200AF6C4, end=0x200AF6C4)
        try:
            cpu.emu_start(0x200AB368, 0x200AB3A4, count=3000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x200AB3A4 and allocated == [companion]
            assert cpu.mem_read(self.child + 0x124, 4) == struct.pack("<I", companion)
            assert cpu.mem_read(companion + 0x1C, 1) == bytes([71])
        finally:
            cpu.hook_del(hook)
            cpu.context_restore(saved)

    def query(self) -> tuple[int, int]:
        """Execute operation 116 and check the output word and status independently."""
        cpu = self.cpu
        if not self.linked:
            # Remove just the list head for the counterfactual failure path.
            cpu.mem_write(self.child + 0x124, bytes(4))
        for initial in (0xCAD0CAFE, 0):
            cpu.mem_write(0x10104, struct.pack("<I", initial))
            cpu.reg_write(UC_ARM_REG_R0, 0x10800)
            cpu.reg_write(UC_ARM_REG_R1, 0)
            cpu.reg_write(UC_ARM_REG_R2, 0x10104)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(self.target, 0x11000, count=1024)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
            result = cpu.reg_read(UC_ARM_REG_R0), struct.unpack("<I", cpu.mem_read(0x10104, 4))[0]
            assert result == ((0, self.handle) if self.linked else (224, initial))
        return result

    def set_child_value(self, value: int) -> None:
        """Apply only libc's observed operation-57 request after the companion lookup."""
        assert self.linked and value == 0x17A3F04
        cpu = self.cpu
        expected = bytearray(cpu.mem_read(self.child, 0x264))
        struct.pack_into("<II", expected, 0x13C, value, 1)
        cpu.reg_write(UC_ARM_REG_R0, 0x10800)
        cpu.reg_write(UC_ARM_REG_R1, value)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(self.setter, 0x11000, count=128)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(self.child, len(expected)) == expected

    def confirm_companion_value(self, value: int) -> None:
        """Check the observed same-value operation on the constructor-initialized record."""
        cpu = self.cpu
        assert self.linked and value == 1
        before = bytes(cpu.mem_read(self.companion, 64))
        assert before[0x23] == value
        cpu.reg_write(UC_ARM_REG_R0, self.companion)
        cpu.reg_write(UC_ARM_REG_R1, value)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(self.companion_setter, 0x11000, count=128)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(self.companion, 64) == before

    def store_child_pair(self, first: int, second: int) -> None:
        """Execute operation 141 and check both writes against the persistent child record."""
        cpu = self.cpu
        expected = bytearray(cpu.mem_read(self.child, 0x264))
        struct.pack_into("<II", expected, 0x60, first, second)
        self.apply_child_request(self.pair_setter, first, second, expected)

    def apply_child_request(self, target: int, first: int, second: int, expected: bytearray) -> None:
        """Check the complete child record and return status after a two-input task service."""
        cpu = self.cpu
        cpu.reg_write(UC_ARM_REG_R0, 0x10800)
        cpu.reg_write(UC_ARM_REG_R1, first)
        cpu.reg_write(UC_ARM_REG_R2, second)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(target, 0x11000, count=128)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(self.child, len(expected)) == expected

    def clear_child_flag(self, mask: int, bits: int) -> None:
        """Replay libc's flag clear for the unqueued, pre-dispatch child fixture."""
        assert (mask, bits) == (256, 0)
        cpu = self.cpu
        expected = bytearray(cpu.mem_read(self.child, 0x264))
        flags = struct.unpack_from("<I", expected, 0x178)[0]
        assert flags & 4 == 0 and struct.unpack_from("<I", expected, 0x1fc)[0] == 0
        assert struct.unpack_from("<I", expected, 0x158)[0] == 4
        struct.pack_into("<I", expected, 0x178, flags & ~mask)
        self.apply_child_request(self.mask_setter, mask, bits, expected)

    def allocate_peer_pair(self, handles: tuple[int, int]) -> tuple[int, int]:
        """Consume two slots of a modeled three-slot free list using the ordinary stock pair allocator."""
        cpu = self.cpu
        assert handles == (self.handle + 1, self.handle + 2)
        first = self.companion + 64
        second = first + 64
        third = second + 64
        descriptor = self.space + 0x200
        assert cpu.mem_read(0x10478, 4) == struct.pack("<I", self.space)
        cpu.mem_write(descriptor, struct.pack("<I", 1 << 6 | 3))
        cpu.mem_write(self.space + 0x34, struct.pack("<I", first))
        for i, record in enumerate((first, second, third)):
            following = (second, third, first)[i]
            previous = (third, first, second)[i]
            cpu.mem_write(record, struct.pack("<I", (handles[0] + i) << 6))
            cpu.mem_write(record + 16, struct.pack("<II", following, previous))
        output = 0x10110
        cpu.mem_write(output, bytes.fromhex("cccccccccccccccc"))
        # First vary only the target backing pointer. The handler must reject this
        # request before consuming either slot or publishing either output word.
        free_records = bytes(cpu.mem_read(first, 192))
        stack = cpu.reg_read(UC_ARM_REG_SP) - 8
        for backing, expected_status in ((0, 96), (self.space, 0)):
            cpu.mem_write(descriptor + 16, struct.pack("<I", backing))
            cpu.reg_write(UC_ARM_REG_R0, descriptor)
            cpu.reg_write(UC_ARM_REG_R1, output)
            cpu.reg_write(UC_ARM_REG_R2, output + 4)
            cpu.reg_write(UC_ARM_REG_R3, 0)
            cpu.reg_write(UC_ARM_REG_SP, stack)
            cpu.mem_write(stack, bytes(4))
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(self.pair_allocator, 0x11000, count=1024)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == expected_status
            assert cpu.reg_read(UC_ARM_REG_SP) == stack
            cpu.reg_write(UC_ARM_REG_SP, stack + 8)
            if expected_status:
                assert cpu.mem_read(output, 8) == bytes.fromhex("cccccccccccccccc")
                assert cpu.mem_read(first, 192) == free_records
                assert cpu.mem_read(self.space + 0x34, 4) == struct.pack("<I", first)
        assert cpu.mem_read(self.space + 0x34, 4) == struct.pack("<I", third)
        assert cpu.mem_read(third + 16, 8) == struct.pack("<II", third, third)
        for record, other, handle in ((first, second, handles[0]), (second, first, handles[1])):
            assert cpu.mem_read(record, 4) == struct.pack("<I", handle << 6 | 2)
            assert cpu.mem_read(record + 16, 8) == struct.pack("<II", other, 0)
        result = struct.unpack("<II", cpu.mem_read(output, 8))
        assert result == handles
        return result

    def activate_child(self) -> tuple[int, bool]:
        """Activate the child and return the ready-queue head and reschedule flag."""
        cpu = self.cpu
        task_object = 0x10800
        assert cpu.mem_read(task_object + 16, 4) == struct.pack("<I", self.child)
        # The stock class-six constructor sets the reciprocal pointer at 0x200ab1e4.
        cpu.mem_write(self.child + 0x88, struct.pack("<I", task_object))
        for offset in (0x118, 0x124):
            assert cpu.mem_read(self.child + offset, 4) == struct.pack("<I", self.companion)
        assert cpu.mem_read(self.child + 0x158, 4) == struct.pack("<I", 4)
        parent = struct.unpack("<I", cpu.mem_read(0x203B5B4C, 4))[0]
        assert parent == 0x10400 and self.parent_priority in (127, 255)
        cpu.mem_map(0x203B3000, 0x2000, 3)

        def invoke(entry: int) -> None:
            """Run an admitted kernel routine through its ordinary return."""
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(entry, 0x11000, count=8192)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000

        invoke(0x2009C0FC)
        buckets = struct.unpack("<I", cpu.mem_read(0x200C2E24, 4))[0]
        parent_queue = buckets + self.parent_priority * 16
        cpu.mem_write(parent + 0xac, struct.pack("<I", self.parent_priority))
        cpu.mem_write(parent + 0xbc, struct.pack("<I", 1))
        cpu.reg_write(UC_ARM_REG_R0, parent)
        cpu.reg_write(UC_ARM_REG_R1, 0)
        invoke(0x2009BB78)
        assert cpu.mem_read(parent_queue, 8) == struct.pack("<II", parent, parent)
        assert cpu.mem_read(0x203B5B48, 4) == struct.pack("<I", parent_queue)
        # Model the point after the parent has been selected and is executing.
        cpu.mem_write(0x203B5B34, bytes(4))
        cpu.reg_write(UC_ARM_REG_R0, task_object)
        invoke(self.activate)
        assert cpu.reg_read(UC_ARM_REG_R0) == 0 and cpu.mem_read(self.child + 0x158, 4) == bytes(4)
        child_queue = buckets + 190 * 16
        assert cpu.mem_read(child_queue, 8) == struct.pack("<II", self.child, self.child)
        bitmap = struct.unpack("<8I", cpu.mem_read(0x203B361C, 32))
        ready = {word * 32 + bit for word, value in enumerate(bitmap) for bit in range(32) if value & (1 << bit)}
        assert ready == {190, self.parent_priority}
        assert cpu.mem_read(0x203B3618, 4) == struct.pack("<I", (1 << (190 // 32)) | (1 << (self.parent_priority // 32)))
        selected = struct.unpack("<I", cpu.mem_read(0x203B5B48, 4))[0]
        pending = struct.unpack("<I", cpu.mem_read(0x203B5B34, 4))[0]
        assert (selected, pending) == ((child_queue, 1) if self.parent_priority < 190 else (parent_queue, 0))
        return struct.unpack("<I", cpu.mem_read(selected, 4))[0], bool(pending)

    def child_registers(self) -> tuple[int, int, int, int, int]:
        """Read the PC, SP, LR, R4 and R5 written by the child-frame services."""
        # Mirror the chosen task and shared address space for subsequent admitted services.
        assert self.cpu.mem_read(0x203B5B34, 4) == struct.pack("<I", 1)
        self.cpu.mem_write(0x203B5B34, bytes(4))
        self.parent_request = bytes(self.cpu.mem_read(0x203B5B40, 4))
        self.cpu.mem_write(0x203B5B4C, struct.pack("<I", self.child))
        self.cpu.mem_write(self.child + 0x78, struct.pack("<I", self.space))
        saved = self.cpu.context_save()
        self.cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
        self.cpu.reg_write(UC_ARM_REG_R6, 0x203B5B30)
        self.cpu.reg_write(UC_ARM_REG_R7, self.child)
        self.cpu.emu_start(0x2009F05C, 0x2009F070, count=8)
        assert self.cpu.reg_read(UC_ARM_REG_PC) == 0x2009F070
        assert self.cpu.mem_read(0x203B5B40, 4) == struct.pack("<I", self.companion)
        self.cpu.context_restore(saved)
        lr, sp, entry = struct.unpack("<III", self.cpu.mem_read(self.child + 0x14, 12))
        r4, r5 = struct.unpack("<II", self.cpu.mem_read(self.child + 0x38, 8))
        return entry, sp, lr, r4, r5

    def allocate_child_object(self, handle: int) -> int:
        """Run the child’s observed operation 63 on the remaining slot in its address space."""
        cpu = self.cpu
        assert handle == self.handle + 3
        record = self.companion + 192
        assert cpu.mem_read(self.space + 0x34, 4) == struct.pack("<I", record)
        assert cpu.mem_read(self.child + 0x12c, 4) == bytes(4)
        output = 0x10118
        stack = cpu.reg_read(UC_ARM_REG_SP) - 8
        cpu.mem_write(stack, struct.pack("<I", output))
        cpu.mem_write(output, bytes.fromhex("cccccccc"))
        cpu.reg_write(UC_ARM_REG_SP, stack)
        cpu.reg_write(UC_ARM_REG_R0, 0x10800)
        cpu.reg_write(UC_ARM_REG_R1, 2)
        cpu.reg_write(UC_ARM_REG_R2, 0)
        cpu.reg_write(UC_ARM_REG_R3, 0)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(self.child_allocator, 0x11000, count=1024)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.reg_read(UC_ARM_REG_SP) == stack
        cpu.reg_write(UC_ARM_REG_SP, stack + 8)
        assert cpu.mem_read(record, 4) == struct.pack("<I", handle << 6 | 5)
        assert cpu.mem_read(record + 0x1c, 1) == bytes([76])
        assert cpu.mem_read(record + 0x23, 1) == bytes([2])
        assert cpu.mem_read(self.child + 0x12c, 4) == struct.pack("<I", record)
        assert cpu.mem_read(self.space + 0x34, 4) == bytes(4)
        published = struct.unpack("<I", cpu.mem_read(output, 4))[0]
        assert published == handle
        return published

    def submit_peer_request(self, peer_handle: int, argument: int) -> None:
        """Follow the observed child request to its parent-created peer."""
        assert peer_handle == self.handle + 2
        cpu = self.cpu
        peer = self.companion + 128
        request = peer + 64
        assert cpu.mem_read(peer + 12, 4) == bytes(4)
        cpu.reg_write(UC_ARM_REG_R0, request)
        cpu.reg_write(UC_ARM_REG_R1, peer_handle)
        cpu.reg_write(UC_ARM_REG_R2, argument)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(self.peer_request, 0x11000, count=2048)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(peer + 12, 4) == struct.pack("<I", request)
        assert cpu.mem_read(request + 0x24, 8) == struct.pack("<II", argument, 190)
        assert cpu.mem_read(request + 0x3c, 4) == struct.pack("<I", (peer + 12) | 1)

    def wait_for_child_event(self) -> int:
        """Execute the empty-event wait and identify the next task from the native queue."""
        cpu = self.cpu
        assert cpu.mem_read(0x203B5B34, 4) == bytes(4)
        assert cpu.mem_read(self.child + 0x120, 4) == bytes(4)
        assert cpu.mem_read(0x203B5B40, 4) == struct.pack("<I", self.companion)
        output = 0x10120
        sentinel = bytes.fromhex("ccccccccdddddddd")
        cpu.mem_write(output, sentinel)
        cpu.reg_write(UC_ARM_REG_R0, self.space + 0x200)
        cpu.reg_write(UC_ARM_REG_R1, 1)
        cpu.reg_write(UC_ARM_REG_R2, output)
        cpu.reg_write(UC_ARM_REG_R3, output + 4)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(self.wait_request, 0x11000, count=2048)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(output, 8) == sentinel
        assert cpu.mem_read(self.child + 0x158, 4) == struct.pack("<I", 21)
        queue = struct.unpack("<I", cpu.mem_read(0x203B5B48, 4))[0]
        parent = struct.unpack("<I", cpu.mem_read(queue, 4))[0]
        assert parent == 0x10400 and cpu.mem_read(0x203B5B34, 4) == struct.pack("<I", 1)
        assert self.parent_request is not None
        # The application switch restores the original parent fixture bookkeeping.
        cpu.mem_write(0x203B5B4C, struct.pack("<I", parent))
        cpu.mem_write(0x203B5B40, self.parent_request)
        cpu.mem_write(0x203B5B34, bytes(4))
        return parent
