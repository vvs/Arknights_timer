"""Bounded connection supervision for the existing verified observation reader.

The caller supplies the transport factory and a binding provider. This module
does not discover addresses, restart the game/device, or change privileges.
"""
import struct
import subprocess
import time
import uuid

class Unavailable(RuntimeError):
    pass


def monotonic_ms():
    return time.monotonic_ns() // 1_000_000

ERRORS = (Unavailable, OSError, ValueError, UnicodeError, struct.error,
          subprocess.SubprocessError, IndexError, KeyError, TypeError)
TERMINAL = frozenset({
    "build_mismatch", "apk_digest_mismatch", "missing_apk", "ambiguous_apk",
    "binding_digest_mismatch", "binding_source_mismatch",
    "helper_digest_mismatch", "helper_abi_mismatch",
    "existing_root_unavailable", "remote_helper_digest_mismatch",
    "native_protocol_mismatch",
})
CONNECTION_FAILURE = frozenset({
    "process_identity_changed", "process_unavailable", "adb_failed",
    "native_eof", "native_channel_closed", "native_count_mismatch",
    "short_native_read", "short_read", "transport_or_decode_failure",
    "class_identity_mismatch", "parent_identity_mismatch", "lifecycle_slot_invalid",
})


class ConnectionSupervisor:
    """One bounded run, no automatic actions and no retained battlefield data."""

    def __init__(self, transport_factory, binding_provider, reader_factory,
                 clock=time.monotonic, timestamp=monotonic_ms, max_attempts=3):
        if type(max_attempts) is not int or not 1 <= max_attempts <= 5:
            raise ValueError("invalid_attempt_budget")
        self.transport_factory = transport_factory
        self.binding_provider = binding_provider
        self.reader_factory = reader_factory
        self.clock = clock
        self.timestamp = timestamp
        self.max_attempts = max_attempts
        self.attempts = 0
        self.sequence = 0
        self.session = uuid.uuid4().hex
        self.io = None
        self.reader = None
        self.retry_at = 0
        self.terminal = None
        self.last_reason = None

    def _row(self, reason):
        return {"version": 1, "source": "en37.7.41-readonly-experimental",
                "status": "unavailable", "reason": reason, "battle_id": None,
                "stage": {}, "collections": {}, "captured_ms": self.timestamp()}

    def _decorate(self, row):
        row["connection_session_id"] = self.session
        row["connection_sequence"] = self.sequence
        row["connection_attempt"] = self.attempts
        row["connection_state"] = ("blocked" if self.terminal else
                                   "connected" if self.reader is not None else "disconnected")
        if self.last_reason is not None and self.reader is None:
            row["connection_failure_reason"] = self.last_reason
        if self.io is not None:
            row["transport"] = self.io.transport
        return row

    def _disconnect(self, reason):
        self.reader = None
        self.last_reason = reason
        if self.io is not None:
            try:
                self.io.close()
            except ERRORS:
                # Do not open another helper if cleanup is unconfirmed.
                self.terminal = "connection_cleanup_failed"
                return
            self.io = None
        if reason in TERMINAL:
            self.terminal = reason
        elif self.attempts >= self.max_attempts:
            self.terminal = "connection_attempt_budget_exhausted"
        else:
            self.retry_at = self.clock() + min(4, 2 ** (self.attempts - 1))

    def sample(self):
        self.sequence += 1
        if self.terminal:
            return self._decorate(self._row(self.terminal))
        if self.reader is None:
            if self.clock() < self.retry_at:
                return self._decorate(self._row("connection_retry_backoff"))
            self.attempts += 1
            try:
                binding = self.binding_provider()
                self.io = self.transport_factory()
                self.reader = self.reader_factory(self.io, binding)
            except ERRORS as exc:
                reason = str(exc) if isinstance(exc, Unavailable) else "connection_startup_failed"
                self._disconnect(reason)
                return self._decorate(self._row(self.terminal or reason))
        try:
            row = self.reader.sample()
            reason = row.get("reason")
            channel_lost = (getattr(self.io, "transport", None) == "memsrv-v5"
                            and self.io.sock is None)
            if reason in CONNECTION_FAILURE or channel_lost:
                reason = reason if reason in CONNECTION_FAILURE else "native_channel_closed"
                self._disconnect(reason)
                return self._decorate(self._row(self.terminal or reason))
            return self._decorate(row)
        except ERRORS as exc:
            reason = str(exc) if isinstance(exc, Unavailable) else "connection_sampling_failed"
            self._disconnect(reason)
            return self._decorate(self._row(self.terminal or reason))

    def close(self):
        self.reader = None
        if self.io is not None:
            self.io.close()
            self.io = None
