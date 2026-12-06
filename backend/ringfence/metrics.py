"""In-process request metrics (latency percentiles, error rate). Resets on restart; DB-backed
metrics (runs, cost, approvals, blocked requests) are computed from the audit tables."""

from __future__ import annotations

import threading
from collections import deque


class Metrics:
    def __init__(self, window: int = 2000):
        self._lock = threading.Lock()
        self.latencies: deque[float] = deque(maxlen=window)
        self.requests = 0
        self.errors_5xx = 0
        self.errors_4xx = 0

    def observe(self, path: str, status: int, ms: float) -> None:
        if not path.startswith("/api/"):
            return
        with self._lock:
            self.requests += 1
            self.latencies.append(ms)
            if status >= 500:
                self.errors_5xx += 1
            elif status >= 400:
                self.errors_4xx += 1

    def snapshot(self) -> dict:
        with self._lock:
            lat = sorted(self.latencies)
            n = len(lat)

            def pct(p: float) -> float | None:
                return round(lat[min(n - 1, int(p * n))], 1) if n else None

            return {
                "api_requests": self.requests,
                "api_5xx": self.errors_5xx,
                "api_4xx": self.errors_4xx,
                "error_rate_pct": round(100 * self.errors_5xx / self.requests, 2) if self.requests else 0.0,
                "latency_ms_p50": pct(0.5),
                "latency_ms_p95": pct(0.95),
                "window": n,
            }
