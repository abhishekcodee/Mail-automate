"""Small in-memory limiter for failed logins (the app runs as one process)."""
import threading
import time

WINDOW_SECONDS = 15 * 60


class FailureLimiter:
    def __init__(self, max_failures, window=WINDOW_SECONDS):
        self.max_failures = max_failures
        self.window = window
        self._hits = {}
        self._lock = threading.Lock()

    def _recent(self, key, now):
        hits = [t for t in self._hits.get(key, ()) if now - t < self.window]
        if hits:
            self._hits[key] = hits
        else:
            self._hits.pop(key, None)
        return hits

    def retry_after(self, *keys):
        """Seconds until these keys may try again (0 = allowed now)."""
        now = time.monotonic()
        wait = 0
        with self._lock:
            for key in keys:
                hits = self._recent(key, now)
                if len(hits) >= self.max_failures:
                    wait = max(wait, int(self.window - (now - hits[0])) + 1)
        return wait

    def fail(self, *keys):
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 10000:  # keep memory bounded
                for k in list(self._hits):
                    self._recent(k, now)
            for key in keys:
                self._hits.setdefault(key, []).append(now)

    def reset(self, *keys):
        with self._lock:
            for key in keys:
                self._hits.pop(key, None)
