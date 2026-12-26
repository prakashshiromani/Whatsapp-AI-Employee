"""Chhota in-process TTL cache (latency pack, 26 Dec 2026).

Redis ki jagah ye hai — wajah spec-latency.md me hai: ek hi
process hai, cache ka kaam sirf dohraaye jaane wale halke kaam
ko throttle karna hai (jaise approval expiry sweep har turn par
na chale). Koi price/booking/slot data yahan kabhi nahi rakha
jata — price truth services table hi hai, booking sach DB hi hai.

Process restart par cache khaali ho jata hai; ye surakshit hai
kyunki cache miss ka matlab sirf "kaam dobara kar lo" hai.
"""
from __future__ import annotations

import time
from typing import Any, Callable


class TTLCache:
    """Key -> (value, expiry monotonic). Thread/task ke liye halka:
    ek process, chhoti entries, koi lock nahi (dict operations
    atomic hain; do task ek saath likhein to aakhri jeet-ta hai,
    jo throttle ke liye theek hai)."""

    def __init__(
        self,
        *,
        max_entries: int = 512,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._data: dict[str, tuple[Any, float]] = {}
        self._max = max(1, int(max_entries))
        self._clock = clock

    def get(self, key: str) -> Any | None:
        item = self._data.get(key)
        if item is None:
            return None
        value, expires_at = item
        if self._clock() >= expires_at:
            self._data.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any, *, ttl_seconds: float) -> None:
        if len(self._data) >= self._max and key not in self._data:
            # Sabse purani expiry wali entry hatao (seedha, chhota).
            oldest = min(self._data, key=lambda k: self._data[k][1])
            self._data.pop(oldest, None)
        self._data[key] = (value, self._clock() + float(ttl_seconds))

    def invalidate(self, key: str) -> None:
        self._data.pop(key, None)

    def clear(self) -> None:
        self._data.clear()
