"""EN-04: offline, source-neutral snapshot contract. No collector or actions."""

from copy import deepcopy
from math import isfinite

VERSION = 1
SOURCES = {"synthetic", "offline"}
STATES = {"current", "historical", "static", "unavailable", "not_collected"}
DIRECTIONS = {"up", "right", "down", "left"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def integer(value):
    return type(value) is int and value >= 0


def number(value):
    if type(value) not in (int, float):
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False


def nonnegative(value):
    return number(value) and value >= 0


def identifier(value):
    return isinstance(value, str) and bool(value.strip())


def keys(value, required, optional=()):
    require(isinstance(value, dict), "expected object")
    require(set(required) <= value.keys() <= set(required) | set(optional),
            "missing or unexpected keys")


def position(value):
    return (isinstance(value, dict) and set(value) == {"row", "col"}
            and all(number(v) for v in value.values()))


def tile(value):
    return (position(value) and all(integer(v) for v in value.values()))


def one_of(options):
    return lambda v: isinstance(v, str) and v in options


STAGE_FIELDS = {
    "stage_id": identifier, "game_time_s": nonnegative,
    "fixed_frame": integer, "dp": integer, "lives": integer,
    "slots": integer, "defeated": integer, "missed": integer,
    "total_enemies": integer, "paused": lambda v: type(v) is bool,
    "wave_index": integer, "stone_stock": integer,
}

ENTITY_FIELDS = {
    "enemies": {
        "type_id": identifier, "position": position,
        "hp": nonnegative, "max_hp": nonnegative,
        "route_index": integer, "route_progress": nonnegative,
        "airborne": lambda v: type(v) is bool,
        "lifecycle": one_of({"active", "defeated", "escaped"}),
    },
    "allies": {
        "type_id": identifier, "tile": tile, "direction": one_of(DIRECTIONS),
        "hp": nonnegative, "max_hp": nonnegative, "sp": nonnegative,
        "skill_active": lambda v: type(v) is bool,
        "kind": one_of({"operator", "token", "device"}),
    },
}


def validate_field(field, predicate, captured_ms):
    keys(field, {"state"}, {"sampled_ms", "value", "reason"})
    state = field["state"]
    require(isinstance(state, str) and state in STATES, "invalid field state")
    if state in {"current", "historical", "static"}:
        require("value" in field and predicate(field["value"]), "invalid field value")
        require(integer(field.get("sampled_ms")) and field["sampled_ms"] <= captured_ms,
                "invalid field sample time")
    else:
        require("value" not in field and "sampled_ms" not in field,
                "unknown cannot carry a value or sample time")
    if state != "current" or "reason" in field:
        require(identifier(field.get("reason")), "non-current state requires reason")


def validate_fields(fields, definitions, captured_ms):
    keys(fields, set(), definitions)
    for name, field in fields.items():
        validate_field(field, definitions[name], captured_ms)


def validate_collection(collection, definitions, captured_ms):
    keys(collection, {"membership"}, {"entities"})
    membership = collection["membership"]
    validate_field(membership, one_of({"complete", "partial"}), captured_ms)
    if membership["state"] not in {"current", "historical", "static"}:
        require("entities" not in collection, "unknown membership cannot carry entities")
        return
    entities = collection.get("entities")
    require(isinstance(entities, list), "known membership needs an entity list")
    seen = set()
    for entity in entities:
        keys(entity, {"instance_id", "fields"})
        instance = entity["instance_id"]
        require(identifier(instance) and instance not in seen, "duplicate/invalid instance id")
        seen.add(instance)
        validate_fields(entity["fields"], definitions, captured_ms)


def validate_snapshot(snapshot):
    keys(snapshot, {"version", "source", "battle_id", "sequence", "captured_ms",
                    "coordinates", "stage", "collections"})
    require(type(snapshot["version"]) is int and snapshot["version"] == VERSION,
            "unsupported contract version")
    require(isinstance(snapshot["source"], str) and snapshot["source"] in SOURCES,
            "only synthetic/offline sources allowed")
    require(identifier(snapshot["battle_id"]), "invalid battle identity")
    require(integer(snapshot["sequence"]) and integer(snapshot["captured_ms"]),
            "invalid sequence or capture time")
    require(snapshot["coordinates"] == "bottom-left-row-col", "coordinate mismatch")
    captured_ms = snapshot["captured_ms"]
    validate_fields(snapshot["stage"], STAGE_FIELDS, captured_ms)
    keys(snapshot["collections"], set(), ENTITY_FIELDS)
    for name, collection in snapshot["collections"].items():
        validate_collection(collection, ENTITY_FIELDS[name], captured_ms)


def current_value(field, now_ms, max_age_ms):
    """None means unavailable; zero and False are valid observed values."""
    require(integer(now_ms) and integer(max_age_ms), "invalid freshness parameters")
    if not field or field["state"] != "current":
        return None
    age = now_ms - field["sampled_ms"]
    return deepcopy(field["value"]) if 0 <= age <= max_age_ms else None


class ObservationCursor:
    """Full snapshots only; explicit battle reset, no cross-frame merging."""

    def __init__(self, source, battle_id):
        require(isinstance(source, str) and source in SOURCES, "invalid source")
        require(identifier(battle_id), "invalid battle identity")
        self.source = source
        self.battle_id = battle_id
        self._snapshot = None

    def accept(self, snapshot):
        validate_snapshot(snapshot)
        require(snapshot["source"] == self.source and snapshot["battle_id"] == self.battle_id,
                "source or battle mismatch; create a new cursor")
        if self._snapshot is not None:
            require(snapshot["sequence"] > self._snapshot["sequence"], "out-of-order sequence")
            require(snapshot["captured_ms"] >= self._snapshot["captured_ms"],
                    "capture clock regressed")
        self._snapshot = deepcopy(snapshot)

    def _visible(self, now_ms, max_age_ms):
        require(integer(now_ms) and integer(max_age_ms), "invalid freshness parameters")
        return self._snapshot is not None and now_ms >= self._snapshot["captured_ms"]

    def stage_value(self, name, now_ms, max_age_ms):
        if not self._visible(now_ms, max_age_ms):
            return None
        return current_value(self._snapshot["stage"].get(name), now_ms, max_age_ms)

    def collection(self, name, now_ms, max_age_ms):
        """Return membership and fresh fields, or None if membership is unknown/stale."""
        if not self._visible(now_ms, max_age_ms):
            return None
        collection = self._snapshot["collections"].get(name)
        if collection is None:
            return None
        membership = current_value(collection["membership"], now_ms, max_age_ms)
        if membership is None:
            return None
        entities = []
        for entity in collection["entities"]:
            fields = {}
            for key, field in entity["fields"].items():
                value = current_value(field, now_ms, max_age_ms)
                if value is not None:
                    fields[key] = value
            entities.append({"instance_id": entity["instance_id"], "fields": fields})
        return {"membership": membership, "entities": entities}
