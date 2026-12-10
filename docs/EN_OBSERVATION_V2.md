# P6-I5: battlefield observation contract v2

The existing v1 offline contract and replay remain unchanged. V2 defines a
source-neutral JSON-shaped snapshot and a fail-closed consumer cursor, with a
pure offline normalizer for already-recorded v1 EN observer results. It does
not attach to a device, start a reader, change gameplay decisions, or establish
permission to use a runtime source. Python validation in
`tools/game_update/observation_v2.py` is the normative implementation.

## Envelope and identity

All envelopes have version=2, identity, sequence, capture_start_ms, captured_ms,
phase, battle_id, coordinates, stage, collections, status; reason is optional
except on source failure. Unknown keys are rejected.

Identity is an explicit caller-pinned tuple: kind (synthetic/offline/runtime/
screen), producer, producer_version, build_id, account_scope, session_id,
clock_id. Values are nonempty strings. Do not infer the account from the
device, unit list or previous account. Use a distinct offline replay scope for
unassigned historical evidence. This tuple identifies the asserted source;
it is not a signature, account authentication or publisher authorization.
Runtime output is an explicit opt-in via the managed EN reader adapter; screen remains a representable but unimplemented source kind.

Sequence strictly increases within one reader session. Capture end must not
regress. Times are integer milliseconds in the explicitly named observation
clock, not game time or UTC. The capture window brackets acquisition, and
sampled_ms is the conservative oldest possible observation time for that
field. Current/candidate sample times must fall within that window. Capture
end is not a substitute for field sample time. Clock conversion requires an
externally justified conservative bound; do not compare a replay clock to
wall time. A frame number is optional and only relates fields in the same
battle/session. Equal frame numbers do not prove an atomic engine snapshot.

Phase: active, paused, preparing, transition, outside, unavailable. Status:
ready, unavailable, unsupported. Only active/paused with ready status can
carry a non-null battle ID and battlefield data. All other phases carry null
battle ID and empty stage/collections. A verified outside/preparing boundary
retires the preceding battle identity; an uncertain transition or temporary
unavailable gap clears exposed data without retiring that identity. A
different verified battle ID retires the previous one, even on the same
stage. No reused retired battle IDs within a session. No implicit account
switch, reconnect or clock change.

## Fields and collection semantics

Each field uses a state envelope:

- current: typed value, sampled_ms, provenance; optional frame and reason.
- candidate: same typed value/timestamp/provenance, plus uncertainty reason;
  available for research/diagnostics only, never decision-ready.
- historical/static: typed value, sampled_ms, provenance and reason; not
  projected as current. Static has no battle frame.
- unavailable/not_collected: reason, no value, timestamp, provenance or frame.
- omission: unknown, never inherited from a prior row.

Provenance is measured, derived, catalog or synthetic. Catalog values must
not be marked current/candidate. Provenance describes origin, not validation
strength. Current is an explicit producer claim that must be established
against independent evidence before use; schema validation cannot establish
the truth of that claim. Candidate numbers remain candidates even if within
reasonable ranges. A consumer must independently authorize and pin its source.

Stage fields (all optional): stage_id (canonical resource identifier where
available), game_time_s, fixed_frame, paused, rows, cols, dp, lives, slots
(remaining capacity), slot_limit, occupied_slots, progress (HUD progress),
defeated, missed, total_enemies, wave_index, stone_stock (finite deployable
card inventory; not Stone count or placement eligibility). Counts are
nonnegative integers; dimensions positive. Raw vs valid finished/killed/missed
semantics must be established rather than silently relabeled as HUD counts.

Collections: allies, enemies, stones. Each has membership field
(complete/partial) and, when membership is known or candidate, entities.
Each entity contains an opaque instance_id unique within its collection and
fields. A partial empty collection is not evidence of absence. Unknown
membership has no entity list. A current complete collection is complete for
the declared battlefield domain, not merely one internal registry. A
complete membership claim does not imply all per-entity attributes exist.
Identity is scoped to the battle/session, not a global persistent identity.

Allies: type_id, tile, direction, hp, max_hp, sp, max_sp, skill_active, kind
(operator/token/device). Enemies: type_id, position, tile, hp, max_hp, sp,
max_sp, route_index, route_progress, airborne, lifecycle (active/defeated/
escaped). Optional fields do not imply the producer can collect them.
Coordinates are bottom-left-row-col, zero-based; tile coordinates are
nonnegative integers, positions finite continuous row/col. No screen pixel
conversion or previous-frame position interpretation is implicit.

Stones are a **separate** location collection, independent of allies and
stone_stock. Fields: tile, origin (manual/generated), triggered (optional,
not a visibility or lifetime assertion). One current Stone location per
tile; a tile-based record identity is not proof of persistent object
identity. A generated Stone may exist on a nonbuildable tile. Do not infer
manual deployment/reclaim eligibility, actual active lifetime, HP, or origin
from terrain, trigger state or inventory. Regular unit membership cannot
establish complete Stone coverage; a dedicated aligned source must supply
that domain. The accepted standalone OF-5 frame3766 experiment confirms eight
positions for that reference only. Its report does not include the full
session and observation-time envelope; do not splice it into another row.

When current fields explicitly share a frame, validation rejects inconsistent
comparable slot counters (slots=max(0,limit-occupied)), progress above total,
HP/SP above corresponding maximum, and tiles outside current map dimensions.
Do not publish comparable counters if the underlying semantics differ.
No enforced cross-field equality for independently timed/frame-less fields.
Duplicate current Stone tiles are rejected even with distinct record IDs.

## Consumer and fallback boundary

Create ObservationCursor with an independently selected identity.
accept(snapshot) validates, copies and replaces the full prior envelope.
Any rejected envelope invalidates previously projected data but retains
sequence/capture guards. rebind(identity) requires a new session ID and same
account, clears the projection and resets session-local order. Reused
sessions are rejected. Caller must revalidate compatibility before rebind.
For failed normalization before accept, discard that projection/abort replay.

fresh(now_ms,max_age_ms) returns None if there is no accepted active/paused
envelope or it is stale/future; otherwise returns only current and individually
fresh stage fields and collections with fresh current membership. The result
retains field provenance, frame and timestamp (it is a projection, not a new
source snapshot). Zero, false and complete empty remain distinct from unknown.
inspect() exposes a copied diagnostic envelope including candidates and
historical/static fields; latest_status() provides metadata only. Neither
is decision-ready. A rejected observation or source failure must fall back
to independent screen evidence or existing safe behavior, not an earlier
runtime snapshot. No implicit change to Native17.

## Offline evidence adapter

`tools/game_update/observation_recorded.py` accepts pinned bytes (explicit
bracket JSON or JSONL), expected SHA-256, source, profile and offline identity.
It rejects duplicate JSON keys, nonstandard numeric constants, unsupported
record versions and sequence/battle/session mismatches. Output is all-or-
nothing. Hash pins verify bytes, not signatures or authorization. The
normalizer deliberately maps recorded stage, counter and unit measurements
to candidates, not current values. Unit-manager completeness is reduced to
partial battlefield coverage; identity-less members are omitted. Raw pointer,
engine class details, protected payloads and previous-frame unmapped
positions are not exported. A missing or invalid aligned Stone domain stays unavailable. An optional S3 registry input now supplies candidate positions, origins and trigger flags; even a complete registry is only partial battlefield evidence.
Unavailable/transition/outside rows carry no battlefield data. The optional managed reader output path now calls the same pure row converter; there is still no MAA decision integration.

Reproducible tests (repository root):

    python -m unittest tools.game_update.test_observation_v2 tools.game_update.test_observation_recorded
    python -m unittest discover -s tools/game_update -p "test*.py"

Archived private reports remain outside Git. The six-row paused OF-5
frame1153 reference and 300-row pause-fix recording were successfully
normalized using their recorded SHA-256 pins and the checked-out profile
hash. 194 active / 92 paused / 14 withheld transitions, one battle identity,
zero unverified decision-field leakage. Exact numeric HP/SP, nonzero escape
semantics, complete live Stone collection and long-session cleanup still
need their respective validation. Before any persistent integration, resolve
the cleanup/endurance issue, verify publisher compatibility/account risk and
review the observe-only adapter and independent comparison. No gameplay
decision changes or auto-deployment.

## P0 managed stream and aligned Stone domain

The existing reader can emit v2 envelopes as an explicit opt-in
(`--contract-v2`, managed lifecycle, explicit account scope). The adapter
pins its supervisor identity, source and profile; it withholds unknown reader
epochs until an observed row verifies the profile. A new verified reader
epoch requires a disconnect boundary and increased connection attempt.
Sequence/clock regressions, reused epochs and malformed rows revoke output.
A raw observed label alone does not establish a new reader epoch: the
normalized envelope must contain a classified active or paused battle.
An unverified observation retains the prior identity and disconnect boundary.
An expired sample preserves the bounded diagnostic reason 'sample_expired'
without authenticating a new epoch or exposing data. A later valid sample
may recover the existing epoch; no freshness threshold is relaxed.
Startup or cleanup errors go to stderr, not mixed-version stdout; consumers
must invalidate their projection on EOF/error. Account scope is a caller
assertion, not account authentication. All existing experimental measurements
remain candidates, not current decision evidence.

The optional S3 Stone domain carries the same reader and battle identity,
a bounded capture interval and the exact aligned core frame. Tile coordinates
are validated against map bounds; manual/generated origin and trigger state
are separate from stock and ordinary unit membership. A malformed, missing,
stale or differently framed domain becomes unavailable without substituting
old records. Complete registry membership is not verified battlefield
completeness. The previously accepted standalone report is still not joined
to another sample.

Live raw output was replayed through the adapter: 20/20 active rows (18 Stone
candidate domains) and 282 combined lease rows (63 active, 218 outside,
one unavailable terminal lease row). 24 of 63 active combined samples had
Stone candidates; 39 were withheld after an unmapped read beginning at a new
Stone placement. No candidate leaked into decision-ready projection. Direct
v2 CLI formatting and failure handling were tested with a synthetic
supervisor, not a separately authenticated live account. No MAA consumer
or persistent deployment is enabled.

## Offline replay termination boundary

`observation_replay_boundary.ReplayBoundary` is an offline/synthetic-only
consumer of caller-supplied v2 JSONL records. It pins one explicit identity;
it never opens a device, launches a producer, or reconnects a source. Each
record must be UTF-8 bytes ending in LF (CRLF accepted), with a configurable
64 KiB default limit (1 MiB maximum). It rejects duplicate JSON keys,
nonstandard constants, invalid framing, identity mismatches and ordering
regressions. EOF, explicit close and any parsing/validation failure revoke
the snapshot and permanently close that replay epoch. Callers must bound
their reads before supplying records and call close on I/O failure; this
object does not detect a silent or disconnected producer by itself.
Existing per-field freshness rules continue to apply between records.

Tests exercise normal and nonzero test-owned child exit, truncated output,
forced termination, and in-memory protocol faults. These tests establish
offline consumer invalidation and local test-child reaping only, not Android
helper termination, transport cleanup or authorization of live collection.
No live reader or MAA integration uses this module.
