"""Inspect both posted iLOService receive records on the populated schedule."""

from unicorn import Uc

from provider_clients import owner
from provider_receive import Receive, owned_requests
from retry_lookup import word

PROVIDER = 0x240A6000
SERVICE = 295
WAIT = "populated iLOService receive wait"


def pending_receives(cpu: Uc, endpoint: int, records: set[int]) -> list[int]:
    """Follow the native endpoint tree, checking the parent of each queued receive.

    Args:
        cpu: Current kernel context.
        endpoint: Local service endpoint.
        records: Receives independently classified as unpaired.

    Returns:
        Queued records in tree order.
    """
    root = word(cpu, endpoint + 12)
    if not records:
        assert root == 0
        return []
    stack = [(root & ~63, endpoint + 12)]
    found = []
    while stack:
        record, parent = stack.pop()
        assert record in records and record not in found
        assert word(cpu, record + 60) & ~3 == parent
        found.append(record)
        for offset in (52, 56):
            child = word(cpu, record + offset)
            if child:
                assert child & 63 == 52
                stack.append((child & ~63, record + 52))
    assert set(found) == records
    return found


def observe_wait(cpu: Uc, posts: dict[tuple[int, int], Receive], selected: int) -> dict:
    """Observe the wait after operation 56, without changing the queue or choosing a receiver.

    Args:
        cpu: Kernel context at the switch.
        posts: Receive records observed at successful post operations.
        selected: Task selected by the kernel.

    Returns:
        Both local records, current client links and independently traversed queue.
    """
    assert word(cpu, 0x203B5B4C) == selected != PROVIDER
    assert word(cpu, PROVIDER + 0x158) == 21 and not word(cpu, PROVIDER + 0x118)
    handles = sorted(h for task, h in posts if task == PROVIDER)
    assert handles == [184, 185]
    owned = owned_requests(cpu, PROVIDER)
    companion = word(cpu, PROVIDER + 0x124)
    assert companion in owned.values()
    endpoint = posts[PROVIDER, handles[0]].endpoint
    peer = word(cpu, endpoint + 16)
    assert word(cpu, peer) & 63 == 2 and word(cpu, peer + 16) == endpoint
    records = []
    unpaired = set()
    senders = set()
    for handle in handles:
        post = posts[PROVIDER, handle]
        assert post == Receive.resolve(cpu, PROVIDER, handle, SERVICE)
        assert post.endpoint == endpoint and owned[handle] == post.record != companion
        other = word(cpu, post.record + 40)
        if other == 127:
            unpaired.add(post.record)
            records.append([handle, post.record, None, None])
            continue
        assert other and not other & 63 and word(cpu, other) & 63 == 5
        sender = owner(cpu, other)
        assert sender and sender != PROVIDER and sender not in senders
        assert word(cpu, other + 40) == post.record
        assert word(cpu, sender + 0x124) == other and word(cpu, sender + 0x158) == 21
        senders.add(sender)
        records.append([handle, post.record, other, sender])
    queue = pending_receives(cpu, endpoint, unpaired)
    return dict(event=WAIT, task=PROVIDER, selected=selected, endpoint=endpoint, peer=peer,
                companion=companion, records=records, queue=queue)
