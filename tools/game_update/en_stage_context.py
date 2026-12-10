"""Static Phantom stage context from the independently pinned EN snapshot.

No device access. Static tiles and configured routes are not runtime state.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from tools.game_update.region_catalog import identity, verified_bytes

MANIFEST_SHA256 = "f76c155dc3c06c71228e3bf86051f934c8f73638ce0e618b5e3d6753e209590c"
SOURCE = {
    "repository": "ArknightsAssets/ArknightsGamedata",
    "revision": "355fef0592b6e2ff48eb8022a695e12fd91eaab1",
    "region": "en",
}


def normalize_map(level):
    data = level["mapData"]
    grid, tiles = data["map"], data["tiles"]
    if not isinstance(grid, list) or not grid or not isinstance(grid[0], list) or not grid[0]:
        raise ValueError("empty map")
    width, height = len(grid[0]), len(grid)
    if not isinstance(tiles, list) or not tiles or width > 128 or height > 128:
        raise ValueError("invalid map dimensions")
    rows = []
    for row in reversed(grid):
        if not isinstance(row, list) or len(row) != width:
            raise ValueError("nonrectangular map")
        result = []
        for idx in row:
            if type(idx) is not int or not 0 <= idx < len(tiles):
                raise ValueError("invalid tile index")
            tile = tiles[idx]
            if not isinstance(tile, dict) or not all(
                isinstance(tile.get(k), str) and tile[k]
                for k in ("tileKey", "heightType", "buildableType", "passableMask")
            ):
                raise ValueError("invalid tile definition")
            # Preserve authored fields and unknown keys rather than flattening
            # deployability into a misleading boolean.
            result.append(deepcopy(tile))
        rows.append(result)
    return {"width": width, "height": height,
            "coordinates": "bottom-left-row-col", "tiles": rows}


def stage_context(level, resource, digest):
    routes = level.get("routes")
    extra = level.get("extraRoutes")
    waves = level.get("waves")
    if not isinstance(routes, list) or not isinstance(extra, (list, dict)) or not isinstance(waves, list):
        raise ValueError("missing authored stage definitions")
    return {
        "scope": "static_reference_only",
        "level_resource_id": resource,
        "level_sha256": digest,
        "map": normalize_map(level),
        "configured_routes": deepcopy(routes),
        "configured_extra_routes": deepcopy(extra),
        "authored_wave_count": len(waves),
        "options": deepcopy(level.get("options")),
    }


def load_contexts(root):
    root = Path(root)
    raw = (root / "manifest.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("level manifest digest mismatch")
    manifest = json.loads(raw)
    if identity(manifest) != SOURCE or manifest.get("errors") or len(manifest["files"]) != 54:
        raise ValueError("unexpected source or incomplete level snapshot")
    records = {}
    for key, record in sorted(manifest["files"].items()):
        if key != key.lower() or not key.startswith("obt/roguelike/ro1/"):
            raise ValueError("unexpected resource")
        level = json.loads(verified_bytes(root, record["file"], record))
        records[key] = stage_context(level, key, record["sha256"])
    return {"schema": "en-static-stage-context-v1",
            "source": {**SOURCE, "manifest_sha256": MANIFEST_SHA256},
            "levels": records}


def lookup(catalog, resource):
    """Match only the complete resource path, case-normalized as in EN catalog."""
    if not isinstance(resource, str):
        return None
    return deepcopy(catalog["levels"].get(resource.lower()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.suffix != ".json" or "game_data" in output.parts or output.is_relative_to(args.input.resolve()):
        parser.error("Choose a separate research JSON output outside input and game_data")
    catalog = load_contexts(args.input)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(catalog, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        f.write("\n")
    print("levels", len(catalog["levels"]), "sha256", hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
