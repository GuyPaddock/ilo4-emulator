"""Offline model of commanded fan duty at successive native controller passes."""

from dataclasses import dataclass, field


@dataclass
class ChannelHistory:
    """One fan's emitted normal demand and its unconfirmed lower request."""

    emitted: int | None = None
    previous_demand: int = 0
    pending: int | None = None
    since: float = 0.0


@dataclass
class FanHold:
    """Model physical fans 4–6 independently. Zero seconds selects next-pass confirmation."""

    hold_seconds: float = 0.0
    channels: dict[int, ChannelHistory] = field(default_factory=dict, init=False)

    def update(self, fan: int, now: float, demand: int, normal: bool = True) -> int:
        """Return PWM for one pass, given the stock candidate and operating mode.

        Call once per fan per native pass, with increasing monotonic time in seconds.
        For exceptional modes, demand is the authoritative stock output.
        """
        if fan not in (4, 5, 6) or not normal:
            self.channels.pop(fan, None)
            return demand

        history = self.channels.setdefault(fan, ChannelHistory())
        if history.emitted is None or demand >= history.emitted:
            history.emitted = demand
            history.pending = None
        elif history.pending is None or demand > history.previous_demand:
            # A partial rebound cancels the deeper drop. Confirm the new level afresh.
            history.pending = demand
            history.since = now
        elif now - history.since >= self.hold_seconds:
            history.emitted = history.pending
            history.pending = demand if demand < history.emitted else None
            history.since = now
        history.previous_demand = demand
        return history.emitted
