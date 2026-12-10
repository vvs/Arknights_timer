import hashlib
import json
import unittest

from tools.game_update.observation_recorded import normalize_recording
from tools.game_update.observation_v2 import ObservationCursor

PROFILE = "a" * 64
SOURCE = "synthetic-recording-source"
IDENTITY = {"kind": "offline", "producer": "fixture", "producer_version": "1",
            "build_id": "fixture-build", "account_scope": "fixture-account",
            "session_id": "session-a", "clock_id": "fixture-clock"}


def row():
    return {"version": 1, "source": SOURCE, "profile_sha256": PROFILE,
            "reader_session_id": "session-a", "sequence": 1, "captured_ms": 110,
            "sample_duration_ms": 20, "battle_id": "battle-a", "status": "observed",
            "stage": {"fixed_frame": {"state": "current", "value": 10, "sampled_ms": 100}},
            "lifecycle_observation": {"status": "candidate_observed", "phase": "playing",
                                      "sampled_ms": 101},
            "counter_observation": {"status": "candidate_observed", "sampled_ms": 102,
                                    "frame": 10, "fields": {
                                        "dp": {"state": "candidate", "value": 0},
                                        "valid_missed": {"state": "candidate", "value": 0},
                                        "available_slots": {"state": "candidate", "value": 0}}},
            "unit_observation": {"status": "candidate_observed", "sampled_ms": 100,
                                 "frame": 10, "collections": {
                                     "allies": {"membership": "complete", "entities": [
                                         {"instance_candidate": "a", "type_id": "test-unit",
                                          "class_name": "Character",
                                          "tile_candidate": {"row": 1, "col": 2}}]}}}}


def parse(rows, **changes):
    raw = json.dumps({"rows": rows}).encode("utf-8")
    args = dict(expected_sha256=hashlib.sha256(raw).hexdigest(),
                identity=IDENTITY, expected_source=SOURCE, expected_profile=PROFILE,
                encoding="bracket-json")
    return normalize_recording(raw, **dict(args, **changes))


class RecordedTests(unittest.TestCase):
    def test_candidate_only_and_partial_coverage(self):
        r = parse([row()])[0]
        self.assertEqual(r["stage"]["dp"]["value"], 0)
        self.assertEqual(r["stage"]["missed"]["state"], "candidate")
        self.assertEqual(r["stage"]["slots"]["provenance"], "derived")
        self.assertEqual(r["collections"]["allies"]["membership"]["value"], "partial")
        self.assertEqual(r["collections"]["stones"]["membership"]["state"], "unavailable")
        c = ObservationCursor(IDENTITY)
        c.accept(r)
        self.assertEqual(c.fresh(110, 30)["stage"], {})
        self.assertEqual(c.fresh(110, 30)["collections"], {})

    def test_source_pins(self):
        for changes in ({"expected_sha256": "0"*64}, {"expected_source": "wrong"},
                        {"expected_profile": "b"*64},
                        {"identity": dict(IDENTITY, kind="runtime")},
                        {"identity": dict(IDENTITY, session_id="wrong")}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    parse([row()], **changes)

    def test_transition_and_new_battle(self):
        a = row()
        gap = dict(a, sequence=2, status="unavailable",
                   reason="lifecycle_transition_during_sample")
        paused = dict(a, sequence=3, lifecycle_observation=dict(
            a["lifecycle_observation"], phase="paused"))
        done = dict(a, sequence=4, status="unavailable", reason="lifecycle_not_playing",
                    lifecycle_observation={"phase": "finished"})
        b = dict(a, sequence=5, battle_id="battle-b")
        out = parse([a, gap, paused, done, b])
        self.assertEqual([x["phase"] for x in out],
                         ["active", "transition", "paused", "outside", "active"])
        self.assertEqual(out[1]["stage"], {})
        self.assertEqual(out[3]["collections"], {})
        with self.assertRaises(ValueError):
            parse([a, done, dict(a, sequence=5)])

    def test_missing_lifecycle_never_exposes_data(self):
        a = row()
        del a["lifecycle_observation"]
        r = parse([a])[0]
        self.assertEqual(r["phase"], "unavailable")
        self.assertEqual(r["stage"], {})
        self.assertEqual(r["collections"], {})

    def test_raw_unknown_fields_not_passed_through(self):
        a = row()
        a["raw_pointer"] = 123
        item = a["unit_observation"]["collections"]["allies"]["entities"][0]
        item["raw_pointer"] = 123
        item["previous_position_candidate"] = {"x": 1, "y": 2}
        r = parse([a])[0]
        self.assertNotIn("raw_pointer", r)
        fields = r["collections"]["allies"]["entities"][0]["fields"]
        self.assertNotIn("raw_pointer", fields)
        self.assertNotIn("position", fields)

    def test_all_or_nothing_sequence(self):
        with self.assertRaises(ValueError):
            parse([row(), row()])


if __name__ == "__main__":
    unittest.main()
