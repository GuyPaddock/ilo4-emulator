"""Exercise HEALTH's first child companion publication and lookup in the stock kernel."""

import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE, Uc
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_SPSR, UC_ARM_REG_R4, UC_ARM_REG_R11, UC_ARM_REG_R12, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_SP)


def enter_task_supervisor(cpu: Uc, guest: Uc) -> tuple[int, int, int, int, int]:
    """Model ARM exception entry for the current partition task at its stopped syscall."""
    task = struct.unpack("<I", cpu.mem_read(0x203b5b4c, 4))[0]
    user_pc = guest.reg_read(UC_ARM_REG_PC)
    user_sp = guest.reg_read(UC_ARM_REG_SP)
    user_lr = guest.reg_read(UC_ARM_REG_LR)
    # The application fixture runs ARM code with supervisor defaults. Model user entry.
    status = guest.reg_read(UC_ARM_REG_CPSR)
    if status & 31 != 16:
        status = (status & 0xf0000000) | 0x10
    cpu.reg_write(UC_ARM_REG_CPSR, 0x1f)
    for reg in (*range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1), UC_ARM_REG_SP, UC_ARM_REG_LR):
        cpu.reg_write(reg, guest.reg_read(reg))
    cpu.reg_write(UC_ARM_REG_CPSR, 0x93)
    cpu.reg_write(UC_ARM_REG_SPSR, status)
    cpu.reg_write(UC_ARM_REG_LR, user_pc)
    cpu.mem_write(0x200c2eb4, struct.pack("<I", task))
    cpu.mem_protect(0x200c2000, 4096, 3)
    return task, user_pc, user_sp, user_lr, status


class ChildAssociation:
    """Retain the modeled allocation and stock list state for one libc child."""

    def __init__(self, cpu: Uc, kernel: bytes, child: int, linked: bool, parent_priority: int = 255,
                 initial_handle: int = 7, map_child_stack: bool = True, object_limit: int = 291) -> None:
        """Use the existing child machine and select the missing-link control when requested."""
        self.cpu = cpu
        self.suspensions: list[dict[str, int]] = []
        self.parent_request: bytes | None = None
        self.parent_priority = parent_priority
        self.child = child
        self.linked = linked
        self.task_object = 0
        self.handle = 0
        self.companion = 0
        assert initial_handle in (7, 8)
        self.map_child_stack = map_child_stack
        self.initial_handle = initial_handle  # Two modeled slots test sensitivity to boot numbering.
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
        self.semaphore_allocator, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 93)
        assert (self.semaphore_allocator, adapter, kind) == (0x200AE594, 7, 3)
        self.peer_request, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 59)
        assert (self.peer_request, adapter, kind) == (0x200A44D4, 2, 5)
        self.submit_message, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 152)
        assert (self.submit_message, adapter, kind) == (0x200A4BD4, 2, -1)
        self.wait_request, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 56)
        assert (self.wait_request, adapter, kind) == (0x200A5948, 23, 3)
        self.parent_field_setter, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 111)
        assert (self.parent_field_setter, adapter, kind) == (0x200AB48C, 5, 6)
        self.request_status, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 64)
        assert (self.request_status, adapter, kind) == (0x200A4480, 7, 5)
        self.finish_request, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 66)
        assert (self.finish_request, adapter, kind) == (0x200A5318, 22, 5)
        self.stack_setter, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 105)
        assert (self.stack_setter, adapter, kind) == (0x200AC778, 2, 6)
        self.stack_getter, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 104)
        assert (self.stack_getter, adapter, kind) == (0x200AC7C0, 6, 6)
        self.reference_query, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 188)
        assert (self.reference_query, adapter, kind) == (0x200A61D4, 7, -1)
        self.activate, adapter, kind, _ = struct.unpack_from("<IhbB", kernel, 0xBCFB4 + 8 * 54)
        assert self.activate == 0x200AC68C and kind == 6
        cpu.mem_map(self.space, 6 * 4096, 3)

        # Direct local slots precede the five pages of dynamic records.
        self.direct_count = 21
        assert 291 <= object_limit <= self.direct_count + 5 * 64
        self.object_limit = object_limit
        self.direct_base = self.space + 0x200
        page_table = self.space + 0x100
        cpu.mem_write(self.space + 8, struct.pack("<I", 1))
        cpu.mem_write(self.space + 0x38, struct.pack("<5I", self.object_limit, self.direct_base, self.direct_count, page_table, 2))
        cpu.mem_write(self.space + 0x54, struct.pack("<I", 6))
        cpu.mem_write(page_table, struct.pack("<5I", *(self.page + i * 4096 for i in range(5))))
        cpu.mem_write(0x203B5B50, struct.pack("<I", self.space))
        task_object = self.direct_base + 3 * 64
        cpu.mem_write(task_object, struct.pack("<I", 4 << 6 | 6))
        cpu.mem_write(task_object + 16, struct.pack("<I", 0x10400))
        cpu.mem_write(0x10400 + 0x88, struct.pack("<I", task_object))
        cpu.mem_write(0x10400 + 0x158, struct.pack("<I", 4))
        self.initialize_parent_priority(0x10400)
        record = self.construct_companion(0x10400, self.initial_handle)
        # Initial dispatch precedes application entry in this fixture.
        cpu.mem_write(0x203B5B40, struct.pack("<I", record))
        cpu.mem_write(0x203B5B34, bytes(4))
        cpu.mem_write(0x10400 + 0x158, bytes(4))

    def initialize_parent_stack(self, lower: int, upper: int) -> None:
        """Populate the modeled initial stack fields with the admitted stock setter."""
        cpu = self.cpu
        saved = cpu.context_save()
        cpu.reg_write(UC_ARM_REG_R0, self.direct_base + 3 * 64)
        cpu.reg_write(UC_ARM_REG_R1, lower)
        cpu.reg_write(UC_ARM_REG_R2, upper)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(self.stack_setter, 0x11000, count=128)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(0x10400 + 0x1ec, 8) == struct.pack("<II", lower, upper)
        cpu.context_restore(saved)

    def initialize_parent_priority(self, parent: int) -> None:
        """Apply the constructor's scheduling arguments to the unqueued initial task."""
        cpu = self.cpu
        saved = cpu.context_save()
        stack = 0x11f00
        cpu.reg_write(UC_ARM_REG_SP, stack)
        cpu.reg_write(UC_ARM_REG_R5, parent)
        cpu.mem_write(stack + 0x40, struct.pack("<II", self.parent_priority, 1))
        assert cpu.mem_read(parent + 0xa0, 8) == bytes(8)
        cpu.emu_start(0x200AB270, 0x200AB294, count=512)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200AB294
        for offset, value in ((0x90, self.parent_priority), (0xac, self.parent_priority),
                              (0x98, 1), (0xbc, 1)):
            assert cpu.mem_read(parent + offset, 4) == struct.pack("<I", value)
        cpu.context_restore(saved)

    def create(self, task: int, handle: int) -> None:
        """Construct the child's companion in the same namespace as its parent."""
        assert (task, handle) == (276, 277) and self.handle == 0
        self.handle = handle
        self.task_object = self.supply_free_slot(task)
        cpu = self.cpu
        saved = cpu.context_save()
        cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
        cpu.reg_write(UC_ARM_REG_R5, self.child)
        cpu.reg_write(UC_ARM_REG_R9, self.space)
        cpu.reg_write(UC_ARM_REG_R0, self.space)
        cpu.reg_write(UC_ARM_REG_R2, 0x10100)
        cpu.emu_start(0x200ab1d0, 0x200ab1e8, count=512)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200ab1e8
        assert cpu.mem_read(0x10100, 4) == struct.pack("<I", task)
        assert cpu.mem_read(self.child + 0x88, 4) == struct.pack("<I", self.task_object)
        assert cpu.mem_read(self.task_object + 16, 4) == struct.pack("<I", self.child)
        cpu.context_restore(saved)
        self.companion = self.construct_companion(self.child, handle)
        # Keep one free list for allocations made after the first child exists.
        free = [self.companion + i * 64 for i in range(1, self.object_limit - handle + 1)]
        cpu = self.cpu
        for i, record in enumerate(free):
            cpu.mem_write(record, struct.pack("<I", (handle + i + 1) << 6))
            cpu.mem_write(record + 16, struct.pack("<II", free[(i + 1) % len(free)], free[i - 1]))
        self.cpu.mem_write(self.space + 0x34, struct.pack("<I", free[0]))

    def supply_free_slot(self, handle: int) -> int:
        """Make the next modeled allocation slot available to the native constructor."""
        cpu = self.cpu
        index = handle - 1
        if index < self.direct_count:
            record = self.direct_base + 64 * index
        else:
            record = self.page + 64 * (index - self.direct_count)
        assert cpu.mem_read(self.space + 0x34, 4) == bytes(4)
        cpu.mem_write(record, struct.pack("<I", handle << 6))
        cpu.mem_write(record + 16, struct.pack("<II", record, record))
        cpu.mem_write(self.space + 0x34, struct.pack("<I", record))
        return record

    def construct_companion(self, task: int, handle: int) -> int:
        """Execute the native allocation and linking tail with one modeled free slot."""
        cpu = self.cpu
        record = self.supply_free_slot(handle)
        saved = cpu.context_save()
        stack = 0x11F00
        cpu.reg_write(UC_ARM_REG_SP, stack)
        cpu.reg_write(UC_ARM_REG_R5, task)
        cpu.reg_write(UC_ARM_REG_R9, self.space)
        cpu.mem_write(stack + 16, struct.pack("<I", 0x10100))
        cpu.emu_start(0x200AB368, 0x200AB3A4, count=3000)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x200AB3A4
        assert cpu.mem_read(0x10100, 4) == struct.pack("<I", handle)
        assert cpu.mem_read(task + 0x124, 4) == struct.pack("<I", record)
        assert cpu.mem_read(task + 0x118, 4) == struct.pack("<I", record)
        assert cpu.mem_read(record + 0x1c, 1) == bytes([71])
        cpu.context_restore(saved)
        return record

    def query_initial_companion(self) -> tuple[int, int]:
        """Check missing, unresolvable and published list heads on initial-task lookup."""
        cpu = self.cpu
        task_object = self.direct_base + 3 * 64
        head = 0x10400 + 0x124
        record = struct.unpack("<I", cpu.mem_read(head, 4))[0]
        identity = bytes(cpu.mem_read(record, 4))
        assert identity == struct.pack("<I", self.initial_handle << 6 | 5)
        sentinel = 0xCAD0CAFE
        for pointer, header, status in ((0, identity, 224), (record, bytes(4), 2), (record, identity, 0)):
            cpu.mem_write(head, struct.pack("<I", pointer))
            cpu.mem_write(record, header)
            cpu.mem_write(0x10104, struct.pack("<I", sentinel))
            cpu.reg_write(UC_ARM_REG_R0, task_object)
            cpu.reg_write(UC_ARM_REG_R1, 0)
            cpu.reg_write(UC_ARM_REG_R2, 0x10104)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(self.target, 0x11000, count=1024)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == status
            value = struct.unpack("<I", cpu.mem_read(0x10104, 4))[0]
            assert value == (sentinel if status else self.initial_handle)
        return status, value

    def query(self) -> tuple[int, int]:
        """Execute operation 116 and check the output word and status independently."""
        cpu = self.cpu
        if not self.linked:
            # Remove just the list head for the counterfactual failure path.
            cpu.mem_write(self.child + 0x124, bytes(4))
        for initial in (0xCAD0CAFE, 0):
            cpu.mem_write(0x10104, struct.pack("<I", initial))
            cpu.reg_write(UC_ARM_REG_R0, self.task_object)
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
        cpu.reg_write(UC_ARM_REG_R0, self.task_object)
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
        cpu.reg_write(UC_ARM_REG_R0, self.task_object)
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
        """Consume two consecutive slots of the shared free list using the ordinary stock pair allocator."""
        cpu = self.cpu
        assert self.handle < handles[0] < handles[1] < 291 and handles[1] == handles[0] + 1
        first = self.companion + 64 * (handles[0] - self.handle)
        second = first + 64
        third = second + 64
        descriptor = self.direct_base
        assert cpu.mem_read(0x10478, 4) == struct.pack("<I", self.space)
        assert cpu.mem_read(self.space + 0x34, 4) == struct.pack("<I", first)
        cpu.mem_write(descriptor, struct.pack("<I", 1 << 6 | 3))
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
        for record, other, handle in ((first, second, handles[0]), (second, first, handles[1])):
            assert cpu.mem_read(record, 4) == struct.pack("<I", handle << 6 | 2)
            assert cpu.mem_read(record + 16, 8) == struct.pack("<II", other, 0)
        result = struct.unpack("<II", cpu.mem_read(output, 8))
        assert result == handles
        return result

    def allocate_semaphore(self, handle: int) -> None:
        """Allocate the parent's post-activation semaphore from the persistent kernel free list."""
        cpu = self.cpu
        record = self.companion + 64 * (handle - self.handle)
        assert cpu.mem_read(self.space + 0x34, 4) == struct.pack("<I", record)
        cpu.reg_write(UC_ARM_REG_R0, self.direct_base)
        cpu.reg_write(UC_ARM_REG_R1, 0x10110)
        cpu.reg_write(UC_ARM_REG_LR, 0x11000)
        cpu.emu_start(self.semaphore_allocator, 0x11000, count=256)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert cpu.mem_read(0x10110, 4) == struct.pack("<I", handle)
        assert cpu.mem_read(record, 4) == struct.pack("<I", handle << 6 | 9)
        assert cpu.mem_read(record + 0x18, 4) == struct.pack("<I", 2)

    def activate_child(self) -> tuple[int, bool]:
        """Activate the child and return the ready-queue head and reschedule flag."""
        cpu = self.cpu
        task_object = self.task_object
        assert cpu.mem_read(task_object + 16, 4) == struct.pack("<I", self.child)
        # The stock class-six constructor sets the reciprocal pointer at 0x200ab1e4.
        assert cpu.mem_read(self.child + 0x88, 4) == struct.pack("<I", task_object)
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
        assert cpu.mem_read(parent + 0xac, 4) == struct.pack("<I", self.parent_priority)
        assert cpu.mem_read(parent + 0xbc, 4) == struct.pack("<I", 1)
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
        assert self.handle < handle < 291
        record = self.companion + (handle - self.handle) * 64
        assert cpu.mem_read(self.space + 0x34, 4) == struct.pack("<I", record)
        assert cpu.mem_read(self.child + 0x12c, 4) == bytes(4)
        output = 0x10118
        stack = cpu.reg_read(UC_ARM_REG_SP) - 8
        cpu.mem_write(stack, struct.pack("<I", output))
        cpu.mem_write(output, bytes.fromhex("cccccccc"))
        cpu.reg_write(UC_ARM_REG_SP, stack)
        cpu.reg_write(UC_ARM_REG_R0, self.task_object)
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
        assert cpu.mem_read(self.space + 0x34, 4) == struct.pack("<I", record + 64)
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

    def enter_supervisor(self, guest: Uc) -> tuple[int, int, int, int, int]:
        """Supply architectural exception entry using the stopped HEALTH register file."""
        cpu = self.cpu
        if not self.suspensions:
            cpu.mem_map(0xa0003000, 4096, 3)
        return enter_task_supervisor(cpu, guest)

    def suspend_call(self, guest: Uc, handler: int) -> int:
        """Enter the normal SVC vector and preserve the stock reschedule frame."""
        cpu = self.cpu
        saved = cpu.context_save()
        task, user_pc, user_sp, user_lr, status = self.enter_supervisor(guest)
        try:
            cpu.emu_start(0x20001008, handler, count=1024)
            assert cpu.reg_read(UC_ARM_REG_PC) == handler
            assert cpu.mem_read(task + 0x14, 16) == struct.pack("<4I", user_lr, user_sp, user_pc, status)
            cpu.emu_start(handler, 0x200b0a00, count=4096)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x200b0a00
            assert cpu.mem_read(0x203b5b34, 4) == struct.pack("<I", 1)
            saved_r0 = struct.unpack("<I", cpu.mem_read(task, 4))[0]
            for reg in range(UC_ARM_REG_R4, UC_ARM_REG_R11 + 1):
                if reg not in (UC_ARM_REG_R5, UC_ARM_REG_R6):
                    assert cpu.mem_read(task + 0x38 + 4 * (reg - UC_ARM_REG_R4), 4) == struct.pack(
                        "<I", guest.reg_read(reg))
            self.suspensions.append(dict(task=task, operation=guest.reg_read(UC_ARM_REG_R1),
                                         saved_r0=saved_r0, pc=user_pc, sp=user_sp, lr=user_lr))
        finally:
            cpu.mem_protect(0x200c2000, 4096, 5)
            cpu.context_restore(saved)
        return saved_r0

    def wait_for_child_event(self, guest: Uc | None = None) -> int:
        """Execute the empty-event wait and identify the next task from the native queue."""
        cpu = self.cpu
        assert cpu.mem_read(0x203B5B34, 4) == bytes(4)
        assert cpu.mem_read(self.child + 0x120, 4) == bytes(4)
        assert cpu.mem_read(0x203B5B40, 4) == struct.pack("<I", self.companion)
        output = 0x10120
        sentinel = bytes.fromhex("ccccccccdddddddd")
        cpu.mem_write(output, sentinel)
        if guest is None:
            cpu.reg_write(UC_ARM_REG_R0, self.space + 0x200)
            cpu.reg_write(UC_ARM_REG_R1, 1)
            cpu.reg_write(UC_ARM_REG_R2, output)
            cpu.reg_write(UC_ARM_REG_R3, output + 4)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(self.wait_request, 0x11000, count=2048)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        else:
            assert self.suspend_call(guest, self.wait_request) == 0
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

    def trace_parent_message(self, packet: int, option: int, child_waiting: bool, guest: Uc | None = None) -> dict[str, int]:
        """Execute message selection up to the queued-recipient or empty-peer branch."""
        cpu = self.cpu
        sender = self.companion + 64
        peer = sender + 64
        queued = peer + 64 if child_waiting else 0
        assert cpu.mem_read(sender + 16, 4) == struct.pack("<I", peer)
        assert cpu.mem_read(peer + 12, 4) == struct.pack("<I", queued)
        branch = 0x200A4DDC if child_waiting else 0x200A4D14
        active = struct.unpack("<I", cpu.mem_read(0x10400 + 0x124, 4))[0]
        if guest is None:
            cpu.reg_write(UC_ARM_REG_R0, sender)
            cpu.reg_write(UC_ARM_REG_R1, packet)
            cpu.reg_write(UC_ARM_REG_R2, option)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(self.submit_message, branch, count=256)
            assert cpu.reg_read(UC_ARM_REG_PC) == branch and cpu.reg_read(UC_ARM_REG_R7) == peer
            assert cpu.mem_read(active + 0x24, 4) == struct.pack("<I", packet)
            if child_waiting:
                assert cpu.reg_read(UC_ARM_REG_R6) == queued
                assert cpu.mem_read(peer + 12, 4) == cpu.mem_read(queued + 0x3c, 4) == bytes(4)
            # Caller buffers are on the application machine. Stop if this schedule tries
            # to transfer them synchronously before a shared packet model is available.
            def stop_at_transfer(machine: Uc, pc: int, size: int, data: object) -> None:
                """Leave any unexpected synchronous transfer at its entry."""
                machine.emu_stop()

            hook = cpu.hook_add(UC_HOOK_CODE, stop_at_transfer, begin=0x200A3524, end=0x200A3524)
            try:
                cpu.emu_start(branch, 0x11000, count=2048)
            finally:
                cpu.hook_del(hook)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
            status = cpu.reg_read(UC_ARM_REG_R0)
        else:
            status = self.suspend_call(guest, self.submit_message)
        if child_waiting:
            assert status == 49
            assert cpu.mem_read(queued + 0x28, 4) == struct.pack("<I", active)
            assert cpu.mem_read(active + 0x28, 4) == struct.pack("<I", queued)
        else:
            assert status == 58
            assert cpu.mem_read(peer + 12, 4) == struct.pack("<I", active)
            assert cpu.mem_read(0x10400 + 0x158, 4) == struct.pack("<I", 21)
        queue = struct.unpack("<I", cpu.mem_read(0x203B5B48, 4))[0]
        assert cpu.mem_read(0x203B5B34, 4) == struct.pack("<I", 1)
        assert cpu.mem_read(queue, 4) == struct.pack("<I", self.child)
        return dict(branch=branch, queued_record=queued, handler_status=status, selected_task=self.child)

    def dispatch_matched_request(self, receiver: int) -> dict[str, int]:
        """Dispatch the selected task's side of the matched message."""
        cpu = self.cpu
        queue = struct.unpack("<I", cpu.mem_read(0x203B5B48, 4))[0]
        selected = struct.unpack("<I", cpu.mem_read(queue, 4))[0]
        assert selected in (0x10400, self.child) and cpu.mem_read(0x203B5B34, 4) == struct.pack("<I", 1)
        sender = struct.unpack("<I", cpu.mem_read(receiver + 0x28, 4))[0]
        assert sender and cpu.mem_read(sender + 0x28, 4) == struct.pack("<I", receiver)
        # Model the outer scheduler's selected-task publication and inactive trace option.
        cpu.mem_write(0x203B5B4C, struct.pack("<I", selected))
        cpu.reg_write(UC_ARM_REG_R7, selected)
        cpu.reg_write(UC_ARM_REG_R6, 0x203B5B30)
        cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
        cpu.mem_write(0x11f08, bytes(4))
        cpu.emu_start(0x2009F05C, 0x200A3524, count=160)
        target = cpu.reg_read(UC_ARM_REG_PC)
        assert target == 0x200A3524
        assert cpu.reg_read(UC_ARM_REG_R0) == sender and cpu.reg_read(UC_ARM_REG_R1) == receiver
        active = receiver if selected == self.child else sender
        assert cpu.mem_read(0x203B5B40, 4) == struct.pack("<I", active)
        return dict(selected_task=selected, entry=target, caller=cpu.reg_read(UC_ARM_REG_LR) - 4,
                    sender_record=sender, receiver_record=receiver)

    def transfer_descriptor(self, guest: Uc, parent_bounds: tuple[int, int],
                            child_bounds: tuple[int, int]) -> dict[str, int | list[int]]:
        """Run the dispatcher's first descriptor transfer against both stopped application stacks."""
        cpu = self.cpu
        sender, receiver = (cpu.reg_read(reg) for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1))
        source, target = (struct.unpack("<I", cpu.mem_read(record + 0x24, 4))[0]
                          for record in (sender, receiver))
        assert parent_bounds[0] <= source <= parent_bounds[1] - 16
        assert child_bounds[0] <= target <= child_bounds[1] - 16
        page = child_bounds[0] & ~4095
        assert page == parent_bounds[1] and child_bounds[1] <= page + 4096
        cpu.mem_map(page, 4096, 3)
        table = struct.unpack("<I", cpu.mem_read(self.space + 0x64, 4))[0]
        slot = table + 4 * (page >> 12)
        assert cpu.mem_read(slot, 4) == bytes(4)
        if self.map_child_stack:
            cpu.mem_write(slot, struct.pack("<I", page | 0xffe))
        for lower, upper in (parent_bounds, child_bounds):
            cpu.mem_write(lower, bytes(guest.mem_read(lower, upper - lower)))

        writes: list[int] = []

        def record_write(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Record each application word touched during the native transfer."""
            assert size == 4 and target <= address <= target + 12
            writes.append(address)

        hook = cpu.hook_add(UC_HOOK_MEM_WRITE, record_write, begin=parent_bounds[0], end=page + 4095)
        continuation = cpu.reg_read(UC_ARM_REG_LR)
        assert continuation in (0x2009F200, 0x2009F294)
        try:
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x200A3524
            cpu.emu_start(0x200A3524, continuation, count=20000)
        finally:
            cpu.hook_del(hook)
        assert cpu.reg_read(UC_ARM_REG_PC) == continuation
        status = cpu.reg_read(UC_ARM_REG_R0)
        assert status == 0xffffffff
        offset = 16 if self.map_child_stack else 0
        assert writes == ([target + 4, target + 8, target + 12] if self.map_child_stack else [])
        for record, pointer in ((sender, source), (receiver, target)):
            assert cpu.mem_read(record + 0x24, 4) == struct.pack("<I", pointer + offset)
        for address in writes:
            guest.mem_write(address, bytes(cpu.mem_read(address, 4)))
        for lower, upper in (parent_bounds, child_bounds):
            assert guest.mem_read(lower, upper - lower) == cpu.mem_read(lower, upper - lower)
        words = list(struct.unpack("<4I", guest.mem_read(target, 16)))
        assert words == ([0, 1, 0, 1] if self.map_child_stack else [0, 0, 0, 0])
        cpu.emu_start(continuation, 0x2009EEAC, count=128)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009EEAC
        assert cpu.reg_read(UC_ARM_REG_R0) == 0x203B6694
        return dict(source=source, destination=target, writes=writes, destination_words=words,
                    cursor_advance=offset, helper_result=status, scheduler_pc=cpu.reg_read(UC_ARM_REG_PC))

    def compare_scheduler_modes(self) -> dict[str, list[int]]:
        """Probe both scheduler branches from the same post-transfer state and restore it."""
        cpu = self.cpu
        saved = cpu.context_save()
        stack = bytes(cpu.mem_read(0x11000, 4096))
        outcomes: dict[str, list[int]] = {}
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009EEAC
        cpu.mem_map(0x203B6000, 4096, 3)
        writes: list[int] = []
        reads: list[int] = []

        def observe_write(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Track all stores so a probe cannot silently change a persistent kernel object."""
            writes.append(address)
            assert 0x11000 <= address <= 0x12000 - size

        def observe_read(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Identify the modeled scheduler inputs read from the temporary page."""
            reads.append(address)
            assert size == 4

        reader = cpu.hook_add(UC_HOOK_MEM_READ, observe_read, begin=0x203B6000, end=0x203B6FFF)
        writer = cpu.hook_add(UC_HOOK_MEM_WRITE, observe_write)
        try:
            for mode in (0, 1):
                cpu.context_restore(saved)
                cpu.mem_write(0x11000, stack)
                cpu.mem_write(0x203B6694, struct.pack("<I", mode))
                reads.clear()
                writes.clear()
                cpu.emu_start(0x2009EEAC, 0x20015BEC, count=128)
                assert cpu.reg_read(UC_ARM_REG_PC) == 0x20015BEC and writes
                selected = cpu.reg_read(UC_ARM_REG_R7)
                priority = cpu.reg_read(UC_ARM_REG_R0)
                if mode:
                    assert reads == [0x203B6694, 0x203B6650]
                    assert selected == priority == 0
                else:
                    queue = struct.unpack("<I", cpu.mem_read(0x203B5B48, 4))[0]
                    assert reads == [0x203B6694]
                    assert cpu.mem_read(queue, 4) == struct.pack("<I", selected)
                    assert cpu.mem_read(selected + 0x90, 4) == struct.pack("<I", priority)
                outcomes[str(mode)] = [selected, priority]
        finally:
            cpu.hook_del(writer)
            cpu.hook_del(reader)
            cpu.mem_unmap(0x203B6000, 4096)
            cpu.mem_write(0x11000, stack)
            cpu.context_restore(saved)
        return outcomes

    def transfer_remaining_descriptors(self, guest: Uc, sender_buffer: int, receiver_buffer: int,
                                       parent_stack: tuple[int, int], child_stack: tuple[int, int]) -> dict:
        """Run an exploratory idle-scheduler continuation on the same matched message."""
        cpu = self.cpu
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009EEAC
        # Retain startup zeros in the selector, alternate queue, bitmap and pending lists.
        cpu.mem_map(0x203b6000, 4096, 3)
        cpu.mem_map(0x20128000, 8192, 3)
        cpu.mem_protect(0x200be000, 4096, 3)
        data_before = bytes(cpu.mem_read(0x200be000, 4096))
        stores: list[int] = []
        thresholds: list[tuple[int, int]] = []

        def record_store(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Bound shared application writes and stores into initialized kernel data."""
            if 0x200be000 <= address < 0x200bf000:
                assert size == 4 and address in (0x200be88c, 0x200be890)
                thresholds.append((address, value))
            elif parent_stack[0] <= address < child_stack[1]:
                assert size == 4 and receiver_buffer + 16 <= address <= receiver_buffer + 108
                stores.append(address)

        hook = cpu.hook_add(UC_HOOK_MEM_WRITE, record_store)
        try:
            cpu.emu_start(0x2009EEAC, 0x2009F380, count=30000)
        finally:
            cpu.hook_del(hook)
            cpu.mem_protect(0x200be000, 4096, 5)
        assert cpu.reg_read(UC_ARM_REG_PC) == 0x2009F380 and cpu.reg_read(UC_ARM_REG_R7) == self.child
        data_after = cpu.mem_read(0x200be000, 4096)
        assert data_after[:0x88c] == data_before[:0x88c] and data_after[0x894:] == data_before[0x894:]
        for address in sorted(set(stores)):
            guest.mem_write(address, bytes(cpu.mem_read(address, 4)))
        for lower, upper in (parent_stack, child_stack):
            assert guest.mem_read(lower, upper - lower) == cpu.mem_read(lower, upper - lower)
        source = list(struct.iter_unpack("<4I", guest.mem_read(sender_buffer, 112)))
        rows = list(struct.iter_unpack("<4I", guest.mem_read(receiver_buffer, 112)))
        assert [row[0] for row in rows] == [0, 3, 3, 3, 3, 67, 128]
        assert [row[3] for row in rows] == [1, 1, 1, 1, 1, 1, 0]
        bindings = []
        for sent, received in zip(source[1:5], rows[1:5], strict=True):
            handle = received[1]
            record = self.companion + 64 * (handle - self.handle)
            assert cpu.mem_read(record, 4) == struct.pack("<I", handle << 6 | 1)
            target = struct.unpack("<I", cpu.mem_read(record + 0x20, 4))[0]
            identity = struct.unpack("<I", cpu.mem_read(target, 4))[0]
            assert identity >> 6 == sent[1]
            bindings.append((handle, sent[1]))
        assert [handle for handle, _ in bindings] == [286, 287, 288, 289]
        return dict(selected_task=self.child, bindings=bindings, rows=rows, threshold_stores=thresholds,
                    application_stores=stores, scheduler_pc=cpu.reg_read(UC_ARM_REG_PC))

    def complete_task_call(self, guest: Uc, handler: int, *, admitted: bool = True) -> dict[str, int]:
        """Run the current task's synchronous service through return to its user continuation."""
        cpu = self.cpu
        task, pc, sp, lr, status = self.enter_supervisor(guest)
        assert task in (0x10400, self.child) and status & 31 == 16
        entries: list[int] = []
        queried: list[tuple[int, int]] = []

        def observe_handler(machine: Uc, address: int, size: int, data: object) -> None:
            """Verify the supervisor dispatch reaches the requested service once."""
            entries.append(address)
            if handler == self.reference_query:
                record = machine.reg_read(UC_ARM_REG_R0)
                assert record == self.direct_base + 3 * 64
                flags, value = struct.unpack("<II", machine.mem_read(record + 8, 8))
                assert flags & 0x04000000 and value in (1, 3)
                queried.append((record, value))

        hook = cpu.hook_add(UC_HOOK_CODE, observe_handler, begin=handler, end=handler)
        try:
            cpu.emu_start(0x20001008, pc, count=4096)
            assert entries == ([handler] if admitted else [])
            for record, value in queried:
                assert cpu.mem_read(record + 12, 4) == bytes(4) and cpu.reg_read(UC_ARM_REG_R3) == value
            assert cpu.reg_read(UC_ARM_REG_PC) == pc and cpu.reg_read(UC_ARM_REG_CPSR) == status
            assert cpu.reg_read(UC_ARM_REG_SP) == sp and cpu.reg_read(UC_ARM_REG_LR) == lr
        finally:
            cpu.hook_del(hook)
            cpu.mem_protect(0x200c2000, 4096, 5)
        for reg in range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1):
            guest.reg_write(reg, cpu.reg_read(reg))
        return dict(status=cpu.reg_read(UC_ARM_REG_R0), r3=cpu.reg_read(UC_ARM_REG_R3),
                    r5=cpu.reg_read(UC_ARM_REG_R5))

    def initialize_retry_clock(self, record: int, *, set_epoch: bool) -> int:
        """Run board clock registration against simulated MMIO and attach a modeled local clock."""
        cpu = self.cpu
        saved = cpu.context_save()
        driver = 0x200ef31c
        backing = driver + 32
        cpu.mem_map(driver & ~4095, 4096, 3)
        cpu.mem_map(0xc0000000, 4096, 3)
        try:
            cpu.reg_write(UC_ARM_REG_R5, 0)
            cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
            cpu.emu_start(0x2001E93C, 0x2001E960, count=50000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x2001E960
            assert cpu.mem_read(0xc0000080, 4) == struct.pack("<I", 1001)
            assert cpu.mem_read(backing, 4) == struct.pack("<I", 7)
            assert cpu.mem_read(backing + 8, 4) == struct.pack("<I", 0x2001680c)
            head = backing + 0x3c
            assert cpu.mem_read(backing + 0x4c, 8) == struct.pack("<II", head, head)
            cpu.reg_write(UC_ARM_REG_R0, backing)
            cpu.reg_write(UC_ARM_REG_R1, record)
            cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(0x200A242C, 0x11000, count=64)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
            assert cpu.mem_read(backing + 0x4c, 8) == struct.pack("<II", record, record)
            assert cpu.mem_read(record + 0x30, 4) == struct.pack("<I", backing)
            if set_epoch:
                setter = struct.unpack("<I", cpu.mem_read(backing + 4, 4))[0]
                assert setter == 0x200168cc
                cpu.mem_write(driver + 0x400, bytes(8))
                cpu.reg_write(UC_ARM_REG_R0, backing)
                cpu.reg_write(UC_ARM_REG_R1, driver + 0x400)
                cpu.reg_write(UC_ARM_REG_LR, 0x11000)
                cpu.emu_start(setter, 0x11000, count=8192)
                assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
                assert cpu.mem_read(driver + 0x7c, 4) == struct.pack("<I", 1)
        finally:
            cpu.context_restore(saved)
        return backing

    def wait_on_retry_timer(self, guest: Uc, handle: int) -> dict[str, int]:
        """Run the parent's timer wait through the scheduler's first user return."""
        cpu = self.cpu
        parent, pc, _, _, _ = self.enter_supervisor(guest)
        assert parent == 0x10400
        page = pc & ~4095
        cpu.mem_map(page, 4096, 5)
        cpu.mem_write(page, bytes(guest.mem_read(page, 4096)))
        records: list[int] = []

        def observe_timer(machine: Uc, address: int, size: int, data: object) -> None:
            """Record the native wait target before scheduler selection."""
            records.append(machine.reg_read(UC_ARM_REG_R0))

        def stop_at_user(machine: Uc, address: int, size: int, data: object) -> None:
            """Preserve the selected context at exception return."""
            machine.emu_stop()

        hooks = [cpu.hook_add(UC_HOOK_CODE, observe_timer, begin=0x200A4E40, end=0x200A4E40),
                 cpu.hook_add(UC_HOOK_CODE, stop_at_user, begin=page, end=page + 4095)]
        cpu.mem_protect(0x200be000, 4096, 3)
        try:
            cpu.emu_start(0x20001008, 0, count=12000)
        finally:
            for hook in hooks:
                cpu.hook_del(hook)
            cpu.mem_unmap(page, 4096)
            for data_page in (0x200be000, 0x200c2000):
                cpu.mem_protect(data_page, 4096, 5)
        assert records == [self.page + (handle - 1 - self.direct_count) * 64]
        selected = struct.unpack("<I", cpu.mem_read(0x203B5B4C, 4))[0]
        user_pc = cpu.reg_read(UC_ARM_REG_PC)
        assert selected == self.child and cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 16
        assert page <= user_pc < page + 4096 and user_pc != pc
        return dict(parent=parent, parent_pc=pc, selected=selected, selected_pc=user_pc)

    def expire_retry_timer(self, handle: int) -> dict:
        """Deliver modeled board interrupts and drain the callback queued by the stock driver."""
        cpu = self.cpu
        saved = cpu.context_save()
        record = self.page + (handle - 1 - self.direct_count) * 64
        backing = struct.unpack("<I", cpu.mem_read(record + 0x30, 4))[0]
        queue = 0x203b5b54
        def wait_state() -> dict[str, int]:
            """Read the saved startup task state and current run queue head."""
            head = struct.unpack("<I", cpu.mem_read(0x203B5B48, 4))[0]
            return dict(task_state=struct.unpack("<I", cpu.mem_read(0x10400 + 0x158, 4))[0],
                        selected=struct.unpack("<I", cpu.mem_read(head, 4))[0] if head else 0)

        before = wait_state()
        snapshots = []
        try:
            assert cpu.mem_read(record + 32, 8) == struct.pack("<II", 0, 0x10000000)
            assert cpu.mem_read(queue, 4) == bytes(4)
            # The IRQ routine consumes a context flag at offset 28. Interrupt entry is modeled.
            context = backing + 0x400
            cpu.mem_write(context, bytes(28) + struct.pack("<I", 1))
            for count in (*range(1000, 62001, 1000), 62499, 62500):
                cpu.mem_write(0xc0000098, struct.pack("<Q", count))
                cpu.reg_write(UC_ARM_REG_SP, 0x11f00)
                cpu.reg_write(UC_ARM_REG_LR, 0x11000)
                cpu.reg_write(UC_ARM_REG_R0, context)
                cpu.emu_start(0x2001E8A8, 0x11000, count=12000)
                assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000
                pending = struct.unpack("<I", cpu.mem_read(queue, 4))[0]
                assert pending == (backing + 0x24 if count == 62500 else 0)
                if count >= 62499:
                    flags = struct.unpack("<I", cpu.mem_read(record + 28, 4))[0]
                    assert flags & 256
                    snapshots.append(dict(counter=count, armed=True, queued=bool(pending)))
            # Invoke the native pending-list drain at a modeled scheduling boundary.
            cpu.reg_write(UC_ARM_REG_R0, queue)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            cpu.emu_start(0x2009EBC0, 0x11000, count=12000)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.mem_read(queue, 4) == bytes(4)
            assert not struct.unpack("<I", cpu.mem_read(record + 28, 4))[0] & 256
            snapshots.append(dict(counter=62500, armed=False, queued=False))
        finally:
            cpu.context_restore(saved)
        return dict(irq_calls=64, snapshots=snapshots, before=before, after=wait_state())

    def query_local_region(self, guest: Uc, handle: int, base: int, length: int,
                           attributes: int | None = None) -> dict[str, int]:
        """Supply the boot-described region binding and execute the stock bounds query."""
        record = self.page + (handle - 1 - self.direct_count) * 64
        end = base + length - 1
        fields = struct.pack("<II", base, end)
        if self.cpu.mem_read(record, 64) == bytes(64):
            self.cpu.mem_write(record, struct.pack("<I", handle << 6 | 4))
            self.cpu.mem_write(record + 24, fields)
            if attributes is not None:
                # Match the indexed virtual-region constructor with modeled attribute input.
                self.cpu.mem_write(record + 16, struct.pack("<II", (attributes << 12) | 11, self.space))
        assert self.cpu.mem_read(record + 24, 8) == fields
        reply = self.complete_task_call(guest, 0x200A8BEC)
        assert (reply["status"], reply["r3"], reply["r5"]) == (0, base, end)
        return reply

    def finish_message(self, guest: Uc, child_request: int) -> dict:
        """Return the last descriptor and follow the stock supervisor to either user's PC."""
        cpu = self.cpu
        record = self.companion + 64 * (child_request - self.handle)
        partner = struct.unpack("<I", cpu.mem_read(record + 0x28, 4))[0]
        assert cpu.mem_read(partner + 0x28, 4) == struct.pack("<I", record)
        source, destination = (struct.unpack("<I", cpu.mem_read(obj + 0x24, 4))[0] for obj in (record, partner))
        assert 0x157084 <= source <= 0x157284 - 16 and 0x152000 <= destination <= 0x157000 - 16
        for address in (source, destination):
            cpu.mem_write(address, bytes(guest.mem_read(address, 16)))
        result = self.schedule_child_call(guest, self.finish_request, record, (source, destination))
        guest.mem_write(destination, bytes(cpu.mem_read(destination, 16)))
        result.update(source_words=list(struct.unpack("<4I", guest.mem_read(source, 16))),
                      returned_words=list(struct.unpack("<4I", guest.mem_read(destination, 16))))
        return result

    def schedule_child_call(self, guest: Uc, handler: int, record: int,
                            buffers: tuple[int, int] | None = None) -> dict:
        """Run the service and native scheduling until the selected application resumes."""
        cpu = self.cpu
        task, pc, sp, lr, status = self.enter_supervisor(guest)
        parent = 0x10400
        parent_pc = struct.unpack("<I", cpu.mem_read(parent + 28, 4))[0]
        assert task == self.child and pc != parent_pc and pc >> 12 == parent_pc >> 12
        code = pc & ~4095
        cpu.mem_map(code, 4096, 5)
        cpu.mem_write(code, bytes(guest.mem_read(code, 4096)))
        stores: list[int] = []
        entries: list[int] = []

        def stop_at_user(machine: Uc, address: int, size: int, data: object) -> None:
            """Stop on the first application instruction after exception return."""
            machine.emu_stop()

        def observe_service(machine: Uc, address: int, size: int, data: object) -> None:
            """Capture the class-five request chosen by the stock dispatcher."""
            entries.append(machine.reg_read(UC_ARM_REG_R0))

        def check_access(machine: Uc, access: int, address: int, size: int, value: int, data: object) -> None:
            """Bound all application data transfers to the coherent descriptor pair."""
            assert buffers is not None and size == 4
            source, destination = buffers
            if access == UC_MEM_WRITE:
                assert destination <= address <= destination + 12
                stores.append(address)
            else:
                assert any(base <= address <= base + 12 for base in (destination, source))

        hooks = [cpu.hook_add(UC_HOOK_CODE, stop_at_user, begin=code, end=code + 4095),
                 cpu.hook_add(UC_HOOK_CODE, observe_service, begin=handler, end=handler),
                 cpu.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, check_access, begin=0x100000, end=0x1fffffff)]
        cpu.mem_protect(0x200be000, 4096, 3)
        try:
            cpu.emu_start(0x20001008, 0, count=10000)
        finally:
            for hook in hooks:
                cpu.hook_del(hook)
            cpu.mem_unmap(code, 4096)
            for page in (0x200be000, 0x200c2000):
                cpu.mem_protect(page, 4096, 5)
        selected = struct.unpack("<I", cpu.mem_read(0x203b5b4c, 4))[0]
        assert entries == [record] and selected in (parent, self.child)
        if selected == parent:
            [parent_call] = [call for call in self.suspensions if call["task"] == parent]
            expected = (parent_call["pc"], parent_call["sp"], parent_call["lr"])
        else:
            expected = (pc, sp, lr)
        actual = tuple(cpu.reg_read(reg) for reg in (UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR))
        assert actual == expected
        assert cpu.reg_read(UC_ARM_REG_CPSR) & 31 == 16 and cpu.reg_read(UC_ARM_REG_R0) == 0
        assert stores == ([buffers[1] + n for n in (4, 8, 12)] if buffers else [])
        guest.reg_write(UC_ARM_REG_CPSR, cpu.reg_read(UC_ARM_REG_CPSR))
        for reg in (*range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1), UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC):
            guest.reg_write(reg, cpu.reg_read(reg))
        return dict(task=selected, pc=cpu.reg_read(UC_ARM_REG_PC), status=cpu.reg_read(UC_ARM_REG_R0),
                    sp=cpu.reg_read(UC_ARM_REG_SP), parent_state=struct.unpack("<I", cpu.mem_read(parent + 0x158, 4))[0])

    def resume_message_child(self, guest: Uc) -> dict[str, int]:
        """Execute dispatcher restore and transfer its user registers to HEALTH."""
        cpu = self.cpu
        assert cpu.reg_read(UC_ARM_REG_R7) == self.child
        [call] = [call for call in self.suspensions if call["task"] == self.child]
        pc = call["pc"]
        assert cpu.mem_read(self.child + 0x18, 8) == struct.pack("<II", call["sp"], pc)
        cpu.mem_protect(0x200c2000, 4096, 3)
        stack = cpu.reg_read(UC_ARM_REG_SP)
        # The supervisor handoff reaches the native scheduler in system mode.
        cpu.reg_write(UC_ARM_REG_CPSR, (cpu.reg_read(UC_ARM_REG_CPSR) & ~31) | 31)
        cpu.reg_write(UC_ARM_REG_SP, stack)
        try:
            cpu.emu_start(0x2009f380, pc, count=4096)
        finally:
            cpu.mem_protect(0x200c2000, 4096, 5)
        assert cpu.reg_read(UC_ARM_REG_PC) == pc
        status = cpu.reg_read(UC_ARM_REG_CPSR)
        assert status & 31 == 16 and cpu.reg_read(UC_ARM_REG_SP) == call["sp"]
        assert cpu.reg_read(UC_ARM_REG_LR) == call["lr"]
        guest.reg_write(UC_ARM_REG_CPSR, status)
        for reg in (*range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1), UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC):
            guest.reg_write(reg, cpu.reg_read(reg))
        return dict(operation=call["operation"], pc=pc, sp=call["sp"], status=cpu.reg_read(UC_ARM_REG_R0),
                    r3=cpu.reg_read(UC_ARM_REG_R3), r5=cpu.reg_read(UC_ARM_REG_R5), r6=cpu.reg_read(UC_ARM_REG_R6))

    def match_pending_parent(self, handle: int, peer_handle: int, argument: int, guest: Uc | None = None) -> dict[str, int]:
        """Follow the child's receive submission when the parent message was queued first."""
        cpu = self.cpu
        assert peer_handle == self.handle + 2
        peer = self.companion + 128
        request = self.companion + (handle - self.handle) * 64
        parent = struct.unpack("<I", cpu.mem_read(peer + 12, 4))[0]
        assert parent == struct.unpack("<I", cpu.mem_read(0x10400 + 0x124, 4))[0]
        if guest is None:
            cpu.reg_write(UC_ARM_REG_R0, request)
            cpu.reg_write(UC_ARM_REG_R1, peer_handle)
            cpu.reg_write(UC_ARM_REG_R2, argument)
            cpu.reg_write(UC_ARM_REG_LR, 0x11000)
            def stop_at_transfer(machine: Uc, pc: int, size: int, data: object) -> None:
                """Stop before accessing caller message buffers on another machine."""
                machine.emu_stop()

            hook = cpu.hook_add(UC_HOOK_CODE, stop_at_transfer, begin=0x200A3524, end=0x200A3524)
            try:
                cpu.emu_start(self.peer_request, 0x11000, count=2048)
            finally:
                cpu.hook_del(hook)
            assert cpu.reg_read(UC_ARM_REG_PC) == 0x11000 and cpu.reg_read(UC_ARM_REG_R0) == 0
        else:
            assert self.suspend_call(guest, self.peer_request) == 0
        assert cpu.mem_read(peer + 12, 4) == bytes(4)
        assert cpu.mem_read(request + 0x28, 4) == struct.pack("<I", parent)
        assert cpu.mem_read(parent + 0x28, 4) == struct.pack("<I", request)
        return dict(handler_status=0, sender_record=parent, receiver_record=request)
