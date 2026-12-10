"""Offline/synthetic JSONL boundary. No acquisition or process management.

A caller supplies bounded, complete records and signals EOF or I/O failure.
This consumer deliberately accepts only offline and synthetic identities.
It does not discover sources, connect to devices or authenticate accounts.
"""
import json

from tools.game_update.observation_contract import integer, require
from tools.game_update.observation_replay import unique_object, reject_constant
from tools.game_update.observation_v2 import ObservationCursor, validate_identity


class ReplayBoundary:
    """One explicitly pinned replay epoch; terminal failures are irreversible."""

    def __init__(self, identity, max_line_bytes=65536):
        validate_identity(identity)
        require(identity["kind"] in {"offline", "synthetic"}, "offline replay only")
        require(integer(max_line_bytes) and 0 < max_line_bytes <= 1048576,
                "invalid record limit")
        self._cursor = ObservationCursor(identity)
        self._limit = max_line_bytes
        self._closed = False

    @property
    def closed(self):
        return self._closed

    def accept_line(self, line):
        """One bytes record with LF (optional CRLF). Empty bytes means EOF."""
        require(not self._closed, "replay stream closed")
        self._cursor.invalidate()
        try:
            require(type(line) is bytes, "expected bytes record")
            if not line:
                self.close()
                return None
            require(len(line) <= self._limit, "record exceeds limit")
            require(line.endswith(b"\n") and b"\n" not in line[:-1],
                    "incomplete or multiple records")
            row = json.loads(line.decode("utf-8"), object_pairs_hook=unique_object,
                             parse_constant=reject_constant)
            self._cursor.accept(row)
            return self._cursor.latest_status()
        except Exception:
            self.close()
            raise

    def close(self):
        """Signal EOF, I/O failure or abandonment; no stale data survives."""
        self._closed = True
        self._cursor.invalidate()

    def fresh(self, now_ms, max_age_ms):
        return self._cursor.fresh(now_ms, max_age_ms)

    def inspect(self):
        return self._cursor.inspect()
