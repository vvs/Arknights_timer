"""Offline EN schema/reader dependency audit; never activates a runtime profile.

Uses original, unmodified APK entries and the upstream file-only extractor.
The output is a research report of coverage and blockers, not an offset bundle.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import zipfile

from tools.enemy_health.update_from_unpack import FIELD_MAP, build_offsets, parse_dump
from tools.game_update.android_fields import extract_fields
from tools.game_update.coroutines import scheduler_coroutines
from tools.game_data import sha256_file

ROOT = Path(__file__).resolve().parents[2]
READER_FOLDERS = (
    "tools/stage_global_state",
    "tools/enemy_health",
    "tools/character_status",
)
META_ENTRY = "assets/bin/Data/Managed/Metadata/global-metadata.dat"
NATIVE_ENTRY = "lib/arm64-v8a/libil2cpp.so"


def direct_refs(source: str, known_groups: set[str]) -> set[tuple[str, str]]:
    """Recognize direct gs.Group.FIELD references, not an exhaustive call graph."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Attribute):
            continue
        group = node.value
        if (isinstance(group, ast.Attribute) and isinstance(group.value, ast.Name)
                and group.value.id == "gs" and group.attr in known_groups):
            found.add((group.attr, node.attr))
    return found


def evidence(group, field, mapped, baseline, requirements):
    if field in mapped.get(group, {}):
        return "derived_size" if field == "READ_SIZE" else "apk_extracted"
    if group in requirements and field in requirements[group][2]:
        return "missing_expected"
    if field in baseline.get(group, {}):
        return "baseline_only"
    # These are source-defined helper constants, not extracted layout fields.
    # Their semantic correctness for EN is still unverified.
    if (group, field) in {("EnemyState", "TERMINAL"), ("CharacterState", "TERMINAL"),
                          ("CharacterState", "NAMES"), ("SpeedLevel", "NAMES")}:
        return "source_helper_unverified"
    return "unclassified"


def reader_audit(root, mapped, baseline, requirements):
    result = {}
    known = set(baseline) | set(requirements)
    for folder in READER_FOLDERS:
        refs = set()
        files = 0
        for path in sorted((root / folder).rglob("*.py")):
            if path.name.startswith("test_") or path.name in {
                "game_structs.py", "update_from_unpack.py", "__init__.py"
            }:
                continue
            refs |= direct_refs(path.read_text(encoding="utf-8-sig"), known)
            files += 1
        counts = Counter()
        missing = []
        baseline_groups = set()
        for group, field in sorted(refs):
            status = evidence(group, field, mapped, baseline, requirements)
            counts[status] += 1
            if status in ("missing_expected", "unclassified"):
                missing.append(f"{group}.{field}")
            if status == "baseline_only":
                baseline_groups.add(group)
        result[folder] = {
            "files_scanned": files, "distinct_direct_references": len(refs),
            "evidence_counts": dict(sorted(counts.items())),
            "missing_or_unclassified": missing,
            "baseline_only_groups": sorted(baseline_groups),
        }
    return result


def compare_groups(raw, mapped, baseline, requirements):
    result = {}
    totals = Counter()
    for group, (namespace, name, fields) in requirements.items():
        owner = raw.get((namespace, name))
        expected = set(fields)
        observed = expected & mapped.get(group, {}).keys()
        comparable = observed & baseline.get(group, {}).keys()
        same = sum(int(mapped[group][key], 0) == int(baseline[group][key], 0)
                   for key in comparable)
        missing = sorted(expected - observed)
        status = ("class_missing" if owner is None else
                  "partial" if missing else "mapped_fields_complete")
        result[group] = {
            "owner": ".".join(x for x in (namespace, name) if x),
            "status": status, "expected": len(expected), "extracted": len(observed),
            "missing_fields": missing, "baseline_comparable": len(comparable),
            "baseline_identical": same, "baseline_changed": len(comparable) - same,
            "derived_read_size": "READ_SIZE" in mapped.get(group, {}),
        }
        totals.update({"mapping_entries": len(expected), "extracted": len(observed),
                       "comparable": len(comparable), "identical": same,
                       "changed": len(comparable) - same,
                       "groups": 1, "groups_found": int(owner is not None),
                       "complete_groups": int(status == "mapped_fields_complete")})
    return result, dict(totals)


def enum_audit(current, baseline):
    result = {}
    for name in sorted(set(current) | set(baseline)):
        en, cn = current.get(name, {}), baseline.get(name, {})
        shared = en.keys() & cn.keys()
        result[name] = {"extracted": len(en), "baseline": len(cn),
                        "same_name_and_value": sum(en[k] == cn[k] for k in shared),
                        "changed_names": sorted(k for k in shared if en[k] != cn[k]),
                        "en_only_names": sorted(en.keys() - cn.keys()),
                        "baseline_only_names": sorted(cn.keys() - en.keys())}
    return result


def copy_member(apk, member, output, max_bytes):
    with zipfile.ZipFile(apk) as archive:
        info = archive.getinfo(member)
        if info.file_size < 8 or info.file_size > max_bytes:
            raise ValueError(f"Unexpected APK entry size: {member}")
        with archive.open(info) as inp, output.open("xb") as out:
            shutil.copyfileobj(inp, out, length=4 * 1024 * 1024)
    if output.stat().st_size != info.file_size:
        raise ValueError(f"Incomplete APK member: {member}")


def build_report(base_apk, native_apk, baseline_path, root=ROOT):
    baseline = json.loads(baseline_path.read_bytes())
    if baseline.get("platform") != "android_arm64":
        raise ValueError("Expected Android ARM64 baseline")
    with tempfile.TemporaryDirectory(prefix="en-schema-audit-") as folder:
        d = Path(folder)
        metadata, binary, dump = d / "metadata.dat", d / "libil2cpp.so", d / "fields.cs"
        copy_member(base_apk, META_ENTRY, metadata, 128 * 1024 * 1024)
        copy_member(native_apk, NATIVE_ENTRY, binary, 512 * 1024 * 1024)
        with metadata.open("rb") as f:
            if f.read(8) != bytes.fromhex("af1bb1fa1d000000"):
                raise ValueError("Only plain v29 metadata is accepted in this offline audit")
        extraction = extract_fields(binary, metadata, dump)
        if extraction["mode"] != "field_only":
            raise ValueError("Expected file-only extraction")
        raw, _ = parse_dump(dump)
        mapped, enums, warnings, fatal = build_offsets(dump)
        group_report, totals = compare_groups(raw, mapped, baseline["classes"], FIELD_MAP)
        try:
            iterator_count = len(scheduler_coroutines(raw))
            iterator_error = None
        except ValueError as exc:
            iterator_count, iterator_error = 0, str(exc)
        # Evidence of historical Character ownership, not a replacement layout.
        char = raw.get(("Torappu.Battle", "Character"), {})
        historical = {name: name in char for name in ("m_blockedEnemyMgr", "m_blockRadiusMgr")}
        return {
            "schema": "en-offline-structure-audit-v1",
            "scope": "static_schema_only", "runtime_compatible": False,
            "runtime_validation": "not_performed",
            "source": {"base_apk_sha256": sha256_file(base_apk),
                       "native_apk_sha256": sha256_file(native_apk),
                       "metadata_sha256": sha256_file(metadata),
                       "native_binary_sha256": sha256_file(binary),
                       "metadata_version": 29, "metadata_types": extraction["type_count"],
                       "emitted_definitions": len(extraction["emitted_types"])},
            "baseline": {"sha256": sha256_file(baseline_path),
                         "version": baseline.get("source_info", {}).get("version"),
                         "groups": len(baseline["classes"])},
            "coverage": totals, "groups": group_report,
            "baseline_groups_without_extraction": sorted(baseline["classes"].keys() - mapped.keys()),
            "upstream_missing_warnings": warnings, "upstream_required_failures": fatal,
            "upstream_static_gate_passed": not fatal,
            "historical_character_member_names": historical,
            "scheduler_iterator_static_checks": {"passed_count": iterator_count,
                                                 "error": iterator_error},
            "enums": enum_audit(enums, baseline.get("enums", {})),
            "direct_reader_references": reader_audit(root, mapped, baseline["classes"], FIELD_MAP),
            "limitations": [
                "APK extraction does not establish live object layouts, semantics or access.",
                "Direct-reference scan excludes aliases, getattr, dynamic lookup and transitive dependencies.",
                "Derived read sizes are estimates, not extracted fields.",
                "Baseline-only values are unverified for EN; none are adopted.",
                "No capability is enabled by this report."
            ],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_apk", type=Path)
    parser.add_argument("native_apk", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.suffix != ".json" or any(part.lower() in {"game_data", "offsets"} for part in output.parts):
        parser.error("Choose a separate research JSON, not a runtime data path")
    report = build_report(args.base_apk, args.native_apk, ROOT / "game_data/offsets/android_arm64.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, sort_keys=True)
        f.write("\n")
    print(json.dumps({key: report[key] for key in (
        "coverage", "upstream_required_failures", "historical_character_member_names",
        "scheduler_iterator_static_checks", "direct_reader_references", "runtime_compatible"
    )}, indent=2))


if __name__ == "__main__":
    main()
