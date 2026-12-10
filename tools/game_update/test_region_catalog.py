import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from tools.game_update.region_catalog import (
    REQUIRED, build_catalog, defined_value, enemy_records, identity, load_inputs,
    verified_bytes,
)


def fixture():
    source = {"repository": "example/data", "region": "en", "revision": "a" * 40}
    key = "obt/roguelike/ro1/level_test"
    tables = {
        "data_version.txt": "VersionControl:test",
        "character_table.json": {"char_x": {"name": "X", "skills": [{"skillId": "s"}]}},
        "skill_table.json": {"s": {"levels": [{"name": "Test"}]}},
        "enemy_handbook_table.json": {"enemyData": {"e": {"name": "Enemy"}}},
        "stage_table.json": {"stages": {}},
        "roguelike_topic_table.json": {"details": {"rogue_1": {"stages": {
            "stage": {"levelId": key.upper(), "name": "Test"}
        }}}},
        "enemy_database.json": {"e": [{"level": 0, "enemyData": {
            "name": {"m_defined": True, "m_value": "Enemy"},
            "attributes": {"atk": {"m_defined": True, "m_value": 0},
                           "def": {"m_defined": False, "m_value": 0}},
        }}]},
    }
    levels = {key: {"enemyDbRefs": [{"id": "e", "useDb": True, "level": 0},
                                     {"id": "local", "useDb": False, "level": 0}]}}
    return source, tables, levels


class RegionCatalogTests(unittest.TestCase):
    def test_static_scope_and_zero(self):
        result = build_catalog(*fixture())
        self.assertFalse(result["runtime_compatible"])
        self.assertEqual(result["scope"], "static_reference_only")
        self.assertEqual(result["enemies"]["e"]["levels"]["0"]["attributes"], {"atk": 0})
        self.assertEqual(result["counts"]["db_refs"], 1)
        self.assertEqual(result["audit"]["missing_enemy_refs"], [])
        self.assertEqual(len(result["audit"]["non_database_refs"]), 1)

    def test_missing_variant_and_level(self):
        source, tables, levels = fixture()
        next(iter(levels.values()))["enemyDbRefs"][0]["level"] = 2
        result = build_catalog(source, tables, levels)
        self.assertEqual(result["audit"]["missing_enemy_refs"][0]["variant"], 2)
        self.assertEqual(len(build_catalog(source, tables, {})["audit"]["missing_levels"]), 1)

    def test_legacy_rows_and_duplicate_ids(self):
        self.assertEqual(enemy_records({"enemies": [{"Key": "e", "Value": []}]}), {"e": []})
        with self.assertRaises(ValueError):
            enemy_records({"enemies": [{"Key": "e", "Value": []}] * 2})

    def test_duplicate_variants_rejected(self):
        source, tables, levels = fixture()
        tables["enemy_database.json"]["e"] *= 2
        with self.assertRaises(ValueError):
            build_catalog(source, tables, levels)

    def test_explicit_undefined(self):
        self.assertIsNone(defined_value({"m_defined": False, "m_value": 0}))
        self.assertEqual(defined_value({"m_defined": True, "m_value": 0}), 0)

    def test_hash_and_traversal(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            data = b"abc"
            (root / "file").write_bytes(data)
            record = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            self.assertEqual(verified_bytes(root, "file", record), data)
            with self.assertRaises(ValueError):
                verified_bytes(root, "../file", record)
            (root / "file").write_bytes(b"bad")
            with self.assertRaises(ValueError):
                verified_bytes(root, "file", record)

    def test_region_and_provenance(self):
        source, tables, levels = fixture()
        with self.assertRaises(ValueError):
            identity({**source, "region": "cn"})
        with self.assertRaises(ValueError):
            identity({**source, "revision": "master"})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            records = {}
            for name in REQUIRED:
                data = json.dumps(tables[name]).encode() if name.endswith(".json") else tables[name].encode()
                (root / name).write_bytes(data)
                records[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            (root / "source_manifest.json").write_text(json.dumps({**source, "files": records}))
            lr = root / "phantom-levels"
            lr.mkdir()
            (lr / "manifest.json").write_text(json.dumps({**source, "revision": "b" * 40, "files": {}}))
            with self.assertRaisesRegex(ValueError, "provenance"):
                load_inputs(root)


if __name__ == "__main__":
    unittest.main()
