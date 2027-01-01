"""How long a job that runs by itself waits after a failure. In memory on purpose:
a restart is often the fix, so it tries again at once. Monotonic, so a wall clock
set back cannot stretch a wait. No I/O, and nothing here logs.
"""
import hashlib
import time


class Backoff:
    """The wait after a failed run: `WAITS`, by failures in a row (the first
    retries at the next poll)."""

    WAITS = (0, 900, 1800, 3600)

    def __init__(self) -> None:
        self.succeeded()

    def succeeded(self) -> None:
        self.failures = 0
        self.retry_at = 0.0

    def failed(self) -> None:
        """Count one failed pass and set when the next try may start.

        Call it after the sync has returned, so a slow failure does not shorten
        the wait.
        """
        self.failures += 1
        self.retry_at = time.monotonic() + self.WAITS[min(self.failures, len(self.WAITS)) - 1]

    def waiting(self) -> bool:
        return bool(self.failures) and time.monotonic() < self.retry_at


class Backoffs:
    """One `Backoff` for each person or address, so that nobody waits for the
    failure of somebody else."""

    def __init__(self) -> None:
        self._kept: dict[object, tuple[str, Backoff]] = {}

    def of(self, who, *used: str) -> Backoff:
        """The wait of `who` while they use `used`: a token, or an address and its
        format. Another value is another try, so it starts with no wait. Only a
        digest is kept, because those values are secrets."""
        digest = hashlib.sha256("\0".join(used).encode("utf-8", "replace")).hexdigest()
        kept = self._kept.get(who)
        if kept is None or kept[0] != digest:
            kept = self._kept[who] = (digest, Backoff())
        return kept[1]
