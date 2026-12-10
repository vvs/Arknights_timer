# EN-04: source-neutral offline observation contract

The first slice is a standalone Python contract and synthetic regression suite.
It is not a collector, regional offset profile, MAA dependency, live integration,
or proof of any live capability. Only synthetic/offline source kinds are accepted.
No device access, input actions, transport or third-party dependency is involved.

Run from repository root:

    python -m unittest tools.game_update.test_observation_contract -v

## Semantics

Version 1 snapshots contain source, opaque battle ID, increasing sequence,
capture time in integer milliseconds, an explicit bottom-left row/column
coordinate convention, optional stage fields and enemy/ally collections.
All timestamps belong to the same observation clock domain (for offline
fixtures, the fixture timeline). A consumer must supply the matching clock
and freshness bound; these are not game-time timestamps or wall-clock UTC.

Each field has a state: current, historical, static, unavailable, or
not_collected. Current/historical/static require a typed value and sample
time; unknown states require a reason and carry no value. Non-current data
is never returned by the fresh-value projection. Omission means unknown.
Zero, false and empty lists are distinct from unavailable. Static catalog
values must not be promoted to current observations.

Collections declare complete or partial membership independently of each
entity's optional fields. An empty partial collection is not proof of no
entities. Unknown membership cannot carry an entity list. Each instance has
a unique opaque ID within its collection; duplicate operator types are valid.
IDs have no meaning across battles. Continuous positions are finite row/column
coordinates; deployed tile coordinates are nonnegative integers. No screen
pixel or MAA coordinate conversion is assumed. The first slice does not
assert map bounds, entity lifecycle completeness, route semantics, stock
semantics, or whether any source can actually collect these fields.

ObservationCursor accepts only full snapshots of its explicitly selected
source and battle. It rejects duplicate/out-of-order sequence and regressing
capture clocks, copies accepted input, and never merges previous fields into
a new snapshot. Create a new cursor on a verified battle/source transition.
Projection rejects queries before the accepted capture time and returns only
fresh membership and independently fresh field values.
An unavailable or stale collection returns None, not an empty list. No
capability is inferred from a missing field or a failed validation.

## Follow-up

Validate additional malformed inputs and representative offline frame
sequences before agreeing on a source adapter. A future adapter would require
independent provenance/version validation, explicit authorized source and
clock reconciliation, and observe-only comparison against ground truth.
No live capability is enabled by these tests. The 5-10 Hz and p95 age
under 250 ms targets are proposals only, not measured results.
