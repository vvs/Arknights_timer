import unittest
from tools.game_update.en_stage_context import normalize_map, stage_context, lookup


def fixture():
    return {
        "mapData": {"map": [[1, 0], [0, 1]], "tiles": [
            {"tileKey": "tile_road", "heightType": "LOWLAND", "buildableType": "MELEE",
             "passableMask": "ALL", "blackboard": None},
            {"tileKey": "tile_custom", "heightType": "HIGHLAND", "buildableType": "RANGED",
             "passableMask": "FLY_ONLY", "effects": [{"custom": True}]},
        ]},
        "routes": [{"startPosition": {"row": 0, "col": 1}}],
        "extraRoutes": [],
        "waves": [{}],
        "options": {"characterLimit": 6},
    }


class StageContextTests(unittest.TestCase):
    def test_flip_exactly_once_and_preserve_tile(self):
        value = normalize_map(fixture())
        self.assertEqual(value["coordinates"], "bottom-left-row-col")
        self.assertEqual((value["width"], value["height"]), (2, 2))
        self.assertEqual(value["tiles"][0][0]["tileKey"], "tile_road")
        self.assertEqual(value["tiles"][0][1]["effects"], [{"custom": True}])
        self.assertEqual(value["tiles"][1][0]["tileKey"], "tile_custom")

    def test_ragged_grid_rejected(self):
        data = fixture()
        data["mapData"]["map"][0].append(0)
        with self.assertRaises(ValueError):
            normalize_map(data)

    def test_invalid_indices_rejected(self):
        for index in (-1, 2, True, 0.0):
            with self.subTest(index=index):
                data = fixture()
                data["mapData"]["map"][0][0] = index
                with self.assertRaises(ValueError):
                    normalize_map(data)

    def test_empty_grid_rejected(self):
        data = fixture()
        data["mapData"]["map"] = []
        with self.assertRaises(ValueError):
            normalize_map(data)

    def test_config_not_live_state(self):
        data = fixture()
        context = stage_context(data, "obt/roguelike/ro1/level", "fixture")
        self.assertEqual(context["scope"], "static_reference_only")
        self.assertEqual(context["authored_wave_count"], 1)
        self.assertEqual(context["configured_routes"], data["routes"])
        self.assertNotIn("enemies", context)
        self.assertNotIn("occupancy", context)
        self.assertNotIn("slots", context)

    def test_named_extra_routes_preserved(self):
        data = fixture()
        data["extraRoutes"] = {"branch": [{"startPosition": {"row": 1, "col": 0}}]}
        context = stage_context(data, "fixture", "fixture")
        self.assertEqual(context["configured_extra_routes"], data["extraRoutes"])

    def test_exact_lookup_no_basename_fallback(self):
        key = "obt/roguelike/ro1/level"
        context = stage_context(fixture(), key, "fixture")
        catalog = {"levels": {key: context}}
        self.assertEqual(lookup(catalog, key.upper()), context)
        self.assertIsNone(lookup(catalog, "level"))
        self.assertIsNone(lookup(catalog, "other/level"))
        result = lookup(catalog, key)
        result["map"]["tiles"].clear()
        self.assertEqual(len(context["map"]["tiles"]), 2)


if __name__ == "__main__":
    unittest.main()
