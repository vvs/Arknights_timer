"""Pinned offline replay with explicit clock uncertainty; no live adapter."""

import hashlib
import hmac
import json
from dataclasses import dataclass

from tools.game_update.observation_contract import (
    ENTITY_FIELDS, SOURCES, STAGE_FIELDS, ObservationCursor,
    identifier, integer, keys, require, validate_snapshot,
)

REPLAY_VERSION = 1
IDENTITY_FIELDS = {"source", "producer", "producer_version", "dataset_id", "clock_id"}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f"non-JSON constant: {value}")


@dataclass(frozen=True)
class ClockBounds:
    """Externally supplied bound: consumer_ms = source_ms + offset_ms.

    Valid only for the pinned fixture clock, over the whole replay.
    This does not estimate an offset, synchronize clocks, or prove a source.
    """
    clock_id: str
    minimum_offset_ms: int
    maximum_offset_ms: int

    def __post_init__(self):
        require(identifier(self.clock_id), "invalid clock ID")
        require(type(self.minimum_offset_ms) is int
                and type(self.maximum_offset_ms) is int
                and self.minimum_offset_ms <= self.maximum_offset_ms,
                "invalid clock bounds")

    def source_interval(self, consumer_ms):
        require(integer(consumer_ms), "invalid consumer time")
        return (consumer_ms - self.maximum_offset_ms,
                consumer_ms - self.minimum_offset_ms)


def validate_identity(identity):
    keys(identity, IDENTITY_FIELDS)
    require(all(identifier(value) for value in identity.values()), "invalid identity")
    require(identity["source"] in SOURCES, "only offline identity allowed")


def verify_replay(raw, *, expected_sha256, expected_identity):
    """Expected digest and identity must be supplied separately from payload.

    A digest identifies bytes, not a publisher signature or authorization.
    """
    require(type(raw) is bytes, "expected raw bytes")
    require(isinstance(expected_sha256, str) and len(expected_sha256) == 64
            and all(c in "0123456789abcdef" for c in expected_sha256),
            "invalid pinned digest")
    require(hmac.compare_digest(hashlib.sha256(raw).hexdigest(), expected_sha256),
            "fixture digest mismatch")
    validate_identity(expected_identity)
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_constant=reject_constant)
    keys(data, {"version", "identity", "events"})
    require(type(data["version"]) is int and data["version"] == REPLAY_VERSION,
            "unsupported replay version")
    validate_identity(data["identity"])
    require(data["identity"] == expected_identity, "source identity mismatch")
    require(isinstance(data["events"], list) and data["events"], "empty replay")
    return data


def replay(raw, *, expected_sha256, expected_identity, clock):
    """Validate entire replay and return only offline query projections.

    A rejected event fails the run; no partial results are returned.
    No clock inference, runtime interfaces, actions or cross-battle merge.
    """
    data = verify_replay(raw, expected_sha256=expected_sha256,
                         expected_identity=expected_identity)
    identity = data["identity"]
    require(isinstance(clock, ClockBounds) and clock.clock_id == identity["clock_id"],
            "clock domain mismatch")
    cursor = None
    seen_battles = set()
    battle_id = None
    last_at = None
    last_capture = None
    battle_start = None
    latest_capture = None
    results = []
    for event in data["events"]:
        require(isinstance(event, dict), "invalid event")
        kind = event.get("kind")
        require(isinstance(kind, str) and kind in {"start", "snapshot", "query"},
                "unknown replay event")
        additional = {"start": "battle_id", "snapshot": "snapshot",
                      "query": "max_age_ms"}[kind]
        keys(event, {"kind", "at_ms", additional})
        at = event["at_ms"]
        require(integer(at) and (last_at is None or at >= last_at),
                "consumer clock regressed")
        last_at = at
        if kind == "start":
            new_id = event["battle_id"]
            require(identifier(new_id) and new_id not in seen_battles,
                    "invalid or repeated battle ID")
            seen_battles.add(new_id)
            battle_id = new_id
            battle_start = at
            latest_capture = None
            cursor = ObservationCursor(identity["source"], battle_id)
            continue
        require(cursor is not None, "explicit battle start required")
        earliest_now, latest_now = clock.source_interval(at)
        if kind == "snapshot":
            snapshot = event["snapshot"]
            validate_snapshot(snapshot)
            captured = snapshot["captured_ms"]
            require(last_capture is None or captured >= last_capture,
                    "source clock regressed across replay")
            require(captured <= earliest_now, "capture may be in future at receipt")
            require(captured + clock.minimum_offset_ms >= battle_start,
                    "capture may predate explicit battle start")
            cursor.accept(snapshot)
            last_capture = latest_capture = captured
            continue
        age = event["max_age_ms"]
        require(integer(age), "invalid query freshness")
        visible = latest_capture is not None and latest_capture <= earliest_now
        # Latest possible source time gives the greatest possible sample age.
        # Earliest possible time separately guards against future captures.
        stage = {name: cursor.stage_value(name, latest_now, age) if visible else None
                 for name in STAGE_FIELDS}
        collections = {name: cursor.collection(name, latest_now, age) if visible else None
                       for name in ENTITY_FIELDS}
        results.append({"at_ms": at, "battle_id": battle_id, "stage": stage,
                        "collections": collections})
    return results
