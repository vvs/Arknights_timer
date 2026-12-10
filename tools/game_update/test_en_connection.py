"""Synthetic transport and restart failures; no device access."""
import unittest
from tools.game_update.en_connection import ConnectionSupervisor, Unavailable


class Transport:
    transport = "memsrv-v5"
    def __init__(self):
        self.sock = object()
        self.closed = 0
        self.fail_cleanup = False

    def close(self):
        self.closed += 1
        if self.fail_cleanup:
            raise Unavailable("cleanup_failed")
        self.sock = None


class FakeReader:
    def __init__(self, io, binding):
        self.io = io
        self.binding = binding
        self.reason = None

    def sample(self):
        if self.reason:
            return {"status": "unavailable", "reason": self.reason,
                    "battle_id": None, "stage": {}, "collections": {}}
        return {"status": "observed", "battle_id": str(self.binding),
                "stage": {"dp": 0}, "collections": {}}


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.transports = []
        self.readers = []
        self.binding = 1
        self.failure = None
        self.s = ConnectionSupervisor(self.transport, lambda: self.binding,
                                      self.reader, clock=lambda:self.now,
                                      timestamp=lambda:int(self.now*1000))

    def transport(self):
        io = Transport()
        self.transports.append(io)
        return io

    def reader(self, io, binding):
        if self.failure:
            raise Unavailable(self.failure)
        r = FakeReader(io,binding)
        self.readers.append(r)
        return r

    def assert_unavailable(self,row):
        self.assertEqual(row["status"],"unavailable")
        self.assertEqual(row["stage"],{})
        self.assertEqual(row["collections"],{})
        self.assertIsNone(row["battle_id"])

    def test_normal_lifecycle_does_not_reconnect(self):
        self.s.sample()
        for reason in ("lifecycle_not_playing","lifecycle_transition_during_sample",
                       "frame_changed_during_read"):
            self.readers[0].reason=reason
            self.assert_unavailable(self.s.sample())
        self.assertEqual(len(self.transports),1)
        self.assertEqual(self.transports[0].closed,0)
        self.s.close()
        self.assertEqual(self.transports[0].closed,1)

    def test_restart_rebinds_via_provider_and_discards_old_state(self):
        a=self.s.sample()
        self.readers[0].reason="process_identity_changed"
        self.binding=2
        b=self.s.sample()
        self.assert_unavailable(b)
        self.assertEqual(self.transports[0].closed,1)
        self.assert_unavailable(self.s.sample())
        self.now=1
        c=self.s.sample()
        self.assertEqual(c["status"],"observed")
        self.assertNotEqual(c["battle_id"],a["battle_id"])
        self.assertEqual(c["connection_session_id"],a["connection_session_id"])
        self.assertEqual(c["connection_sequence"],4)
        self.assertEqual(c["connection_attempt"],2)

    def test_channel_loss_discards_even_apparently_observed_row(self):
        self.s.sample()
        self.transports[0].sock=None
        b=self.s.sample()
        self.assert_unavailable(b)
        self.assertEqual(b["reason"],"native_channel_closed")

    def test_build_mismatch_is_terminal(self):
        self.failure="apk_digest_mismatch"
        self.assert_unavailable(self.s.sample())
        self.now=100
        self.assertEqual(self.s.sample()["reason"],"apk_digest_mismatch")
        self.assertEqual(len(self.transports),1)
        self.assertEqual(self.transports[0].closed,1)

    def test_retry_budget_and_backoff(self):
        self.failure="process_identity_changed"
        self.assert_unavailable(self.s.sample())
        self.assertEqual(self.s.sample()["reason"],"connection_retry_backoff")
        self.now=1
        self.assert_unavailable(self.s.sample())
        self.now=2
        self.assertEqual(self.s.sample()["reason"],"connection_retry_backoff")
        self.now=3
        self.assertEqual(self.s.sample()["reason"],"connection_attempt_budget_exhausted")
        self.now=100
        self.assert_unavailable(self.s.sample())
        self.assertEqual(len(self.transports),3)
        self.assertTrue(all(io.closed==1 for io in self.transports))

    def test_lease_expiry_stops_and_never_opens_new_transport(self):
        self.s.sample()
        self.readers[0].reason = "native_lease_expiring"
        row = self.s.sample()
        self.assert_unavailable(row)
        self.assertEqual(row["reason"], "native_lease_expiring")
        self.assertEqual(self.transports[0].closed, 1)
        self.now = 200
        self.assertEqual(self.s.sample()["reason"], "native_lease_expiring")
        self.assertEqual(len(self.transports), 1)

    def test_lease_expiry_retains_deferred_cleanup_ownership(self):
        self.s.cleanup_wait = 45
        self.s.sample()
        original = self.transports[0]
        original.fail_cleanup = True
        self.readers[0].reason = "native_lease_expiring"
        row = self.s.sample()
        self.assert_unavailable(row)
        self.assertEqual(row["reason"], "connection_cleanup_pending")
        self.assertIs(self.s.io, original)
        self.now = 2
        original.fail_cleanup = False
        self.assertEqual(self.s.sample()["reason"], "native_lease_expiring")
        self.assertEqual(len(self.transports), 1)
        self.assertIsNone(self.s.io)
        self.now = 100
        self.assertEqual(self.s.sample()["reason"], "native_lease_expiring")
        self.assertEqual(len(self.transports), 1)

    def test_cleanup_failure_blocks_new_connection(self):
        self.s.sample()
        self.transports[0].fail_cleanup=True
        self.readers[0].reason="native_eof"
        self.assertEqual(self.s.sample()["reason"],"connection_cleanup_failed")
        self.now=100
        self.assert_unavailable(self.s.sample())
        self.assertEqual(len(self.transports),1)

    def test_provider_failure_never_creates_transport(self):
        def invalid():
            raise Unavailable("binding_digest_mismatch")
        self.s.binding_provider=invalid
        self.assertEqual(self.s.sample()["reason"],"binding_digest_mismatch")
        self.assertEqual(self.transports,[])

    def test_readiness_wait_does_not_exhaust_transport_budget(self):
        self.s.readiness_wait=45
        first=self.s.sample()
        self.readers[0].reason="process_unavailable"
        self.assert_unavailable(self.s.sample())
        self.failure="process_unavailable"
        for t in (1,6,11,16,21):
            self.now=t
            self.assert_unavailable(self.s.sample())
            self.assertEqual(self.s.charged_attempts,1)
            self.assertIsNone(self.s.terminal)
        self.failure=None
        self.binding=2
        self.now=26
        recovered=self.s.sample()
        self.assertEqual(recovered["status"],"observed")
        self.assertNotEqual(first["battle_id"],recovered["battle_id"])
        self.assertEqual(recovered["connection_attempt"],7)
        self.assertEqual(self.s.charged_attempts,2)
        self.assertTrue(all(x.closed==1 for x in self.transports[:-1]))

    def test_readiness_deadline_blocks_additional_attempts(self):
        self.s.readiness_wait=10
        self.failure="binding_not_ready"
        self.assert_unavailable(self.s.sample())
        self.now=5
        self.assert_unavailable(self.s.sample())
        self.now=10
        self.assertEqual(self.s.sample()["reason"],
                         "connection_readiness_budget_exhausted")
        self.assertEqual(len(self.transports),2)

    def test_readiness_cleanup_failure_still_blocks(self):
        self.s.readiness_wait=45
        def reader(io,binding):
            io.fail_cleanup=True
            raise Unavailable("binding_not_ready")
        self.s.reader_factory=reader
        self.assertEqual(self.s.sample()["reason"],"connection_cleanup_failed")
        self.now=5
        self.assert_unavailable(self.s.sample())
        self.assertEqual(len(self.transports),1)

    def test_missing_existing_permission_is_terminal(self):
        self.s.readiness_wait=45
        self.failure="existing_root_unavailable"
        self.assertEqual(self.s.sample()["reason"],"existing_root_unavailable")
        self.now=5
        self.assertEqual(self.s.sample()["connection_state"],"blocked")
        self.assertEqual(len(self.transports),1)
        self.assertEqual(self.transports[0].closed,1)

    def test_deferred_cleanup_waits_without_opening_new_transport(self):
        self.s.cleanup_wait=45
        self.s.sample()
        self.transports[0].fail_cleanup=True
        self.readers[0].reason="adb_failed"
        row=self.s.sample()
        self.assertEqual(row["reason"],"connection_cleanup_pending")
        self.assert_unavailable(row)
        self.now=2
        self.assertEqual(self.s.sample()["reason"],"connection_cleanup_pending")
        self.assertEqual(len(self.transports),1)
        self.transports[0].fail_cleanup=False
        self.now=4
        self.assert_unavailable(self.s.sample())
        self.assertEqual(len(self.transports),1)
        self.now=5
        self.binding=2
        self.assertEqual(self.s.sample()["status"],"observed")
        self.assertEqual(len(self.transports),2)

    def test_deferred_cleanup_timeout_blocks_new_transport(self):
        self.s.cleanup_wait=10
        self.s.sample()
        self.transports[0].fail_cleanup=True
        self.readers[0].reason="adb_failed"
        self.assertEqual(self.s.sample()["reason"],"connection_cleanup_pending")
        self.now=10
        self.assertEqual(self.s.sample()["reason"],"connection_cleanup_failed")
        self.assertEqual(len(self.transports),1)

    def test_deferred_cleanup_preflight_failure_preserves_ownership(self):
        self.s.cleanup_wait=45
        self.s.sample()
        original=self.transports[0]
        original.fail_cleanup=True
        self.readers[0].reason="adb_failed"
        self.s.sample()
        def missing():
            raise Unavailable("adb_transport_unavailable")
        self.s.cleanup_preflight=missing
        self.now=2
        self.assertEqual(self.s.sample()["reason"],"connection_cleanup_pending")
        self.assertIs(self.s.io,original)
        self.assertEqual(original.closed,1)
        self.assertEqual(len(self.transports),1)

    def test_long_cleanup_budget_recovers_after_original_deadline(self):
        self.s.cleanup_wait=120
        self.s.sample()
        original=self.transports[0]
        original.fail_cleanup=True
        self.readers[0].reason="adb_failed"
        self.assertEqual(self.s.sample()["reason"],"connection_cleanup_pending")
        self.now=60
        self.assertEqual(self.s.sample()["reason"],"connection_cleanup_pending")
        self.assertEqual(len(self.transports),1)
        original.fail_cleanup=False
        self.now=62
        self.assert_unavailable(self.s.sample())
        self.now=63
        self.binding=2
        self.assertEqual(self.s.sample()["status"],"observed")
        self.assertEqual(len(self.transports),2)

    def test_long_cleanup_budget_remains_finite(self):
        self.s.cleanup_wait=120
        self.s.sample()
        self.transports[0].fail_cleanup=True
        self.readers[0].reason="adb_failed"
        self.s.sample()
        self.now=120
        self.assertEqual(self.s.sample()["reason"],"connection_cleanup_failed")
        self.assertEqual(len(self.transports),1)
