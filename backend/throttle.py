"""In-process limit on repeated failed sign-ins."""

from collections import OrderedDict
from math import ceil
from threading import Lock
from time import monotonic


class SignInThrottle:
    """Block a client and username pair after repeated failures inside a sliding window.

    State lives in this process. Run one API process, or enforce a shared limit at the reverse proxy.
    """

    def __init__(self, limit: int = 5, window: float = 300, capacity: int = 10_000, clock=monotonic):
        self.limit, self.window, self.capacity, self.clock = limit, window, capacity, clock
        self.failures: OrderedDict[tuple[str, str], list[float]] = OrderedDict()
        self.lock = Lock()

    def retry_after(self, key: tuple[str, str]) -> int:
        """Seconds until another attempt is allowed, or zero."""
        now = self.clock()
        with self.lock:
            recent = [moment for moment in self.failures.get(key, ()) if now - moment < self.window]
            if len(recent) < self.limit:
                return 0
            return max(1, ceil(self.window - (now - recent[-self.limit])))

    def fail(self, key: tuple[str, str]) -> None:
        now = self.clock()
        with self.lock:
            recent = [moment for moment in self.failures.pop(key, ()) if now - moment < self.window]
            self.failures[key] = [*recent, now][-self.limit:]
            while len(self.failures) > self.capacity:
                self.failures.popitem(last=False)

    def clear(self, key: tuple[str, str]) -> None:
        with self.lock:
            self.failures.pop(key, None)
