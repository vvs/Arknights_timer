import tempfile
from pathlib import Path
import unittest
import zipfile

from tools.game_update.region_compatibility import (
    compare_groups, copy_member, direct_refs, enum_audit, evidence, reader_audit,
    READER_FOLDERS,
)


class RegionCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.req = {"AFields": ("N", "A", {"P": "p", "Q": "q"}),
                    "BFields": ("N", "B", {"R": "r"})}
        self.base = {"AFields": {"P": "0x10", "Q": "0x20", "OTHER": "0x30"},
                     "BFields": {"R": "0x10"}, "ListInternal": {"SIZE": "0x18"}}
        self.mapped = {"AFields": {"P": "0x18", "READ_SIZE": "0x20"}}

    def test_group_coverage_missing_owner_and_changed(self):
        report, totals = compare_groups({("N", "A"): {"p": 24}}, self.mapped, self.base, self.req)
        self.assertEqual(report["AFields"]["status"], "partial")
        self.assertEqual(report["BFields"]["status"], "class_missing")
        self.assertEqual(totals["changed"], 1)
        self.assertEqual(totals["extracted"], 1)
        self.assertEqual(report["AFields"]["missing_fields"], ["Q"])

    def test_no_default_as_extracted(self):
        def status(g, k):
            return evidence(g, k, self.mapped, self.base, self.req)
        self.assertEqual(status("AFields", "P"), "apk_extracted")
        self.assertEqual(status("AFields", "READ_SIZE"), "derived_size")
        self.assertEqual(status("AFields", "Q"), "missing_expected")
        self.assertEqual(status("AFields", "OTHER"), "baseline_only")
        self.assertEqual(status("ListInternal", "SIZE"), "baseline_only")
        self.assertEqual(status("AFields", "UNKNOWN"), "unclassified")
        self.assertEqual(status("EnemyState", "TERMINAL"), "source_helper_unverified")

    def test_direct_reference_deduplication(self):
        code = "x = gs.AFields.P + gs.AFields.P\ny = gs.ListInternal.SIZE\nz = other.AFields.Q\nw = gs.Other.X"
        self.assertEqual(direct_refs(code, {"AFields", "ListInternal"}),
                         {("AFields", "P"), ("ListInternal", "SIZE")})

    def test_reader_scope_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in READER_FOLDERS:
                d = root / name
                d.mkdir(parents=True)
                (d / "reader.py").write_text("x = gs.AFields.P + gs.AFields.Q")
                (d / "test_reader.py").write_text("x = gs.BFields.R")
            reports = reader_audit(root, self.mapped, self.base, self.req)
            for result in reports.values():
                self.assertEqual(result["distinct_direct_references"], 2)
                self.assertEqual(result["missing_or_unclassified"], ["AFields.Q"])

    def test_enum_changes_and_absence(self):
        result = enum_audit({"T": {"a": 0, "b": 1}}, {"T": {"a": 0, "b": 2, "c": 3}})
        self.assertEqual(result["T"]["same_name_and_value"], 1)
        self.assertEqual(result["T"]["changed_names"], ["b"])
        self.assertEqual(result["T"]["baseline_only_names"], ["c"])

    def test_apk_exact_member_and_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            apk = root / "file.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("a", b"0123456789")
            with self.assertRaises(ValueError):
                copy_member(apk, "a", root / "bad", 9)
            copy_member(apk, "a", root / "good", 10)
            self.assertEqual((root / "good").read_bytes(), b"0123456789")
            with self.assertRaises(FileExistsError):
                copy_member(apk, "a", root / "good", 10)


if __name__ == "__main__":
    unittest.main()
