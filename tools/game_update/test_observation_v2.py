import unittest

from tools.game_update.observation_v2 import ObservationCursor, validate_snapshot


def identity(session="session-a", account="synthetic-account", **changes):
    return dict({"kind": "synthetic", "producer": "fixture",
                 "producer_version": "2", "build_id": "fixture-v2",
                 "account_scope": account, "session_id": session,
                 "clock_id": "fixture-clock"}, **changes)


def current(value, time=100, frame=10, provenance="synthetic"):
    return {"state": "current", "value": value, "sampled_ms": time,
            "frame": frame, "provenance": provenance}


def unknown(reason="unverified"):
    return {"state": "unavailable", "reason": reason}


def stone(r, c, origin):
    return {"instance_id": f"stone-{r}-{c}", "fields": {
        "tile": current({"row": r, "col": c}), "origin": current(origin)}}


def snapshot():
    return {"version": 2, "identity": identity(), "sequence": 1,
            "capture_start_ms": 90, "captured_ms": 110,
            "phase": "active", "battle_id": "battle-a",
            "coordinates": "bottom-left-row-col", "status": "ready",
            "stage": {"dp": current(0), "paused": current(False),
                      "rows": current(8), "cols": current(11),
                      "slot_limit": current(8), "occupied_slots": current(8),
                      "slots": current(0), "stone_stock": current(5),
                      "missed": unknown(), "total_enemies": current(35),
                      "progress": current(13)},
            "collections": {
                "allies": {"membership": current("partial"), "entities": []},
                "enemies": {"membership": current("complete"), "entities": []},
                "stones": {"membership": current("complete"), "entities": [
                    stone(r, c, o) for r, c, o in [
                        (3, 0, "manual"), (6, 4, "manual"), (0, 3, "generated"),
                        (0, 6, "generated"), (2, 6, "generated"), (4, 0, "generated"),
                        (5, 1, "generated"), (7, 4, "generated")]]},
            }}


def nonbattle(s, phase, seq, status="ready"):
    result = dict(s, phase=phase, sequence=seq, battle_id=None,
                  stage={}, collections={}, status=status)
    if status != "ready":
        result["reason"] = "fixture error"
    return result


class ObservationV2Tests(unittest.TestCase):
    def setUp(self):
        self.s = snapshot()
        self.c = ObservationCursor(identity())

    def test_positions_stock_and_membership_separate(self):
        self.c.accept(self.s)
        r = self.c.fresh(110, 30)
        self.assertEqual(r["stage"]["dp"]["value"], 0)
        self.assertIs(r["stage"]["paused"]["value"], False)
        self.assertNotIn("missed", r["stage"])
        self.assertEqual(r["stage"]["stone_stock"]["value"], 5)
        stones = r["collections"]["stones"]
        self.assertEqual(stones["membership"]["value"], "complete")
        self.assertEqual(len(stones["entities"]), 8)
        self.assertEqual(r["collections"]["allies"]["membership"]["value"], "partial")
        self.assertEqual(r["collections"]["enemies"]["membership"]["value"], "complete")

    def test_freshness_uses_sample_not_capture_and_keeps_provenance(self):
        self.s["stage"]["dp"] = current(0, time=90)
        self.c.accept(self.s)
        self.assertIsNone(self.c.fresh(109, 100))
        r = self.c.fresh(120, 25)
        self.assertNotIn("dp", r["stage"])
        self.assertEqual(r["stage"]["slots"]["frame"], 10)
        self.assertEqual(r["stage"]["slots"]["provenance"], "synthetic")
        self.assertIsNone(self.c.fresh(136, 25))

    def test_delayed_snapshot_keeps_individual_freshness_boundary(self):
        # A long acquisition bracket is not the age of every field.
        self.s.update(capture_start_ms=0, captured_ms=300)
        self.s["stage"]["dp"] = current(0, time=49)
        self.s["stage"]["slots"] = current(0, time=50)
        self.s["stage"]["stone_stock"] = current(5, time=299)
        self.c.accept(self.s)
        r = self.c.fresh(300, 250)
        self.assertNotIn("dp", r["stage"])
        self.assertEqual(r["stage"]["slots"]["value"], 0)
        self.assertEqual(r["stage"]["stone_stock"]["value"], 5)
        self.assertNotIn("slots", self.c.fresh(301, 250)["stage"])
        self.assertIsNone(self.c.fresh(551, 250))

    def test_fresh_entity_does_not_override_expired_membership(self):
        self.s.update(capture_start_ms=0, captured_ms=300)
        stones = self.s["collections"]["stones"]
        stones["membership"] = current("complete", time=49)
        for entity in stones["entities"]:
            for field in entity["fields"].values():
                field["sampled_ms"] = 299
        self.c.accept(self.s)
        self.assertNotIn("stones", self.c.fresh(300, 250)["collections"])
        self.assertEqual(len(self.c.inspect()["collections"]["stones"]["entities"]), 8)

    def test_stale_entity_fields_do_not_borrow_membership_freshness(self):
        self.s.update(capture_start_ms=0, captured_ms=300)
        stones = self.s["collections"]["stones"]
        stones["membership"] = current("complete", time=300)
        for entity in stones["entities"]:
            entity["fields"]["tile"]["sampled_ms"] = 49
            entity["fields"]["origin"]["sampled_ms"] = 300
        self.c.accept(self.s)
        r = self.c.fresh(300, 250)["collections"]["stones"]
        self.assertEqual(len(r["entities"]), 8)
        self.assertTrue(all(set(e["fields"]) == {"origin"} for e in r["entities"]))

    def test_capture_window_invalid(self):
        self.s["stage"]["dp"] = current(0, time=89)
        with self.assertRaises(ValueError):
            self.c.accept(self.s)

    def test_catalog_and_historical_not_current(self):
        self.s["stage"]["dp"] = dict(current(0), state="historical", reason="old")
        self.s["stage"]["lives"] = {"state": "static", "value": 3,
                                   "sampled_ms": 1, "provenance": "catalog",
                                   "reason": "catalog"}
        self.c.accept(self.s)
        r = self.c.fresh(110, 20)
        self.assertNotIn("dp", r["stage"])
        self.assertNotIn("lives", r["stage"])
        self.s["stage"]["dp"] = current(1, provenance="catalog")
        with self.assertRaises(ValueError):
            validate_snapshot(self.s)

    def test_unknown_collection_cannot_carry_entities(self):
        self.s["collections"]["stones"]["membership"] = unknown()
        with self.assertRaises(ValueError):
            validate_snapshot(self.s)
        self.s["collections"]["stones"].pop("entities")
        self.c.accept(self.s)
        self.assertNotIn("stones", self.c.fresh(110, 30)["collections"])

    def test_duplicate_tile_rejected_even_with_different_instance(self):
        self.s["collections"]["stones"]["entities"].append(
            dict(stone(3, 0, "generated"), instance_id="other"))
        with self.assertRaisesRegex(ValueError, "duplicate Stone"):
            validate_snapshot(self.s)

    def test_same_frame_inconsistent_slots_rejected(self):
        self.s["stage"]["slots"] = current(1)
        with self.assertRaisesRegex(ValueError, "slot"):
            validate_snapshot(self.s)
        self.s["stage"]["slots"]["frame"] = 11
        validate_snapshot(self.s)

    def test_tile_bounds_and_maximums(self):
        self.s["collections"]["stones"]["entities"][0] = stone(8, 0, "manual")
        with self.assertRaisesRegex(ValueError, "outside map"):
            validate_snapshot(self.s)
        self.s = snapshot()
        self.s["collections"]["allies"]["entities"] = [
            {"instance_id": "a", "fields": {"hp": current(11), "max_hp": current(10)}}]
        with self.assertRaisesRegex(ValueError, "maximum"):
            validate_snapshot(self.s)

    def test_pause_resume_and_transition_gap_preserve_identity_not_data(self):
        self.c.accept(self.s)
        self.c.accept(nonbattle(self.s, "transition", 2))
        self.assertIsNone(self.c.fresh(110, 30))
        p = dict(self.s, sequence=3, phase="paused",
                 stage=dict(self.s["stage"], paused=current(True)))
        self.c.accept(p)
        self.assertEqual(self.c.fresh(110, 30)["phase"], "paused")
        self.c.accept(dict(self.s, sequence=4))
        self.assertEqual(self.c.fresh(110, 30)["battle_id"], "battle-a")

    def test_outside_then_same_stage_new_battle_and_no_reuse(self):
        self.c.accept(self.s)
        self.c.accept(nonbattle(self.s, "outside", 2))
        self.assertIsNone(self.c.fresh(110, 30))
        with self.assertRaisesRegex(ValueError, "retired battle"):
            self.c.accept(dict(self.s, sequence=3))
        self.c.accept(dict(self.s, sequence=4, battle_id="battle-b",
                           collections={}, stage={}))
        r = self.c.fresh(110, 30)
        self.assertEqual(r["collections"], {})
        self.assertEqual(r["stage"], {})

    def test_unsupported_is_explicit_and_never_exposes_prior_data(self):
        self.c.accept(self.s)
        self.c.accept(nonbattle(self.s, "unavailable", 2, "unsupported"))
        self.assertIsNone(self.c.fresh(110, 30))
        self.assertEqual(self.c.latest_status()["status"], "unsupported")
        with self.assertRaises(ValueError):
            self.c.accept(dict(self.s, sequence=3, status="unsupported"))
        self.assertIsNone(self.c.latest_status())

    def test_reconnect_explicit_same_account_new_session(self):
        self.c.accept(self.s)
        new = identity(session="session-b", clock_id="new-clock")
        self.c.rebind(new)
        self.assertIsNone(self.c.fresh(110, 30))
        with self.assertRaises(ValueError):
            self.c.accept(self.s)
        self.c.accept(dict(self.s, identity=new))
        self.assertIsNotNone(self.c.fresh(110, 30))
        with self.assertRaisesRegex(ValueError, "account"):
            self.c.rebind(identity(session="session-c", account="other"))
        self.assertIsNone(self.c.fresh(110, 30))
        with self.assertRaisesRegex(ValueError, "reuse"):
            self.c.rebind(identity())

    def test_rejection_revokes_projection_but_not_sequence_guard(self):
        self.c.accept(self.s)
        with self.assertRaises(ValueError):
            self.c.accept(self.s)
        self.assertIsNone(self.c.fresh(110, 30))
        with self.assertRaises(ValueError):
            self.c.accept(dict(self.s, sequence=0))
        self.c.accept(dict(self.s, sequence=2))
        self.assertIsNotNone(self.c.fresh(110, 30))

    def test_no_aliasing_and_no_raw_fields(self):
        self.c.accept(self.s)
        self.s["stage"]["dp"]["value"] = 99
        r = self.c.fresh(110, 30)
        r["stage"]["dp"]["value"] = 88
        self.assertEqual(self.c.fresh(110, 30)["stage"]["dp"]["value"], 0)
        self.s["raw_address"] = 123
        with self.assertRaises(ValueError):
            validate_snapshot(self.s)

    def test_malformed_version_kind_pause_and_unknown(self):
        for changes in ({"version": True}, {"version": 1}, {"phase": []},
                        {"phase": "paused"}, {"coordinates": "screen"}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    validate_snapshot(dict(self.s, **changes))
        with self.assertRaises(ValueError):
            validate_snapshot(dict(self.s, identity=identity(kind="unexpected")))
        self.s["stage"]["missed"]["value"] = 0
        with self.assertRaises(ValueError):
            validate_snapshot(self.s)

    def test_candidate_not_promoted_to_current(self):
        self.s["stage"]["dp"] = dict(current(0), state="candidate", reason="unverified")
        stones = self.s["collections"]["stones"]
        stones["membership"] = dict(current("complete"), state="candidate", reason="limited evidence")
        for entity in stones["entities"]:
            for k, f in entity["fields"].items():
                entity["fields"][k] = dict(f, state="candidate", reason="limited evidence")
        self.c.accept(self.s)
        r = self.c.fresh(110, 30)
        self.assertNotIn("dp", r["stage"])
        self.assertNotIn("stones", r["collections"])
        self.assertEqual(self.c.inspect()["stage"]["dp"]["value"], 0)
        del self.s["stage"]["dp"]["reason"]
        with self.assertRaises(ValueError):
            validate_snapshot(self.s)

    def test_missing_fields_never_merge(self):
        self.c.accept(self.s)
        self.c.accept(dict(self.s, sequence=2, stage={}, collections={}))
        r = self.c.fresh(110, 30)
        self.assertEqual(r["stage"], {})
        self.assertEqual(r["collections"], {})


if __name__ == "__main__":
    unittest.main()
