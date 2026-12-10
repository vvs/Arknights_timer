import hashlib
import json
import unittest
from pathlib import Path

from tools.game_update.observation_replay import ClockBounds, replay

FIXTURE = Path(__file__).parent / "fixtures" / "observation_sequence_v1.json"
PIN = "8d4d993aa33187e0741e51eadc8e42e84bef56b8b121cd4db3f11eb320a2d747"
IDENTITY = {
    "source": "synthetic", "producer": "offline-sequence-fixture",
    "producer_version": "1", "dataset_id": "battle-sequence-v1",
    "clock_id": "fixture-source-ms",
}
CLOCK = ClockBounds("fixture-source-ms", 990, 1010)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.data = json.loads(self.raw)

    def run_pinned(self, raw=None, pin=PIN, identity=None, clock=CLOCK):
        return replay(self.raw if raw is None else raw, expected_sha256=pin,
                      expected_identity=IDENTITY if identity is None else identity,
                      clock=clock)

    def run_mutated(self, clock=CLOCK):
        raw = json.dumps(self.data).encode("utf-8")
        return self.run_pinned(raw, hashlib.sha256(raw).hexdigest(), clock=clock)

    def test_representative_battle_sequence(self):
        result = self.run_pinned()
        self.assertEqual(len(result), 10)
        before, opening, deployed, paused, stale, resumed, missing, empty, new, next_frame = result
        self.assertTrue(all(v is None for v in before["stage"].values()))
        self.assertEqual(opening["stage"]["dp"], 0)
        self.assertEqual(opening["stage"]["lives"], 3)
        self.assertEqual(opening["collections"]["enemies"],
                         {"membership": "complete", "entities": []})
        self.assertEqual(deployed["stage"]["slots"], 0)
        self.assertIsNone(deployed["stage"]["lives"])
        allies = deployed["collections"]["allies"]["entities"]
        self.assertEqual([x["instance_id"] for x in allies], ["a1", "a2"])
        self.assertEqual([x["fields"]["type_id"] for x in allies],
                         ["reserve-melee", "reserve-melee"])
        self.assertEqual(deployed["collections"]["enemies"]["entities"][0]["fields"]["hp"], 100)
        self.assertTrue(paused["stage"]["paused"])
        self.assertEqual(paused["stage"]["game_time_s"], deployed["stage"]["game_time_s"])
        self.assertIsNone(paused["stage"]["stone_stock"])
        self.assertEqual(paused["collections"]["enemies"],
                         {"membership": "partial", "entities": []})
        self.assertNotIn("hp", paused["collections"]["allies"]["entities"][0]["fields"])
        self.assertEqual(paused["collections"]["allies"]["entities"][1]["fields"]["hp"], 0)
        self.assertTrue(all(v is None for v in stale["stage"].values()))
        self.assertTrue(all(v is None for v in stale["collections"].values()))
        self.assertFalse(resumed["stage"]["paused"])
        self.assertEqual(resumed["collections"]["enemies"]["entities"][0]["fields"]["hp"], 50)
        self.assertEqual(len(resumed["collections"]["allies"]["entities"]), 1)
        self.assertIsNone(missing["collections"]["enemies"])
        self.assertEqual(empty["stage"]["defeated"], 1)
        self.assertEqual(empty["collections"]["enemies"],
                         {"membership": "complete", "entities": []})
        self.assertEqual(new["battle_id"], "battle-B")
        self.assertTrue(all(v is None for v in new["stage"].values()))
        self.assertTrue(all(v is None for v in new["collections"].values()))
        self.assertEqual(next_frame["stage"]["stage_id"], opening["stage"]["stage_id"])
        self.assertEqual(next_frame["stage"]["game_time_s"], 0)
        self.assertIsNone(next_frame["stage"]["defeated"])
        self.assertEqual(next_frame["collections"]["allies"]["entities"], [])

    def test_raw_digest_mismatch(self):
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.run_pinned(self.raw + b" ")

    def test_invalid_digest(self):
        with self.assertRaisesRegex(ValueError, "invalid pinned digest"):
            self.run_pinned(pin="not-a-hash")

    def test_provenance_mismatch_even_with_valid_digest(self):
        self.data["identity"]["producer_version"] = "2"
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            self.run_mutated()

    def test_invalid_source_kind(self):
        identity = dict(IDENTITY, source="live")
        with self.assertRaisesRegex(ValueError, "offline identity"):
            self.run_pinned(identity=identity)

    def test_replay_version_mismatch(self):
        self.data["version"] = 2
        with self.assertRaisesRegex(ValueError, "unsupported replay version"):
            self.run_mutated()

    def test_snapshot_version_mismatch(self):
        self.data["events"][2]["snapshot"]["version"] = 2
        with self.assertRaisesRegex(ValueError, "unsupported contract version"):
            self.run_mutated()

    def test_duplicate_json_key(self):
        raw = self.raw.replace(b'"version": 1,', b'"version": 1, "version": 1,', 1)
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            self.run_pinned(raw, hashlib.sha256(raw).hexdigest())

    def test_non_json_constant(self):
        raw = self.raw.replace(b'"version": 1,', b'"version": NaN,', 1)
        with self.assertRaisesRegex(ValueError, "non-JSON constant"):
            self.run_pinned(raw, hashlib.sha256(raw).hexdigest())

    def test_clock_domain_mismatch(self):
        with self.assertRaisesRegex(ValueError, "clock domain mismatch"):
            self.run_pinned(clock=ClockBounds("other-clock", 990, 1010))

    def test_clock_bounds_validation(self):
        for lo, hi in [(1010, 990), (False, 1010), (990.0, 1010)]:
            with self.subTest(lo=lo, hi=hi):
                with self.assertRaisesRegex(ValueError, "invalid clock bounds"):
                    ClockBounds("fixture-source-ms", lo, hi)

    def test_worst_case_age_not_midpoint(self):
        self.data["events"][3]["max_age_ms"] = 40
        self.assertEqual(self.run_mutated()[1]["stage"]["dp"], 0)
        self.data["events"][3]["max_age_ms"] = 39
        self.assertIsNone(self.run_mutated()[1]["stage"]["dp"])

    def test_future_capture_uncertainty_at_receipt(self):
        self.data["events"][2]["at_ms"] = 1105
        with self.assertRaisesRegex(ValueError, "future at receipt"):
            self.run_mutated()

    def test_prebattle_capture_uncertainty(self):
        self.data["events"][0]["at_ms"] = 1100
        self.data["events"][1]["at_ms"] = 1100
        with self.assertRaisesRegex(ValueError, "predate explicit battle start"):
            self.run_mutated()

    def test_explicit_transition_required(self):
        # Find and remove battle-B start without relying on a stage name.
        self.data["events"] = [e for e in self.data["events"]
                               if not (e["kind"] == "start" and e["battle_id"] == "battle-B")]
        with self.assertRaisesRegex(ValueError, "source or battle mismatch"):
            self.run_mutated()

    def test_duplicate_battle_start_rejected(self):
        start = next(e for e in self.data["events"] if e.get("battle_id") == "battle-B")
        start["battle_id"] = "battle-A"
        with self.assertRaisesRegex(ValueError, "repeated battle ID"):
            self.run_mutated()

    def test_no_query_before_start(self):
        self.data["events"].pop(0)
        with self.assertRaisesRegex(ValueError, "explicit battle start"):
            self.run_mutated()

    def test_regressed_consumer_clock(self):
        self.data["events"][3]["at_ms"] = 1129
        with self.assertRaisesRegex(ValueError, "consumer clock regressed"):
            self.run_mutated()

    def test_regressed_source_clock_across_battles(self):
        last = self.data["events"][-2]["snapshot"]
        last["captured_ms"] = 799
        last["stage"] = {}
        last["collections"] = {}
        with self.assertRaisesRegex(ValueError, "source clock regressed"):
            self.run_mutated()

    def test_unknown_event(self):
        self.data["events"][-1]["kind"] = "unrecognized"
        with self.assertRaisesRegex(ValueError, "unknown replay event"):
            self.run_mutated()

    def test_wrong_source_on_snapshot(self):
        self.data["events"][2]["snapshot"]["source"] = "offline"
        with self.assertRaisesRegex(ValueError, "source or battle mismatch"):
            self.run_mutated()


if __name__ == "__main__":
    unittest.main()
