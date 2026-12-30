"""Observe the return endpoint offered to iLOEvents before the first PECI wait."""

from dataclasses import dataclass

from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R9, UC_ARM_REG_R10

from provider_clients import owner
from provider_usb import endpoint_wait
from retry_lookup import local_slot, word


@dataclass(frozen=True)
class NotificationRoute:
    """Identity of a transferred reference and the queue on its opposite endpoint."""

    sender: int
    receiver: int
    handle: int
    reference: int
    peer: int
    endpoint: int
    request: int
    listener: int

    @classmethod
    def waiting(cls, cpu: Uc, tasks: dict[int, int], rows: list[dict]) -> "NotificationRoute":
        """Recheck the original client queue against kernel memory at the device wait.

        Args:
            cpu: Kernel machine with the original object tables.
            tasks: Partition IDs by task object.
            rows: Events since the first SMIF lookup in this run.
        """
        binding, = (row for row in rows if row["event"] == "client bound to queued provider receive"
                    and row["name"] == "iLOEvents" and tasks[row["task"]] == 45)
        sender, receiver = binding["worker"], binding["task"]
        assert tasks[sender] == 25
        offer, = (row for row in rows if row["event"] == "provider client reference"
                  and row["task"] == receiver and row["worker"] == sender)
        assert offer["rx"] == binding["receive"] and offer["service"] == binding["server"]
        queued, = (row for row in rows if row["event"] == "task queued on endpoint"
                   and row["task"] == receiver and row["request"] == offer["tx"])
        assert queued == endpoint_wait(cpu, receiver, queued["handle"], queued["selected"])
        assert queued["endpoint"] == offer["object_link"] and queued["peer"] == offer["record"]
        route = cls(sender, receiver, offer["handle"], offer["reference"], offer["record"],
                    queued["endpoint"], queued["request"], queued["handle"])
        route.check_slots(cpu)
        return route

    def check_slots(self, cpu: Uc) -> None:
        """Reject stale handles, changed namespaces and broken endpoint links.

        Args:
            cpu: Kernel machine reading the current live objects in the replay.
        """
        namespace = word(cpu, self.sender + 0x78)
        assert local_slot(cpu, namespace, self.handle) == self.reference
        assert word(cpu, self.reference) == self.handle << 6 | 1
        assert word(cpu, self.reference + 16) == namespace and word(cpu, self.reference + 32) == self.peer
        client = word(cpu, self.receiver + 0x78)
        assert local_slot(cpu, client, self.listener) == self.endpoint
        assert word(cpu, self.endpoint) == self.listener << 6 | 2 and word(cpu, self.peer) & 63 == 2
        assert word(cpu, self.peer + 16) == self.endpoint and word(cpu, self.endpoint + 16) == self.peer
        assert owner(cpu, self.request) == self.receiver

    def paired(self, cpu: Uc, task: int, handle: int) -> dict:
        """Observe paired descriptor cursors before the kernel completes the copy.

        Args:
            cpu: Kernel machine at the destination descriptor load.
            task: Task issuing operation 152.
            handle: Current sender reference.
        """
        self.check_slots(cpu)
        assert task == self.sender and handle == self.handle
        tx, rx, source, target = (cpu.reg_read(reg) for reg in (
            UC_ARM_REG_R7, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_R10))
        assert rx == self.request and owner(cpu, tx) == self.sender
        assert word(cpu, tx + 40) == rx and word(cpu, rx + 40) == tx
        assert word(cpu, tx + 36) == source & 0x1FFFFFF
        assert word(cpu, rx + 36) == target & 0x1FFFFFF
        return dict(event="iLOEvents return paired", sender=task, receiver=self.receiver,
                    handle=handle, reference=self.reference, listener=self.listener,
                    endpoint=self.endpoint, peer=self.peer, tx=tx, rx=rx, source=source, target=target)
