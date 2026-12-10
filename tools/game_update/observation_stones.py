"""Validate time-aligned Stone position records from an observation producer.

No acquisition, game internals, placement logic or inferred lifecycle.
A producer's registry coverage is not proof of full battlefield visibility.
"""
from tools.game_update.observation_contract import integer, keys, require, tile


def unavailable(reason):
    return {"membership": {"state": "unavailable", "reason": reason}}


def normalize_stones(domain, *, reader_session_id, battle_id, frame,
                     capture_start_ms, captured_ms, stage_dimensions=None):
    """Return a candidate v2 Stone collection; malformed input is unavailable.

    The domain must have been acquired in the same session, battle, frame and
    capture window as the core observation. An old standalone report cannot
    be used here. Registry coverage is not promoted to complete battlefield
    coverage. Tile-based IDs are locations, not persistent object identities.
    """
    if domain is None:
        return unavailable("no aligned Stone observation")
    try:
        if isinstance(domain, dict) and domain.get("status") == "unavailable":
            return unavailable("Stone producer unavailable")
        keys(domain, {"status", "scope", "reader_session_id", "battle_id",
                      "frame", "sampled_ms", "validated_ms", "dimensions",
                      "coverage", "records"})
        require(domain["status"] == "candidate_observed"
                and domain["scope"] == "stone_position_records",
                "unsupported Stone source")
        require(domain["reader_session_id"] == reader_session_id
                and domain["battle_id"] == battle_id, "Stone identity mismatch")
        require(integer(frame) and integer(domain["frame"])
                and domain["frame"] == frame, "Stone frame mismatch")
        sampled, validated = domain["sampled_ms"], domain["validated_ms"]
        require(integer(sampled) and integer(validated)
                and capture_start_ms <= sampled <= validated <= captured_ms,
                "Stone timing mismatch")
        dims = domain["dimensions"]
        keys(dims, {"rows", "cols", "coordinates"})
        rows, cols = dims["rows"], dims["cols"]
        require(integer(rows) and integer(cols) and 1 <= rows <= 128
                and 1 <= cols <= 128 and rows * cols <= 512
                and dims["coordinates"] == "bottom-left-row-col",
                "Stone map dimensions invalid")
        if stage_dimensions is not None:
            require((rows, cols) == stage_dimensions, "Stone map dimensions mismatch")
        require(domain["coverage"] in ("complete_registry", "partial_registry"),
                "Stone coverage invalid")
        records = domain["records"]
        require(isinstance(records, list) and len(records) <= rows * cols,
                "Stone record count invalid")
        seen = set()
        entities = []

        def candidate(value, reason):
            return {"state": "candidate", "value": value,
                    "sampled_ms": sampled, "frame": frame,
                    "provenance": "measured", "reason": reason}

        for record in records:
            keys(record, {"tile", "origin"}, {"triggered"})
            location = record["tile"]
            require(tile(location) and location["row"] < rows
                    and location["col"] < cols, "Stone tile invalid")
            pos = location["row"], location["col"]
            require(pos not in seen, "duplicate Stone tile")
            seen.add(pos)
            require(record["origin"] in ("manual", "generated"),
                    "Stone origin invalid")
            fields = {
                "tile": candidate(dict(location), "Stone registry location candidate"),
                "origin": candidate(record["origin"], "Stone registry origin candidate"),
            }
            if "triggered" in record:
                require(type(record["triggered"]) is bool, "Stone trigger invalid")
                fields["triggered"] = candidate(record["triggered"],
                    "trigger flag is not lifetime or visibility evidence")
            entities.append({"instance_id": f"stone-tile-{pos[0]}-{pos[1]}",
                             "fields": fields})
        # A complete source registry may not include every visible/active Stone.
        # An empty registry is likewise only partial battlefield evidence.
        return {"membership": candidate("partial",
                    "registry coverage is not verified battlefield completeness"),
                "entities": entities}
    except (ValueError, KeyError, TypeError, IndexError):
        return unavailable("invalid or unaligned Stone observation")
