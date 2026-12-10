import unittest

from tools.game_update.observation_stones import normalize_stones
from tools.game_update.test_observation_recorded import parse, row


def domain():
    # Synthetic timing envelope; coordinates reproduce the separately
    # accepted historical reference, not a new game observation.
    records = [
        {"tile": {"row": r, "col": c}, "origin": origin, "triggered": trigger}
        for r, c, origin, trigger in [
            (3, 0, "manual", True), (6, 4, "manual", True),
            (0, 3, "generated", False), (0, 6, "generated", False),
            (2, 6, "generated", False), (4, 0, "generated", True),
            (5, 1, "generated", True), (7, 4, "generated", True)]]
    return {"status": "candidate_observed", "scope": "stone_position_records",
            "reader_session_id": "session-a", "battle_id": "battle-a",
            "frame": 10, "sampled_ms": 100, "validated_ms": 105,
            "dimensions": {"rows": 8, "cols": 11,
                           "coordinates": "bottom-left-row-col"},
            "coverage": "complete_registry", "records": records}


def normalize(d, **kwargs):
    args = dict(reader_session_id="session-a", battle_id="battle-a", frame=10,
                capture_start_ms=90, captured_ms=110, stage_dimensions=(8, 11))
    return normalize_stones(d, **dict(args, **kwargs))


class StoneTests(unittest.TestCase):
    def assert_unavailable(self, result):
        self.assertEqual(result["membership"]["state"], "unavailable")
        self.assertNotIn("entities", result)

    def test_eight_positions_and_origins(self):
        r = normalize(domain())
        self.assertEqual(r["membership"]["state"], "candidate")
        self.assertEqual(r["membership"]["value"], "partial")
        self.assertEqual(len(r["entities"]), 8)
        locations = {(e["fields"]["tile"]["value"]["row"],
                      e["fields"]["tile"]["value"]["col"]):
                     e["fields"]["origin"]["value"] for e in r["entities"]}
        self.assertEqual({p for p, origin in locations.items() if origin == "manual"},
                         {(3, 0), (6, 4)})
        self.assertEqual({p for p, origin in locations.items() if origin == "generated"},
                         {(0, 3), (0, 6), (2, 6), (4, 0), (5, 1), (7, 4)})
        self.assertFalse(r["entities"][2]["fields"]["triggered"]["value"])

    def test_wrong_epoch_frame_or_window_unavailable(self):
        for changes in ({"reader_session_id": "old"}, {"battle_id": "old"},
                        {"frame": 11}, {"frame": True}, {"sampled_ms": 89},
                        {"validated_ms": 111}, {"validated_ms": 99}):
            with self.subTest(changes=changes):
                self.assert_unavailable(normalize(dict(domain(), **changes)))

    def test_dimension_mismatch_and_bounds(self):
        self.assert_unavailable(normalize(domain(), stage_dimensions=(9, 11)))
        d = domain()
        d["records"][0]["tile"]["row"] = 8
        self.assert_unavailable(normalize(d))
        d = domain()
        d["records"][0]["tile"]["row"] = True
        self.assert_unavailable(normalize(d))

    def test_duplicate_and_invalid_origin_trigger(self):
        d = domain()
        d["records"].append(d["records"][0])
        self.assert_unavailable(normalize(d))
        for key, value in (("origin", "guessed"), ("triggered", 1), ("pointer", 123)):
            d = domain()
            d["records"][0][key] = value
            self.assert_unavailable(normalize(d))

    def test_missing_and_empty_registry_distinct(self):
        self.assert_unavailable(normalize(None))
        self.assert_unavailable(normalize({"status": "unavailable"}))
        d = domain()
        d["records"] = []
        r = normalize(d)
        self.assertEqual(r["membership"]["value"], "partial")
        self.assertEqual(r["entities"], [])

    def test_missing_timing_not_fabricated(self):
        d = domain()
        del d["sampled_ms"]
        self.assert_unavailable(normalize(d))

    def test_optional_domain_failure_does_not_discard_core(self):
        a = row()
        a["stone_observation"] = dict(domain(), frame=99)
        r = parse([a])[0]
        self.assertEqual(r["stage"]["dp"]["value"], 0)
        self.assert_unavailable(r["collections"]["stones"])

    def test_normalized_row_preserves_domain_independent_of_stock(self):
        a = row()
        a["stone_observation"] = domain()
        a["counter_observation"]["fields"]["stone_stock"] = {
            "state": "candidate", "value": 5}
        r = parse([a])[0]
        self.assertEqual(r["stage"]["stone_stock"]["value"], 5)
        self.assertEqual(len(r["collections"]["stones"]["entities"]), 8)
        self.assertEqual(r["stage"]["rows"]["value"], 8)
        self.assertEqual(r["stage"]["cols"]["value"], 11)
        self.assertEqual(r["collections"]["stones"]["membership"]["state"], "candidate")

    def test_stones_disappear_on_next_row_without_domain(self):
        a = row()
        a["stone_observation"] = domain()
        b = dict(row(), sequence=2)
        out = parse([a, b])
        self.assertEqual(len(out[0]["collections"]["stones"]["entities"]), 8)
        self.assert_unavailable(out[1]["collections"]["stones"])


if __name__ == "__main__":
    unittest.main()
