"""Version 2 source-neutral observation contract; no device access or actions.

V1 remains unchanged. This module validates already acquired observations.
A valid envelope is not proof of source authorization or field accuracy.
"""
from copy import deepcopy
from tools.game_update.observation_contract import (
    ENTITY_FIELDS as V1_ENTITIES, STAGE_FIELDS as V1_STAGE, identifier,
    integer, keys, nonnegative, one_of, require, tile, validate_field,
)

VERSION = 2
SOURCE_KINDS = {"synthetic", "offline", "runtime", "screen"}
IDENTITY_KEYS = {"kind", "producer", "producer_version", "build_id",
                 "account_scope", "session_id", "clock_id"}
PHASES = {"preparing", "active", "paused", "transition", "outside", "unavailable"}
BATTLE_PHASES = {"active", "paused"}
PROVENANCE = {"measured", "derived", "catalog", "synthetic"}
STAGE = dict(V1_STAGE, rows=lambda v: integer(v) and v > 0,
             cols=lambda v: integer(v) and v > 0, progress=integer,
             slot_limit=integer, occupied_slots=integer)
ENTITIES = {
    "allies": dict(V1_ENTITIES["allies"], max_sp=nonnegative),
    "enemies": dict(V1_ENTITIES["enemies"], tile=tile, sp=nonnegative,
                    max_sp=nonnegative),
    "stones": {"tile": tile, "origin": one_of({"manual", "generated"}),
               "triggered": lambda v: type(v) is bool},
}


def validate_identity(identity):
    keys(identity, IDENTITY_KEYS)
    require(all(identifier(v) for v in identity.values()), "invalid identity")
    require(identity["kind"] in SOURCE_KINDS, "unsupported source kind")


def _field(field, predicate, start, end):
    keys(field, {"state"}, {"sampled_ms", "value", "reason", "provenance", "frame"})
    state = field["state"]
    base = {k: v for k, v in field.items() if k not in {"provenance", "frame"}}
    if state == "candidate":
        require(identifier(field.get("reason")), "candidate needs uncertainty reason")
        base["state"] = "current"
    validate_field(base, predicate, end)
    if state in {"current", "candidate", "historical", "static"}:
        require(isinstance(field.get("provenance"), str) and field["provenance"] in PROVENANCE,
                "missing/invalid provenance")
        require(state not in {"current", "candidate"} or start <= field["sampled_ms"],
                "current sample predates capture window")
        require(state not in {"current", "candidate"} or field["provenance"] != "catalog",
                "catalog cannot be current")
        if "frame" in field:
            require(integer(field["frame"]) and state != "static", "invalid frame")
    else:
        require("provenance" not in field and "frame" not in field,
                "unknown cannot carry provenance or frame")


def _fields(fields, definitions, start, end):
    keys(fields, set(), definitions)
    for name, field in fields.items():
        _field(field, definitions[name], start, end)


def _collection(collection, definitions, start, end):
    keys(collection, {"membership"}, {"entities"})
    membership = collection["membership"]
    _field(membership, one_of({"complete", "partial"}), start, end)
    if membership["state"] not in {"current", "candidate", "historical", "static"}:
        require("entities" not in collection, "unknown membership cannot carry entities")
        return
    entities = collection.get("entities")
    require(isinstance(entities, list), "known membership needs an entity list")
    seen = set()
    for entity in entities:
        keys(entity, {"instance_id", "fields"})
        instance = entity["instance_id"]
        require(identifier(instance) and instance not in seen, "duplicate/invalid instance")
        seen.add(instance)
        _fields(entity["fields"], definitions, start, end)
        if membership["state"] != "current":
            require(all(f["state"] != "current" for f in entity["fields"].values()),
                    "current member under non-current membership")
        if membership["state"] in {"historical", "static"}:
            require(all(f["state"] != "candidate" for f in entity["fields"].values()),
                    "candidate member under historical/static membership")


def _aligned(*fields):
    """Only make cross-field consistency claims with explicit equal frame."""
    return (all(f and f["state"] == "current" and "frame" in f for f in fields)
            and len({f["frame"] for f in fields}) == 1)


def _consistent(snapshot):
    stage = snapshot["stage"]
    limit, occupied, slots = (stage.get(k) for k in ("slot_limit", "occupied_slots", "slots"))
    if _aligned(limit, occupied, slots):
        require(slots["value"] == max(0, limit["value"] - occupied["value"]),
                "inconsistent aligned slot counters")
    progress, total = stage.get("progress"), stage.get("total_enemies")
    if _aligned(progress, total):
        require(progress["value"] <= total["value"], "progress exceeds total")
    for name, collection in snapshot["collections"].items():
        stone_tiles = set()
        for entity in collection.get("entities", []):
            fields = entity["fields"]
            for lo, hi in (("hp", "max_hp"), ("sp", "max_sp")):
                a, b = fields.get(lo), fields.get(hi)
                if _aligned(a, b):
                    require(a["value"] <= b["value"], "current exceeds maximum")
            t, rows, cols = fields.get("tile"), stage.get("rows"), stage.get("cols")
            if _aligned(t, rows, cols):
                require(t["value"]["row"] < rows["value"] and
                        t["value"]["col"] < cols["value"], "tile outside map")
            if name == "stones" and t and t["state"] == "current":
                k = (t["value"]["row"], t["value"]["col"])
                require(k not in stone_tiles, "duplicate Stone tile")
                stone_tiles.add(k)


def validate_snapshot(snapshot):
    keys(snapshot, {"version", "identity", "sequence", "capture_start_ms",
                    "captured_ms", "phase", "battle_id", "coordinates", "stage",
                    "collections", "status"}, {"reason"})
    require(type(snapshot["version"]) is int and snapshot["version"] == VERSION,
            "unsupported contract version")
    validate_identity(snapshot["identity"])
    require(all(integer(snapshot[k]) for k in
                ("sequence", "capture_start_ms", "captured_ms")), "invalid clock/sequence")
    start, end = snapshot["capture_start_ms"], snapshot["captured_ms"]
    require(start <= end, "reversed capture window")
    phase, status = snapshot["phase"], snapshot["status"]
    require(isinstance(phase, str) and isinstance(status, str)
            and phase in PHASES and status in {"ready", "unavailable", "unsupported"},
            "invalid phase/status")
    require(snapshot["coordinates"] == "bottom-left-row-col", "coordinate mismatch")
    if status != "ready":
        require(phase == "unavailable" and identifier(snapshot.get("reason")),
                "failed source requires unavailable phase and reason")
    else:
        require(phase != "unavailable", "ready source cannot be unavailable")
    if "reason" in snapshot:
        require(identifier(snapshot["reason"]), "invalid reason")
    if phase not in BATTLE_PHASES:
        require(snapshot["battle_id"] is None and snapshot["stage"] == {}
                and snapshot["collections"] == {}, "nonbattle observation carries battle data")
        return
    require(identifier(snapshot["battle_id"]), "invalid battle identity")
    _fields(snapshot["stage"], STAGE, start, end)
    keys(snapshot["collections"], set(), ENTITIES)
    for name, collection in snapshot["collections"].items():
        _collection(collection, ENTITIES[name], start, end)
    paused = snapshot["stage"].get("paused")
    if paused and paused["state"] == "current":
        require(paused["value"] == (phase == "paused"), "phase/pause mismatch")
    _consistent(snapshot)


class ObservationCursor:
    """Explicit source/session binding, fail-closed projections, no data merge.

    now_ms must be in the pinned source observation clock; a cross-clock caller
    must first establish a conservative clock bound. Freshness uses the oldest
    possible sample time. Rebinding requires a new session and same account.
    """
    def __init__(self, identity):
        validate_identity(identity)
        self._identity = deepcopy(identity)
        self._seen_sessions = {identity["session_id"]}
        self._reset()

    def _reset(self):
        self._snapshot = None
        self._last_sequence = None
        self._last_capture = None
        self._battle = None
        self._retired = set()

    def rebind(self, identity):
        self._snapshot = None
        validate_identity(identity)
        require(identity["account_scope"] == self._identity["account_scope"],
                "account mismatch")
        require(identity["session_id"] not in self._seen_sessions, "session reuse")
        self._identity = deepcopy(identity)
        self._seen_sessions.add(identity["session_id"])
        self._reset()

    def accept(self, snapshot):
        # A rejected envelope cannot leave an older value presented as current.
        self._snapshot = None
        validate_snapshot(snapshot)
        require(snapshot["identity"] == self._identity, "source/session mismatch")
        seq, end = snapshot["sequence"], snapshot["captured_ms"]
        require(self._last_sequence is None or seq > self._last_sequence,
                "out-of-order sequence")
        require(self._last_capture is None or end >= self._last_capture,
                "capture clock regressed")
        battle = snapshot["battle_id"]
        if battle is not None:
            require(battle not in self._retired, "retired battle reused")
        if battle is not None or snapshot["phase"] in {"outside", "preparing"}:
            if self._battle is not None and battle != self._battle:
                self._retired.add(self._battle)
            self._battle = battle
        self._last_sequence, self._last_capture = seq, end
        self._snapshot = deepcopy(snapshot)

    def invalidate(self):
        """Revoke exposed data without resetting identity or ordering guards."""
        self._snapshot = None

    def inspect(self):
        """Diagnostic envelope; not a freshness-filtered decision input."""
        return deepcopy(self._snapshot)

    def latest_status(self):
        """Metadata only; None after a rejected envelope or explicit rebind."""
        if self._snapshot is None:
            return None
        return {k: deepcopy(self._snapshot[k]) for k in
                ("identity", "sequence", "phase", "battle_id", "status",
                 "capture_start_ms", "captured_ms", "reason") if k in self._snapshot}

    def fresh(self, now_ms, max_age_ms):
        """Return full fresh projection or None; unknown fields are omitted."""
        require(integer(now_ms) and integer(max_age_ms), "invalid freshness parameters")
        s = self._snapshot
        if not s or s["phase"] not in BATTLE_PHASES or not (
            0 <= now_ms - s["captured_ms"] <= max_age_ms
        ):
            return None

        def current(f):
            return f["state"] == "current" and 0 <= now_ms - f["sampled_ms"] <= max_age_ms

        def project(fields):
            return {k: deepcopy(f) for k, f in fields.items() if current(f)}

        result = {k: deepcopy(s[k]) for k in ("version", "identity", "battle_id", "sequence", "phase", "status",
                                               "coordinates", "capture_start_ms", "captured_ms")}
        result["stage"] = project(s["stage"])
        result["collections"] = {}
        for name, collection in s["collections"].items():
            m = collection["membership"]
            if current(m):
                result["collections"][name] = {
                    "membership": deepcopy(m),
                    "entities": [{"instance_id": e["instance_id"],
                                  "fields": project(e["fields"])}
                                 for e in collection["entities"]],
                }
        return result
