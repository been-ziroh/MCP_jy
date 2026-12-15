"""Per-client limit on tool calls (HTTP only): on average one call every `interval` seconds, at most `burst` in a row.

Why: the per-database slots in server.py queue calls but still run every one of them, so one client in a loop keeps
the replica busy for everyone. Only `tools/call` counts — initialize, tools/list and notifications come with every
connection.

Algorithm: GCRA (same effect as a token bucket) — one number per client, the theoretical arrival time of its next
call. In memory, so the limit is per server process.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Policy:
    interval_s: float  # one call per this many seconds on average
    burst: int         # calls allowed in a row (1 = none in a row)

    def describe(self) -> str:
        return (f"평균 {self.interval_s:g}초에 1회(연속 최대 {self.burst}회)" if self.burst > 1
                else f"{self.interval_s:g}초에 1회")


def parse(value: str | None) -> Policy | None:
    """'10:3' → one call per 10 s, 3 in a row; '10' → burst 1; empty or '0' → off. Anything else stops the start."""
    value = (value or "").strip()
    if value in ("", "0"):
        return None
    interval, _, burst = value.partition(":")
    try:
        policy = Policy(float(interval), int(burst or "1"))
    except ValueError:
        raise ValueError(f"DATA_MCP_RATE_LIMIT 형식 오류: {value!r} (예: '10:3' = 평균 10초에 1회, 연속 3회)") from None
    if policy.interval_s <= 0 or policy.burst < 1:
        raise ValueError(f"DATA_MCP_RATE_LIMIT 형식 오류: {value!r} (간격 > 0, 연속 >= 1)")
    return policy


class RateLimiter:
    def __init__(self, policy: Policy, clock: Callable[[], float] = time.monotonic) -> None:
        self.policy = policy
        self._clock = clock
        self._tat: dict[str, float] = {}
        self._lock = threading.Lock()

    def hit(self, client: str) -> float:
        """0 if the call may go now (and it is counted), else the seconds to wait (nothing counted)."""
        emission = self.policy.interval_s
        tolerance = emission * (self.policy.burst - 1)
        with self._lock:
            now = self._clock()
            tat = max(self._tat.get(client, now), now)
            if tat - now > tolerance:
                return tat - now - tolerance
            self._tat[client] = tat + emission
            if len(self._tat) > 10_000:  # forget clients whose bucket is full again
                self._tat = {k: v for k, v in self._tat.items() if v > now}
            return 0.0
