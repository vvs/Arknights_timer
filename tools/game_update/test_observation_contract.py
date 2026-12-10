import unittest

from tools.game_update.observation_contract import ObservationCursor, validate_snapshot


def observed(value, time=100):
    return {"state": "current", "value": value, "sampled_ms": time}


def missing():
    return {"state": "unavailable", "reason": "not visible"}


def snapshot():
    return {
        "version": 1, "source": "synthetic", "battle_id": "battle-A",
        "sequence": 1, "captured_ms": 100,
        "coordinates": "bottom-left-row-col",
        "stage": {"dp": observed(0), "paused": observed(False), "slots": missing()},
        "collections": {
            "enemies": {"membership": observed("partial"), "entities": []},
            "allies": {"membership": observed("complete"), "entities": [
                {"instance_id": "a1", "fields": {"type_id": observed("same-type"),
                                                "hp": observed(10, 50)}},
                {"instance_id": "a2", "fields": {"type_id": observed("same-type"),
                                                "hp": observed(0)}},
            ]},
        },
    }


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.cursor = ObservationCursor("synthetic", "battle-A")
        self.data = snapshot()

    def test_zero_false_and_unknown_are_distinct(self):
        self.cursor.accept(self.data)
        self.assertEqual(self.cursor.stage_value("dp", 100, 25), 0)
        self.assertIs(self.cursor.stage_value("paused", 100, 25), False)
        self.assertIsNone(self.cursor.stage_value("slots", 100, 25))
        self.assertIsNone(self.cursor.stage_value("lives", 100, 25))

    def test_partial_empty_is_not_complete_empty(self):
        self.cursor.accept(self.data)
        self.assertEqual(self.cursor.collection("enemies", 100, 25),
                         {"membership": "partial", "entities": []})
        self.data["sequence"] += 1
        self.data["collections"]["enemies"]["membership"] = observed("complete")
        self.cursor.accept(self.data)
        self.assertEqual(self.cursor.collection("enemies", 100, 25)["membership"], "complete")

    def test_per_instance_identity_and_freshness(self):
        self.cursor.accept(self.data)
        allies = self.cursor.collection("allies", 100, 25)["entities"]
        self.assertEqual(len(allies), 2)
        self.assertNotIn("hp", allies[0]["fields"])
        self.assertEqual(allies[1]["fields"]["hp"], 0)

    def test_stale_membership(self):
        self.cursor.accept(self.data)
        self.assertIsNone(self.cursor.collection("allies", 126, 25))
        self.assertIsNone(self.cursor.stage_value("dp", 126, 25))
        self.assertEqual(self.cursor.stage_value("dp", 125, 25), 0)
        self.assertIsNone(self.cursor.stage_value("dp", 99, 25))

    def test_static_and_historical_not_current(self):
        self.data["stage"]["dp"] = dict(observed(9), state="static", reason="catalog")
        self.data["stage"]["lives"] = dict(observed(4), state="historical", reason="old frame")
        self.cursor.accept(self.data)
        self.assertIsNone(self.cursor.stage_value("dp", 100, 25))
        self.assertIsNone(self.cursor.stage_value("lives", 100, 25))

    def test_no_merge_of_omitted_fields(self):
        self.cursor.accept(self.data)
        self.data["sequence"] += 1
        self.data["stage"] = {}
        self.data["collections"] = {}
        self.cursor.accept(self.data)
        self.assertIsNone(self.cursor.stage_value("dp", 100, 25))
        self.assertIsNone(self.cursor.collection("allies", 100, 25))

    def test_battle_transition_requires_new_cursor(self):
        self.cursor.accept(self.data)
        self.data["battle_id"] = "battle-B"
        with self.assertRaises(ValueError):
            self.cursor.accept(self.data)
        new_cursor = ObservationCursor("synthetic", "battle-B")
        self.assertIsNone(new_cursor.stage_value("dp", 100, 25))
        new_cursor.accept(self.data)

    def test_reordered_sequence_and_regressed_capture(self):
        self.cursor.accept(self.data)
        with self.assertRaises(ValueError):
            self.cursor.accept(self.data)
        self.data["sequence"] = 2
        self.data["captured_ms"] = 99
        self.data["stage"] = {}
        self.data["collections"] = {}
        with self.assertRaises(ValueError):
            self.cursor.accept(self.data)
        self.assertEqual(self.cursor.stage_value("dp", 100, 25), 0)

    def test_unknown_cannot_carry_value_or_entities(self):
        self.data["stage"]["slots"]["value"] = 0
        with self.assertRaises(ValueError):
            validate_snapshot(self.data)
        self.data["stage"]["slots"] = missing()
        self.data["collections"]["enemies"]["membership"] = missing()
        with self.assertRaises(ValueError):
            validate_snapshot(self.data)

    def test_invalid_values(self):
        for value in (True, -1, 1.0, None):
            with self.subTest(value=value):
                self.data["stage"]["dp"] = observed(value)
                with self.assertRaises(ValueError):
                    validate_snapshot(self.data)

    def test_future_sample(self):
        self.data["stage"]["dp"] = observed(1, 101)
        with self.assertRaises(ValueError):
            validate_snapshot(self.data)

    def test_duplicate_instance(self):
        self.data["collections"]["allies"]["entities"][1]["instance_id"] = "a1"
        with self.assertRaises(ValueError):
            validate_snapshot(self.data)

    def test_invalid_positions(self):
        self.data["collections"]["allies"]["entities"][0]["fields"]["tile"] = observed(
            {"row": 0.5, "col": 2})
        with self.assertRaises(ValueError):
            validate_snapshot(self.data)

    def test_nonfinite_position(self):
        self.data["collections"]["enemies"]["entities"] = [
            {"instance_id": "e1", "fields": {"position": observed({"row": float("nan"), "col": 0})}}
        ]
        with self.assertRaises(ValueError):
            validate_snapshot(self.data)

    def test_no_projection_before_snapshot_capture(self):
        self.data["stage"]["dp"] = observed(5, 90)
        self.cursor.accept(self.data)
        self.assertIsNone(self.cursor.stage_value("dp", 95, 25))
        self.assertEqual(self.cursor.stage_value("dp", 100, 25), 5)

    def test_malformed_numeric_and_clock_inputs(self):
        self.data["stage"]["game_time_s"] = observed(10 ** 400)
        with self.assertRaises(ValueError):
            validate_snapshot(self.data)
        self.data["stage"].pop("game_time_s")
        self.cursor.accept(self.data)
        for now, age in ((True, 25), (100, -1), (100.0, 25)):
            with self.subTest(now=now, age=age):
                with self.assertRaises(ValueError):
                    self.cursor.stage_value("dp", now, age)

    def test_no_live_source(self):
        self.data["source"] = "runtime"
        with self.assertRaises(ValueError):
            validate_snapshot(self.data)

    def test_coordinate_mismatch(self):
        self.data["coordinates"] = "top-left-row-col"
        with self.assertRaises(ValueError):
            validate_snapshot(self.data)

    def test_accept_copies_input(self):
        self.cursor.accept(self.data)
        self.data["stage"]["dp"]["value"] = 99
        self.assertEqual(self.cursor.stage_value("dp", 100, 25), 0)


if __name__ == "__main__":
    unittest.main()
