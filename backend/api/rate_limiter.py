"""Lightweight thread-safe in-process sliding-window rate limiter."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class SlidingWindowRateLimiter:
    """Limits requests per client key over a rolling window with bounded memory."""

    def __init__(
        self,
        max_requests_per_minute: int = 6,
        window_seconds: float = 60.0,
        max_tracked_keys: int = 4096,
    ) -> None:
        self.max_requests = max(1, int(max_requests_per_minute))
        self.window_seconds = window_seconds
        self.max_tracked_keys = max(16, int(max_tracked_keys))
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def _prune_stale_unlocked(self, cutoff: float) -> None:
        """Evict expired timestamps and empty buckets so tracked keys stay bounded."""
        stale_keys = [
            key
            for key, bucket in self._hits.items()
            if not bucket or bucket[-1] <= cutoff
        ]
        for key in stale_keys:
            self._hits.pop(key, None)

        if len(self._hits) >= self.max_tracked_keys:
            oldest = sorted(
                self._hits.items(),
                key=lambda item: item[1][-1] if item[1] else 0.0,
            )
            excess = len(self._hits) - self.max_tracked_keys + 1
            for key, _ in oldest[:excess]:
                self._hits.pop(key, None)

    def allow(self, client_key: str) -> tuple[bool, int]:
        """Check and record one request. Returns (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            if client_key not in self._hits and len(self._hits) >= self.max_tracked_keys:
                self._prune_stale_unlocked(cutoff)
            bucket = self._hits[client_key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        """Clear all recorded request timestamps."""
        with self._lock:
            self._hits.clear()
