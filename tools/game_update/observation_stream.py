"""Pure adapter for existing managed observer rows, not a live reader.

The caller supplies rows from an explicitly selected source. No subprocess,
device, network, game actions, account detection or source discovery occurs.
All unverified measurements remain candidates.
"""
from copy import deepcopy
from tools.game_update.observation_contract import identifier, integer, require
from tools.game_update.observation_recorded import normalize_reader_row
from tools.game_update.observation_v2 import ObservationCursor, validate_identity

UNSUPPORTED_REASONS = frozenset({
    "build_mismatch", "apk_digest_mismatch", "missing_apk", "ambiguous_apk",
    "binding_digest_mismatch", "binding_source_mismatch", "helper_digest_mismatch",
    "helper_abi_mismatch", "metadata_digest_mismatch", "native_protocol_mismatch",
})


class ManagedObservationAdapter:
    """One pinned supervisor stream with independently identified reader epochs.

    The initial pending epoch contains no battlefield data. Only a connected,
    profile-matching observed row can establish a reader identity. A restart
    requires a strictly increased attempt and an observed disconnected gap.
    A rejected row revokes output but does not reset sequence/epoch guards.
    """
    def __init__(self, *, identity, connection_session_id, expected_source,
                 expected_profile):
        validate_identity(identity)
        require(identity["kind"] in ("offline", "runtime", "synthetic"),
                "unsupported adapter kind")
        require(identifier(connection_session_id) and identifier(expected_source)
                and isinstance(expected_profile, str) and len(expected_profile) == 64
                and all(c in "0123456789abcdef" for c in expected_profile),
                "invalid source pin")
        require(identity["session_id"] == "pending:" + connection_session_id,
                "initial identity must be the pinned pending epoch")
        self.identity = deepcopy(identity)
        self.connection = connection_session_id
        self.source = expected_source
        self.profile = expected_profile
        self.cursor = ObservationCursor(identity)
        self.last_sequence = None
        self.last_capture = None
        self.last_attempt = 0
        self.reader_id = None
        self.reader_attempt = None
        self.reader_sequence = None
        self.disconnected = False
        self.blocked = False

    def _empty(self, row, reason, status="unavailable"):
        return {"version": 2, "identity": deepcopy(self.identity),
                "sequence": row["connection_sequence"],
                "capture_start_ms": row["captured_ms"],
                "captured_ms": row["captured_ms"], "phase": "unavailable",
                "battle_id": None, "coordinates": "bottom-left-row-col",
                "status": status, "reason": reason, "stage": {}, "collections": {}}

    def accept(self, row):
        self.cursor.invalidate()
        require(isinstance(row, dict) and type(row.get("version")) is int
                and row["version"] == 1, "unsupported reader row version")
        require(row.get("source") == self.source
                and row.get("connection_session_id") == self.connection,
                "managed source/session mismatch")
        seq, end, attempt = (row.get(k) for k in
            ("connection_sequence", "captured_ms", "connection_attempt"))
        require(integer(seq) and integer(end) and integer(attempt),
                "invalid managed ordering")
        require(self.last_sequence is None or seq > self.last_sequence,
                "managed sequence regressed")
        require(self.last_capture is None or end >= self.last_capture,
                "managed capture clock regressed")
        require(attempt >= self.last_attempt, "managed attempt regressed")
        state, status = row.get("connection_state"), row.get("status")
        require(state in ("connected", "disconnected", "blocked")
                and status in ("observed", "unavailable"), "invalid managed state")
        require(not self.blocked or state == "blocked",
                "blocked supervisor cannot reconnect")
        require(status != "observed" or state == "connected",
                "disconnected observation carries data")
        if status == "unavailable":
            require(row.get("battle_id") is None and row.get("stage") == {}
                    and row.get("collections") == {}, "unavailable row carries data")

        rid = row.get("reader_session_id")
        if rid is not None:
            require(identifier(rid) and not rid.startswith("pending:"),
                    "invalid reader identity")
        # Connection-level gaps may have no reader identity at all.
        next_reader, next_reader_attempt = self.reader_id, self.reader_attempt
        next_reader_sequence = self.reader_sequence
        next_disconnected = self.disconnected
        new_identity = None
        if state != "connected":
            require(rid is None, "disconnected row claims a reader identity")
            reason = row.get("reason")
            unsupported = isinstance(reason, str) and reason in UNSUPPORTED_REASONS
            snapshot = self._empty(row, reason if unsupported else
                ("supervisor blocked" if state == "blocked" else "supervisor disconnected"),
                "unsupported" if unsupported else "unavailable")
            next_disconnected = True
        else:
            require(attempt > 0 and identifier(rid), "connected row lacks reader identity")
            inner = row.get("sequence")
            require(integer(inner), "invalid reader sequence")
            same_reader = rid == self.reader_id
            if same_reader:
                require(attempt == self.reader_attempt and not self.disconnected,
                        "old reader appeared after disconnect")
                require(self.reader_sequence is None or inner > self.reader_sequence,
                        "reader sequence regressed")
                next_reader_sequence = inner
            elif status == "observed":
                require(self.reader_id is None or
                        (self.disconnected and attempt > self.reader_attempt),
                        "new reader without verified disconnect and attempt")
                require(row.get("profile_sha256") == self.profile,
                        "reader profile mismatch")
                new_identity = dict(self.identity, session_id=rid)
                next_reader, next_reader_attempt = rid, attempt
                next_reader_sequence, next_disconnected = inner, False

            # An unavailable row cannot authenticate an unseen reader epoch.
            if not same_reader and new_identity is None:
                reason = ("sample_expired" if row.get("reason") == "sample_expired"
                          else "reader epoch not yet verified")
                snapshot = self._empty(row, reason)
            else:
                mapped = dict(row, sequence=seq)
                snapshot = normalize_reader_row(mapped, new_identity or self.identity,
                                                self.source, self.profile)
                # A raw "observed" label is insufficient: normalization may
                # withhold all data when lifecycle evidence is missing.
                if new_identity is not None and snapshot["phase"] not in ("active", "paused"):
                    snapshot = self._empty(row, "reader epoch not yet verified")
                    new_identity = None
                    next_reader, next_reader_attempt = self.reader_id, self.reader_attempt
                    next_reader_sequence, next_disconnected = self.reader_sequence, self.disconnected

        if new_identity is not None:
            self.cursor.rebind(new_identity)
            self.identity = new_identity
        self.cursor.accept(snapshot)
        self.last_sequence, self.last_capture, self.last_attempt = seq, end, attempt
        self.reader_id, self.reader_attempt = next_reader, next_reader_attempt
        self.reader_sequence = next_reader_sequence
        self.disconnected = next_disconnected
        self.blocked = state == "blocked"
        return self.cursor.inspect()

    def inspect(self):
        return self.cursor.inspect()

    def fresh(self, now_ms, max_age_ms):
        return self.cursor.fresh(now_ms, max_age_ms)

    def invalidate(self):
        self.cursor.invalidate()
