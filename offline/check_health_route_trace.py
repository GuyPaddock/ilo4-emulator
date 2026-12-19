"""Correlate cold HEALTH branch probes with the observed lookup attempts."""

from pathlib import Path


def check_route(lines):
    points = []
    requests = []
    frames = []
    tasks = set()
    for line in lines:
        event, owner, *values = line.split()
        tasks.add(int(owner, 16))
        if event == "HEALTH_ROUTE":
            assert not requests
            pc, arg, sp = (int(x, 16) for x in values)
            points.append((pc, arg, sp))
        elif event == "HEALTH_SERVICE_ARGUMENTS":
            assert points and points[-1][0] == 0x7faa4 and not requests
            payload, command, index = (int(x, 0) for x in values)
            requests.append((payload, command, index))
        else:
            assert event == "HEALTH_LOOKUP_FRAMES" and requests
            frames.append(tuple(int(x, 16) for x in values))
    assert len(tasks) == 1
    assert [pc for pc, arg, sp in points] == [
        0x15444, 0x15480, 0x15484, 0x15574, 0x15578, 0x1557c, 0x7faa4]
    assert points[0][2] == 0x157000 and points[1][1] == 96 and points[2][1] == 0
    assert len({sp for pc, arg, sp in points[1:-1]}) == 1
    assert points[-1][1] == 0x7f930 and requests == [(points[-1][2] + 272, 7, 32)]
    assert frames and len(set(frames)) == 1
    assert frames[0][-6:] == (0x1882258, 0x7faa8, 0x6be18, 0x6bec4, 0x15580, 0x17a3ee4)
    return tasks.pop(), len(frames)


if __name__ == "__main__":
    directory = Path(__file__).resolve().parents[1] / "evidence" / "lifecycle"
    task, attempts = check_route((directory / "health-fan-route.log").read_text().splitlines())
    assert attempts == 200
    print(f"HEALTH task {task:#x} waited in one service call across {attempts} lookups.")
