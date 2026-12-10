# EN-04 follow-up: pinned offline sequence and clock validation

This is an isolated research fixture, not a regional runtime adapter. The
sequence is deliberately synthetic (no real game capture or game ID). It
exercises an opening, two same-type allies, a paused game clock, partial
membership, stale samples, a missing collection, an explicit empty collection,
and a same-stage new battle with a fresh sequence. No device, process, network
or MAA access occurs.

Run:

    python -m unittest tools.game_update.test_observation_replay -v

## Provenance and time

The caller pins the raw UTF-8 JSON SHA-256 and exact source identity
(source kind, producer, producer version, dataset ID and clock ID) independently
of the replay. A content hash detects a mismatch against the pin; it is not a
signature, identity attestation, publisher permission or game-version proof.
The producer version is the synthetic fixture version, not an APK version.
JSON duplicate keys and nonstandard numeric constants are rejected.
Replay version and snapshot version are independent explicit gates.

The caller supplies an externally justified offset interval for that exact
clock ID: consumer_ms = source_ms + offset_ms. In the synthetic test the
interval is [990, 1010] ms and the source and consumer clocks are intentionally
different. At receipt, even the latest possible capture must be in the past.
At query, freshness uses the greatest possible age (consumer time minus
minimum offset minus sampled time); possible future capture uses the
earliest possible source time. Equality at the freshness boundary is allowed.
No extrapolation, drift calibration, clock sync or wall-time assumption.
The bound must remain valid for the entire fixture; a new clock requires a
new replay. Game time may freeze or advance independently of observation time.

Every new battle requires an explicit start event, a new unique battle ID and
a fresh cursor. No prior data is projected before a new accepted snapshot.
The replay requires ordered receipt times and nonregressing capture times,
including across battles sharing the same clock. A possibly pre-start capture
is rejected. This deliberately conservative rule assumes the fixture's start
event is a known boundary; a real source would need separate boundary evidence.
A rejected event fails the entire replay, rather than returning partial results.

## Limits

These tests validate consumer semantics under controlled inputs. They do not
measure real collection latency, verify real enemy/ally positions or field
semantics, establish an available source, prove authorization, or enable any
live read. Source and clock validation must be revisited for a documented,
permitted real observation source; independent evidence is required for build
identity, clock mapping, per-field accuracy and collection completeness.
