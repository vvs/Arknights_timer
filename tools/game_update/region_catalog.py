"""Offline, provenance-checked English static catalog research.

This deliberately does not produce a game_data runtime bundle, offsets, or a
live collector. Input files are public static JSON and their local manifests.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

REQUIRED = (
    "data_version.txt", "character_table.json", "skill_table.json",
    "enemy_handbook_table.json", "stage_table.json",
    "roguelike_topic_table.json", "enemy_database.json",
)
IDENTITY = ("repository", "revision", "region")


def read_json(path: Path):
    return json.loads(path.read_bytes())


def identity(manifest: dict) -> dict:
    result = {key: manifest[key] for key in IDENTITY}
    if result["region"] not in ("en", "en_US"):
        raise ValueError("Expected an English resource snapshot")
    if not re.fullmatch(r"[a-f0-9]{40}", result["revision"]):
        raise ValueError("Expected a pinned Git commit")
    if not isinstance(result["repository"], str) or not re.fullmatch(
        r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", result["repository"]
    ):
        raise ValueError("Invalid source repository")
    return result


def verified_bytes(root: Path, filename: str, record: dict) -> bytes:
    if Path(filename).name != filename or filename in (".", "..") or "/" in filename or "\\" in filename:
        raise ValueError(f"Unsafe manifest filename: {filename}")
    path = (root / filename).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"Manifest file escapes input directory: {filename}")
    data = path.read_bytes()
    if len(data) != record["bytes"] or hashlib.sha256(data).hexdigest() != record["sha256"]:
        raise ValueError(f"Manifest mismatch: {filename}")
    return data


def load_inputs(root: Path) -> tuple[dict, dict, dict]:
    manifest = read_json(root / "source_manifest.json")
    source = identity(manifest)
    tables = {}
    for filename in REQUIRED:
        record = manifest["files"][filename]
        data = verified_bytes(root, filename, record)
        tables[filename] = json.loads(data) if filename.endswith(".json") else data.decode("utf-8-sig").strip()
    level_root = root / "phantom-levels"
    level_manifest = read_json(level_root / "manifest.json")
    if identity(level_manifest) != source:
        raise ValueError("Level and table provenance differ")
    if level_manifest.get("errors"):
        raise ValueError("Level snapshot has recorded download errors")
    levels = {}
    for key, record in level_manifest["files"].items():
        if key != key.lower() or not key.startswith("obt/roguelike/ro1/"):
            raise ValueError(f"Unexpected Phantom level key: {key}")
        levels[key] = json.loads(verified_bytes(level_root, record["file"], record))
    provenance = {
        **source,
        "resource_version": tables["data_version.txt"],
        "table_sha256": {name: manifest["files"][name]["sha256"] for name in REQUIRED},
        "level_sha256": {key: rec["sha256"] for key, rec in sorted(level_manifest["files"].items())},
    }
    return provenance, tables, levels


def enemy_records(raw: dict) -> dict:
    # Historical exports use Key/Value rows; newer exports use a dictionary.
    if "enemies" in raw and isinstance(raw["enemies"], list):
        result = {}
        for row in raw["enemies"]:
            if row["Key"] in result:
                raise ValueError(f"Duplicate enemy: {row['Key']}")
            result[row["Key"]] = row["Value"]
        return result
    return raw


def defined_value(field):
    if not isinstance(field, dict) or field.get("m_defined") is not True:
        return None
    return field.get("m_value")


def build_catalog(provenance: dict, tables: dict, levels: dict) -> dict:
    raw_chars = tables["character_table.json"]
    raw_skills = tables["skill_table.json"]
    raw_enemies = enemy_records(tables["enemy_database.json"])
    handbook = tables["enemy_handbook_table.json"]["enemyData"]
    raw_stages = tables["roguelike_topic_table.json"]["details"]["rogue_1"]["stages"]
    chars = {}
    missing_skills = []
    for key, row in sorted(raw_chars.items()):
        skill_ids = [s["skillId"] for s in (row.get("skills") or []) if s.get("skillId")]
        chars[key] = {"name": row.get("name"), "profession": row.get("profession"),
                      "position": row.get("position"), "rarity": row.get("rarity"),
                      "skill_ids": skill_ids}
        missing_skills.extend([{"character": key, "skill": s} for s in skill_ids if s not in raw_skills])
    skills = {key: {"names_by_level": [r.get("name") for r in row.get("levels", [])]}
              for key, row in sorted(raw_skills.items())}
    enemies = {}
    for key, rows in sorted(raw_enemies.items()):
        by_level = {}
        for row in rows:
            level = row["level"]
            if not isinstance(level, int) or isinstance(level, bool) or level < 0:
                raise ValueError(f"Invalid enemy level for {key}")
            if str(level) in by_level:
                raise ValueError(f"Duplicate enemy level: {key}/{level}")
            data = row["enemyData"]
            # Keep undefined distinct from an explicitly defined zero.
            by_level[str(level)] = {
                "name": defined_value(data.get("name")),
                "attributes": {k: defined_value(v) for k, v in data.get("attributes", {}).items()
                               if isinstance(v, dict) and v.get("m_defined") is True},
            }
        enemies[key] = {"handbook_name": handbook.get(key, {}).get("name"), "levels": by_level}
    stages = {}
    required_levels = set()
    for key, row in sorted(raw_stages.items()):
        level = row["levelId"].lower()
        required_levels.add(level)
        stages[key] = {"name": row.get("name"), "code": row.get("code"), "level_id": level,
                       "difficulty": row.get("difficulty"), "is_boss": row.get("isBoss"),
                       "is_elite": row.get("isElite")}
    missing_levels = sorted(required_levels - levels.keys())
    extra_levels = sorted(levels.keys() - required_levels)
    missing_enemies = []
    local_refs = []
    refs = 0
    unique = set()
    for level_id, row in sorted(levels.items()):
        for ref in row["enemyDbRefs"]:
            key = ref["id"]
            if ref.get("useDb") is not True:
                local_refs.append({"level": level_id, "enemy": key})
                continue
            refs += 1
            unique.add(key)
            variant = ref["level"]
            if str(variant) not in enemies.get(key, {}).get("levels", {}):
                missing_enemies.append({"level": level_id, "enemy": key, "variant": variant})
    return {
        "schema": "en-static-research-v1",
        "scope": "static_reference_only",
        "runtime_compatible": False,
        "source": provenance,
        "counts": {"characters": len(chars), "skills": len(skills), "enemies": len(enemies),
                   "normal_stage_table_entries": len(tables["stage_table.json"]["stages"]),
                   "phantom_stage_variants": len(stages), "phantom_levels": len(levels),
                   "db_refs": refs, "unique_db_enemies": len(unique)},
        "audit": {"missing_skill_refs": missing_skills, "missing_levels": missing_levels,
                  "extra_levels": extra_levels, "missing_enemy_refs": missing_enemies,
                  "non_database_refs": local_refs,
                  "phantom_enemies_without_handbook": sorted(unique - handbook.keys())},
        "characters": chars, "skills": skills, "enemies": enemies, "phantom_stages": stages,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    # Research output must stay out of any active runtime data directory.
    if output.suffix != ".json" or "game_data" in output.parts or output.is_relative_to(args.input.resolve()):
        parser.error("Choose a separate research JSON output outside input and game_data")
    catalog = build_catalog(*load_inputs(args.input))
    print(json.dumps({"counts": catalog["counts"], "audit": catalog["audit"]}, indent=2, ensure_ascii=True))
    if any(catalog["audit"][k] for k in ("missing_levels", "extra_levels", "missing_enemy_refs")):
        raise SystemExit("Unresolved Phantom references; no output written")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(catalog, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        f.write("\n")


if __name__ == "__main__":
    main()
