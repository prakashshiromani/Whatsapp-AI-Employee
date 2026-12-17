"""Per-customer daily cap — prevents spam and quota burn."""
from datetime import date


class DailyCap:
    def __init__(self, limit: int = 50):
        self.limit = limit
        self._counts: dict[tuple[str, date], int] = {}

    def allow(self, customer_key: str, today: date) -> bool:
        key = (customer_key, today)
        count = self._counts.get(key, 0)
        if count >= self.limit:
            return False
        self._counts[key] = count + 1
        return True
