"""Persistent task and semaphore state for the HEALTH application fixtures."""

from dataclasses import dataclass


@dataclass
class Task:
    """Modeled task ownership, creation parameters and guest-built context."""

    parent: int | None
    priority: int | None = None
    scheduling: tuple[int, int] | None = None
    active_weight: int | None = None
    companion: int | None = None
    name_storage: bytearray | None = None
    timer_zero: tuple[int, int] | None = None
    timer_ticks: int | None = None
    stack_bounds: tuple[int, int] | None = None
    stack_cursor: int | None = None
    context: tuple[int, int] | None = None


class HealthObjects:
    """One partition-local namespace, retained across native calls and dispatch."""

    def __init__(self, first_dynamic_handle: int = 272) -> None:
        """Bind local handle four to the initial task and reserve static handles."""
        self.current = 4
        self.tasks = {4: Task(None)}
        self.semaphores: dict[int, int | None] = {}
        self.allocators: dict[int, int] = {}
        self.references: dict[int, int] = {}
        self.completed_request: tuple[int, int] | None = None
        self.next_handle = first_dynamic_handle

    def allocate(self) -> int:
        """Return a unique synthetic handle and remember its allocating task."""
        handle = self.next_handle
        self.next_handle += 1
        self.allocators[handle] = self.current
        return handle

    def receive_reference(self, handle: int, source: int) -> None:
        """Reserve a partition-local handle published by the kernel message transfer."""
        assert handle == self.next_handle
        self.references[handle] = source
        self.next_handle += 1

    def create_semaphore(self) -> int:
        """Model one unowned semaphore in response to an allocation call."""
        handle = self.allocate()
        self.semaphores[handle] = None
        return handle

    def create_child(self) -> tuple[int, int]:
        """Allocate a child plus the companion handle returned by the fixture ABI."""
        handle = self.allocate()
        companion = self.allocate()
        self.tasks[handle] = Task(self.current, companion=companion)
        return handle, companion

    def dispatch(self, handle: int, entry: int, stack: int) -> None:
        """Dispatch the parent's child using the PC and SP read from guest memory."""
        task = self.tasks[handle]
        if task.parent != self.current or task.priority is None:
            raise ValueError("child missing parent or priority")
        task.context = entry, stack
        self.current = handle

    def acquire(self, handle: int) -> None:
        """Take a known free semaphore. Contended scheduling remains unsupported."""
        if handle not in self.semaphores or self.semaphores[handle] is not None:
            raise ValueError("unknown or contended semaphore")
        self.semaphores[handle] = self.current


    def release(self, handle: int) -> None:
        """Release an acquired semaphore on behalf of its current owner."""
        if self.semaphores.get(handle) != self.current:
            raise ValueError("release by a task that does not own the semaphore")
        self.semaphores[handle] = None


def processor_class(midr: int) -> int:
    """Translate the modeled ARM main ID using the stock operation-30 classifier."""
    return {
        0x7200: 0x180C, 0x9200: 0x180D, 0x9250: 0x180E, 0x9260: 0x180F,
        0x9400: 0x11800, 0x9460: 0x11801, 0x9660: 0x11802, 0xA200: 0x11803,
        0xB360: 0x21800,
    }.get(midr & 0xFFF0, 0x180B)
