import unittest

from tools.game_update.observation_stream import ManagedObservationAdapter
from tools.game_update.test_observation_recorded import row, PROFILE, SOURCE, IDENTITY


CONNECTION = "connection-a"
PENDING = dict(IDENTITY, session_id="pending:" + CONNECTION)


def managed(n, *, attempt=1, reader="session-a", inner=None, battle="battle-a"):
    return dict(row(), connection_session_id=CONNECTION, connection_sequence=n,
                connection_attempt=attempt, connection_state="connected",
                reader_session_id=reader, sequence=n if inner is None else inner,
                battle_id=battle)


def gap(n, *, attempt=1, state="disconnected", reason="native_eof"):
    return {"version": 1, "source": SOURCE, "connection_session_id": CONNECTION,
            "connection_sequence": n, "connection_attempt": attempt,
            "connection_state": state, "status": "unavailable", "reason": reason,
            "captured_ms": 110, "battle_id": None, "stage": {}, "collections": {}}


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.a = ManagedObservationAdapter(identity=PENDING,
            connection_session_id=CONNECTION, expected_source=SOURCE,
            expected_profile=PROFILE)

    def test_startup_gap_and_valid_reader(self):
        r = self.a.accept(gap(1, attempt=0))
        self.assertEqual(r["identity"], PENDING)
        self.assertIsNone(self.a.fresh(110, 30))
        r = self.a.accept(managed(2, inner=1))
        self.assertEqual(r["identity"]["session_id"], "session-a")
        self.assertEqual(r["identity"]["account_scope"], PENDING["account_scope"])
        self.assertEqual(r["stage"]["dp"]["value"], 0)
        self.assertEqual(self.a.fresh(110, 30)["stage"], {})
        self.assertEqual(self.a.fresh(110, 30)["collections"], {})

    def test_disconnect_and_new_reader_same_stage(self):
        self.a.accept(managed(1))
        self.a.accept(gap(2))
        self.assertIsNone(self.a.fresh(110, 30))
        b = self.a.accept(managed(3, attempt=2, reader="session-b", inner=1))
        self.assertEqual(b["identity"]["session_id"], "session-b")
        self.assertEqual(b["sequence"], 3)
        self.assertEqual(b["battle_id"], "battle-a")

    def test_reject_old_reader_after_disconnect(self):
        self.a.accept(managed(1))
        self.a.accept(gap(2))
        with self.assertRaises(ValueError):
            self.a.accept(managed(3, attempt=2))
        self.assertIsNone(self.a.inspect())

    def test_reject_new_reader_without_boundary(self):
        self.a.accept(managed(1))
        with self.assertRaises(ValueError):
            self.a.accept(managed(2, reader="session-b", attempt=2))
        self.assertIsNone(self.a.fresh(110, 30))

    def test_reject_reused_epoch(self):
        self.a.accept(managed(1))
        self.a.accept(gap(2))
        self.a.accept(managed(3, attempt=2, reader="session-b"))
        self.a.accept(gap(4, attempt=2))
        with self.assertRaises(ValueError):
            self.a.accept(managed(5, attempt=3, reader="session-a"))
        self.assertIsNone(self.a.inspect())

    def test_unverified_epoch_never_claims_data(self):
        r = managed(1)
        r.update(status="unavailable", reason="lifecycle_not_playing",
                 battle_id=None, stage={}, collections={})
        r.pop("profile_sha256")
        r["lifecycle_observation"] = {"phase": "outside_battle"}
        s = self.a.accept(r)
        self.assertEqual(s["phase"], "unavailable")
        self.assertEqual(s["identity"], PENDING)
        self.assertIsNone(self.a.fresh(110, 30))
        self.a.accept(managed(2))

    def test_observed_label_without_lifecycle_does_not_authenticate(self):
        r = managed(1)
        del r["lifecycle_observation"]
        result = self.a.accept(r)
        self.assertEqual(result["identity"], PENDING)
        self.assertEqual(result["phase"], "unavailable")
        self.assertIsNone(self.a.fresh(110, 30))
        self.assertEqual(self.a.accept(managed(2, reader="session-b"))["identity"]["session_id"],
                         "session-b")

    def test_unverified_restart_does_not_consume_epoch(self):
        self.a.accept(managed(1))
        self.a.accept(gap(2))
        r = managed(3, reader="session-b", attempt=2)
        del r["lifecycle_observation"]
        self.assertEqual(self.a.accept(r)["identity"]["session_id"], "session-a")
        self.assertIsNone(self.a.fresh(110, 30))
        result = self.a.accept(managed(4, reader="session-c", attempt=2))
        self.assertEqual(result["identity"]["session_id"], "session-c")

    def test_expired_startup_keeps_reason_without_authentication(self):
        r = managed(1)
        r.update(status="unavailable", reason="sample_expired",
                 battle_id=None, stage={}, collections={})
        result = self.a.accept(r)
        self.assertEqual(result["reason"], "sample_expired")
        self.assertEqual(result["identity"], PENDING)
        self.assertEqual(result["collections"], {})
        self.assertIsNone(self.a.fresh(110, 30))
        self.a.accept(managed(2))

    def test_expired_verified_epoch_revokes_data_without_retiring_battle(self):
        self.a.accept(managed(1))
        r = managed(2)
        r.update(status="unavailable", reason="sample_expired",
                 battle_id=None, stage={}, collections={})
        result = self.a.accept(r)
        self.assertEqual(result["reason"], "sample_expired")
        self.assertEqual(result["identity"]["session_id"], "session-a")
        self.assertEqual(result["collections"], {})
        self.assertIsNone(self.a.fresh(110, 30))
        self.assertEqual(self.a.accept(managed(3))["battle_id"], "battle-a")

    def test_connected_outside_and_new_battle(self):
        self.a.accept(managed(1))
        r = managed(2)
        r.update(status="unavailable", reason="lifecycle_not_playing",
                 battle_id=None, stage={}, collections={},
                 lifecycle_observation={"phase": "finished"})
        self.assertEqual(self.a.accept(r)["phase"], "outside")
        self.assertIsNone(self.a.fresh(110, 30))
        self.a.accept(managed(3, battle="battle-b"))
        self.assertEqual(self.a.inspect()["battle_id"], "battle-b")

    def test_pins_and_order_fail_closed(self):
        self.a.accept(managed(1))
        for changes in ({"source": "other"}, {"connection_session_id": "other"},
                        {"profile_sha256": "b" * 64}, {"sequence": 1},
                        {"connection_sequence": 1}, {"captured_ms": 109},
                        {"connection_attempt": 0}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    self.a.accept(dict(managed(2), **changes))
                self.assertIsNone(self.a.inspect())
        self.a.accept(managed(3))

    def test_unsupported_is_explicit_and_terminal(self):
        r = self.a.accept(gap(1, state="blocked", reason="build_mismatch"))
        self.assertEqual(r["status"], "unsupported")
        with self.assertRaises(ValueError):
            self.a.accept(managed(2, attempt=2))
        self.assertIsNone(self.a.inspect())

    def test_gap_cannot_carry_old_data(self):
        self.a.accept(managed(1))
        with self.assertRaises(ValueError):
            self.a.accept(dict(gap(2), stage={"dp": 10}))
        self.assertIsNone(self.a.inspect())

    def test_no_mutable_alias(self):
        raw = managed(1)
        r = self.a.accept(raw)
        raw["counter_observation"]["fields"]["dp"]["value"] = 99
        r["stage"]["dp"]["value"] = 88
        self.assertEqual(self.a.inspect()["stage"]["dp"]["value"], 0)

    def test_many_battles_and_reconnects(self):
        # Entirely synthetic, no device/time delay. Exercise repeated transitions,
        # explicit gaps and fresh reader epochs over 120 simulated battles.
        n = 0
        for attempt in range(1, 4):
            reader = f"reader-{attempt}"
            for battle in range(40):
                n += 1
                self.a.accept(managed(n, attempt=attempt, reader=reader,
                                      battle=f"battle-{battle}"))
                self.assertEqual(self.a.fresh(110, 30)["collections"], {})
                n += 1
                done = managed(n, attempt=attempt, reader=reader)
                done.update(status="unavailable", reason="lifecycle_not_playing",
                            battle_id=None, stage={}, collections={},
                            lifecycle_observation={"phase": "finished"})
                self.a.accept(done)
                self.assertIsNone(self.a.fresh(110, 30))
            n += 1
            self.a.accept(gap(n, attempt=attempt))
            self.assertIsNone(self.a.inspect()["battle_id"])
        self.assertEqual(n, 243)


    def test_extended_synthetic_stream_with_expiry_and_duplicate_faults(self):
        # Virtual timestamps only; no external process or source is accessed.
        # Each epoch contains valid samples, expired gaps, invalid duplicates,
        # explicit battle retirement, and a disconnected boundary.
        n = 0
        for attempt in range(1, 21):
            reader = f"synthetic-{attempt}"
            for battle in range(100):
                bid = f"battle-{battle}"
                n += 1
                r = managed(n, attempt=attempt, reader=reader, battle=bid)
                accepted = self.a.accept(r)
                self.assertEqual(accepted["battle_id"], bid)
                self.assertEqual(self.a.fresh(110, 30)["stage"], {})
                self.assertIsNone(self.a.fresh(141, 30))
                n += 1
                expired = managed(n, attempt=attempt, reader=reader, battle=bid)
                expired.update(status="unavailable", reason="sample_expired",
                               battle_id=None, stage={}, collections={})
                self.assertEqual(self.a.accept(expired)["reason"], "sample_expired")
                self.assertIsNone(self.a.fresh(110, 30))
                with self.assertRaises(ValueError):
                    self.a.accept(r)
                self.assertIsNone(self.a.inspect())
                n += 1
                self.assertEqual(self.a.accept(managed(n, attempt=attempt, reader=reader,
                                                       battle=bid))["battle_id"], bid)
                n += 1
                done = managed(n, attempt=attempt, reader=reader, battle=bid)
                done.update(status="unavailable", reason="lifecycle_not_playing",
                            battle_id=None, stage={}, collections={},
                            lifecycle_observation={"phase": "finished"})
                self.a.accept(done)
                self.assertIsNone(self.a.fresh(110, 30))
            n += 1
            self.a.accept(gap(n, attempt=attempt))
            self.assertIsNone(self.a.fresh(110, 30))
        self.assertEqual(n, 8020)


if __name__ == "__main__":
    unittest.main()
