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
    "native_protocol_mismatch", "metadata_digest_mismatch",
    "metadata_identity_mismatch", "binding_scan_scope_invalid",
    "binding_ambiguous", "binding_discovery_budget", "binding_candidate_limit",
    "binding_scan_response_invalid", "adb_recovery_endpoint_invalid",
    "native_lease_expiring",
})
READINESS_FAILURE = frozenset({
    "process_unavailable", "adb_failed", "adb_transport_unavailable",
    "metadata_mapping_unavailable",
    "binding_not_ready",
})
CONNECTION_FAILURE = frozenset({
    "process_identity_changed", "process_unavailable", "adb_failed",
    "native_eof", "native_channel_closed", "native_count_mismatch",
    "short_native_read", "short_read", "transport_or_decode_failure",
    "class_identity_mismatch", "parent_identity_mismatch", "lifecycle_slot_invalid",
    "native_lease_expiring",
})


class ConnectionSupervisor:
    """One bounded run, no automatic actions and no retained battlefield data."""

    def __init__(self, transport_factory, binding_provider, reader_factory,
                 clock=time.monotonic, timestamp=monotonic_ms, max_attempts=3,
                 readiness_wait=0, cleanup_wait=0, cleanup_preflight=None):
        if type(max_attempts) is not int or not 1 <= max_attempts <= 5:
            raise ValueError("invalid_attempt_budget")
        self.transport_factory = transport_factory
        self.binding_provider = binding_provider
        self.reader_factory = reader_factory
        self.clock = clock
        self.timestamp = timestamp
        if type(readiness_wait) is not int or not 0 <= readiness_wait <= 45:
            raise ValueError("invalid_readiness_budget")
        if type(cleanup_wait) is not int or not 0 <= cleanup_wait <= 120:
            raise ValueError("invalid_cleanup_budget")
        self.cleanup_wait = cleanup_wait
        self.cleanup_preflight = cleanup_preflight
        self.pending_cleanup = None
        self.max_attempts = max_attempts
        self.readiness_wait = readiness_wait
        self.charged_attempts = 0
        self.readiness_deadline = None
        self.readiness_retries = 0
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

    def _disconnect(self, reason, startup=False):
        self.reader = None
        self.last_reason = reason
        if self.io is not None:
            try:
                self.io.close()
            except ERRORS:
                # Retain this exact transport until cleanup is confirmed.
                if self.cleanup_wait:
                    now = self.clock()
                    self.pending_cleanup = (reason, startup, now + self.cleanup_wait)
                    self.retry_at = now + 2
                else:
                    self.terminal = "connection_cleanup_failed"
                return
            self.io = None
        self._finish_disconnect(reason, startup)

    def _finish_disconnect(self, reason, startup):
        if reason in TERMINAL:
            self.terminal = reason
        elif startup and self.readiness_wait and reason in READINESS_FAILURE:
            # Missing/uninitialized processes are expected during a restart.
            # Do not consume the transport-failure budget while waiting, but
            # cap both the elapsed wait and number of actual readiness retries.
            self.charged_attempts -= 1
            now = self.clock()
            if self.readiness_deadline is None:
                self.readiness_deadline = now + self.readiness_wait
            self.readiness_retries += 1
            if now >= self.readiness_deadline or self.readiness_retries >= 9:
                self.terminal = "connection_readiness_budget_exhausted"
            else:
                self.retry_at = min(self.readiness_deadline, now + 5)
        elif self.charged_attempts >= self.max_attempts:
            self.terminal = "connection_attempt_budget_exhausted"
        else:
            self.retry_at = self.clock() + min(4, 2 ** (self.charged_attempts - 1))

    def _retry_cleanup(self):
        reason, startup, deadline = self.pending_cleanup
        now = self.clock()
        if now >= deadline:
            self.terminal = "connection_cleanup_failed"
            self.pending_cleanup = None
            return
        if now < self.retry_at:
            return
        try:
            if self.cleanup_preflight is not None:
                self.cleanup_preflight()
            self.io.close()
        except ERRORS:
            self.retry_at = min(deadline, self.clock() + 2)
            return
        self.io = None
        self.pending_cleanup = None
        self._finish_disconnect(reason, startup)

    def _unavailable(self, reason):
        if self.pending_cleanup is not None:
            reason = "connection_cleanup_pending"
        return self._decorate(self._row(self.terminal or reason))

    def sample(self):
        self.sequence += 1
        if self.terminal:
            return self._decorate(self._row(self.terminal))
        if self.pending_cleanup is not None:
            self._retry_cleanup()
            return self._unavailable("connection_retry_backoff")
        if self.reader is None:
            if self.clock() < self.retry_at:
                return self._decorate(self._row("connection_retry_backoff"))
            if self.readiness_deadline is not None and self.clock() >= self.readiness_deadline:
                self.terminal = "connection_readiness_budget_exhausted"
                return self._decorate(self._row(self.terminal))
            self.attempts += 1
            self.charged_attempts += 1
            try:
                binding = self.binding_provider()
                self.io = self.transport_factory()
                self.reader = self.reader_factory(self.io, binding)
                self.readiness_deadline = None
                self.readiness_retries = 0
            except ERRORS as exc:
                reason = str(exc) if isinstance(exc, Unavailable) else "connection_startup_failed"
                self._disconnect(reason, startup=True)
                return self._unavailable(reason)
        try:
            row = self.reader.sample()
            reason = row.get("reason")
            channel_lost = (getattr(self.io, "transport", None) == "memsrv-v5"
                            and self.io.sock is None)
            if reason in CONNECTION_FAILURE or channel_lost:
                reason = reason if reason in CONNECTION_FAILURE else "native_channel_closed"
                self._disconnect(reason)
                return self._unavailable(reason)
            return self._decorate(row)
        except ERRORS as exc:
            reason = str(exc) if isinstance(exc, Unavailable) else "connection_sampling_failed"
            self._disconnect(reason)
            return self._unavailable(reason)

    def close(self):
        self.reader = None
        if self.io is not None:
            self.io.close()
            self.io = None
