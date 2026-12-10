"""Pure EN observer row conversion and pinned offline replay.

No collector, device, memory interface, transport or MAA integration.
Candidate values are not promoted to current merely because they were recorded.
"""
import hashlib
import hmac
import json

from tools.game_update.observation_contract import identifier, integer, require
from tools.game_update.observation_replay import unique_object, reject_constant
from tools.game_update.observation_stones import normalize_stones
from tools.game_update.observation_v2 import (
    ObservationCursor, validate_identity, validate_snapshot,
)

COUNTERS = {
    "dp": "dp", "lives": "lives", "deployment_limit": "slot_limit",
    "occupied_slots": "occupied_slots", "available_slots": "slots",
    "valid_finished": "progress", "valid_killed": "defeated",
    "valid_missed": "missed", "stone_stock": "stone_stock",
}
STAGE = {"fixed_frame": "fixed_frame", "game_time_s": "game_time_s",
         "total_enemies": "total_enemies", "level_resource_id": "stage_id"}


def _candidate(value, time, reason, frame=None, provenance="measured"):
    result = {"state": "candidate", "value": value, "sampled_ms": time,
              "reason": reason, "provenance": provenance}
    if frame is not None:
        result["frame"] = frame
    return result


def _unknown(reason):
    return {"state": "unavailable", "reason": reason}


def normalize_reader_row(row, identity, expected_source, expected_profile):
    """Pure row conversion; caller must independently pin identity and source.

    No acquisition or authorization is implied. Only candidates are exported.
    """
    require(isinstance(row, dict) and type(row.get("version")) is int
            and row["version"] == 1, "unsupported recording version")
    require(row.get("source") == expected_source
            and row.get("reader_session_id") == identity["session_id"],
            "recording source/session mismatch")
    end = row.get("captured_ms")
    require(integer(end) and integer(row.get("sequence")), "invalid recording time/sequence")
    duration = row.get("sample_duration_ms", 0)
    require(integer(duration), "invalid recording duration")
    # Integer wall-duration rounding can lose a millisecond.
    start = max(0, end - duration - 1)
    result = {"version": 2, "identity": dict(identity), "sequence": row["sequence"],
              "capture_start_ms": start, "captured_ms": end, "phase": "unavailable",
              "battle_id": None, "coordinates": "bottom-left-row-col",
              "status": "unavailable", "stage": {}, "collections": {}}
    life = row.get("lifecycle_observation") or {}
    phase = life.get("phase")
    if row.get("status") != "observed":
        reason = row.get("reason")
        result["reason"] = reason if reason in (
            "lifecycle_not_playing", "lifecycle_transition_during_sample",
            "lifecycle_controller_mismatch", "lifecycle_binding_changed",
            "no_active_battle", "not_verified_playing", "sample_expired") else "recording unavailable"
        if reason == "lifecycle_not_playing":
            if phase in ("outside_battle", "finished"):
                result.update(phase="outside", status="ready")
            elif phase in ("preparing", "initializing"):
                result.update(phase="preparing", status="ready")
        elif reason == "lifecycle_transition_during_sample":
            result.update(phase="transition", status="ready")
        validate_snapshot(result)
        return result

    require(row.get("profile_sha256") == expected_profile, "recording profile mismatch")
    if phase not in ("playing", "paused") or life.get("status") != "candidate_observed":
        result["reason"] = "no independently classified lifecycle in recording"
        validate_snapshot(result)
        return result
    result.update(phase="paused" if phase == "paused" else "active",
                  status="ready", battle_id=row.get("battle_id"))
    stage = result["stage"]
    raw_stage = row.get("stage") or {}
    frame = (raw_stage.get("fixed_frame") or {}).get("value")
    for src, dst in STAGE.items():
        field = raw_stage.get(src)
        if field and field.get("state") == "current":
            stage[dst] = _candidate(field["value"], field["sampled_ms"],
                                    "archived reader observation", frame)
    stage["paused"] = _candidate(phase == "paused", life["sampled_ms"],
                                 "archived lifecycle observation")

    counters = row.get("counter_observation") or {}
    if counters.get("status") == "candidate_observed":
        for src, dst in COUNTERS.items():
            f = (counters.get("fields") or {}).get(src)
            if f and f.get("state") == "candidate":
                stage[dst] = _candidate(f["value"], counters["sampled_ms"],
                                        "archived counter; semantics may be limited",
                                        counters["frame"],
                                        "derived" if src == "available_slots" else "measured")
            elif f:
                stage[dst] = _unknown("archived counter unavailable")

    units = row.get("unit_observation") or {}
    if units.get("status") == "candidate_observed":
        tm, fr = units["sampled_ms"], units["frame"]
        dim = units.get("map_dimensions") or {}
        if dim.get("coordinates") == result["coordinates"]:
            for name in ("rows", "cols"):
                if name in dim:
                    stage[name] = _candidate(dim[name], tm, "archived map dimension", fr)
        for name in ("allies", "enemies"):
            raw = (units.get("collections") or {}).get(name)
            if not isinstance(raw, dict):
                continue
            members = []
            seen = set()
            for item in raw.get("entities") or []:
                inst = item.get("instance_candidate")
                if not identifier(inst) or inst in seen:
                    continue
                seen.add(inst)
                fields = {}
                def add(dst, value):
                    if value is not None:
                        fields[dst] = _candidate(value, tm, "archived unit candidate", fr)
                add("type_id", item.get("type_id"))
                add("tile", item.get("tile_candidate"))
                add("hp", item.get("hp_candidate"))
                add("sp", item.get("sp_candidate"))
                add("max_sp", item.get("max_sp_candidate"))
                add("max_hp", (item.get("cached_attributes") or {}).get("max_hp_candidate"))
                if name == "allies":
                    add("kind", {"Character": "operator", "Token": "token"}.get(item.get("class_name")))
                # Previous-frame x/y has no independently established mapping or time.
                members.append({"instance_id": inst, "fields": fields})
            result["collections"][name] = {
                "membership": _candidate("partial", tm,
                    "manager membership is not verified battlefield completeness", fr),
                "entities": members,
            }
    # Only an explicitly aligned, separately supplied location domain qualifies.
    dims = None
    if all(k in stage and stage[k].get("frame") == frame for k in ("rows", "cols")):
        dims = (stage["rows"]["value"], stage["cols"]["value"])
    result["collections"]["stones"] = normalize_stones(
        row.get("stone_observation"), reader_session_id=row["reader_session_id"],
        battle_id=row["battle_id"], frame=frame, capture_start_ms=start,
        captured_ms=end, stage_dimensions=dims)
    if result["collections"]["stones"]["membership"]["state"] == "candidate":
        stone = row["stone_observation"]
        for name in ("rows", "cols"):
            stage[name] = _candidate(stone["dimensions"][name], stone["sampled_ms"],
                                     "aligned Stone map dimension", frame)
    validate_snapshot(result)
    return result


def normalize_recording(raw, *, expected_sha256, identity, expected_source,
                        expected_profile, encoding):
    """Pinned raw input -> validated envelopes, all or nothing.

    Caller must independently supply identity and expected pins. Only offline
    identity is allowed. All times are in the archived replay clock domain.
    """
    validate_identity(identity)
    require(identity["kind"] == "offline", "recording requires offline identity")
    require(type(raw) is bytes and isinstance(expected_sha256, str)
            and hmac.compare_digest(hashlib.sha256(raw).hexdigest(), expected_sha256),
            "recording digest mismatch")
    require(identifier(expected_source) and isinstance(expected_profile, str)
            and len(expected_profile) == 64
            and all(c in "0123456789abcdef" for c in expected_profile),
            "invalid recording pins")
    def load(line):
        return json.loads(line, object_pairs_hook=unique_object, parse_constant=reject_constant)
    decoded = raw.decode("utf-8")
    if encoding == "jsonl":
        rows = [load(line) for line in decoded.splitlines() if line.strip()]
    elif encoding == "bracket-json":
        data = load(decoded)
        require(isinstance(data, dict), "invalid recording wrapper")
        rows = data.get("rows")
    else:
        raise ValueError("unsupported recording encoding")
    require(isinstance(rows, list) and rows, "empty recording")
    cursor = ObservationCursor(identity)
    normalized = []
    for row in rows:
        snapshot = normalize_reader_row(row, identity, expected_source, expected_profile)
        cursor.accept(snapshot)
        normalized.append(snapshot)
    return normalized
