# EN live reader — first bounded acquisition slice

**Status:** experimental, observation-only, tested on the user's existing
MuMu Global Android 37.7.41 ARM64 process. No game input, memory writes,
persistent helper installation, privilege changes, integrity modifications, or MAA
integration. Local device owner authorized the read-only access. Publisher
permission and account risk remain unresolved.

The reader accepts a previously verified, process-specific BattleController
binding. It verifies the installed base and ARM64 split APK hashes against
the offline audit and checks PID/start ticks/boot identity, class and
singleton identities, active controller state and reciprocal Scheduler
ownership. Every sample checks binding consistency and a stable logical
frame. It emits JSONL, with only the validated plain fields: fixed_frame,
game_time_s, total_enemies. Missing fields/collections are unknown, not zero
or empty. An invalid or expired sample emits unavailable with no old values.
A local observation epoch changes on root change, frame regression or an
unverified discontinuity; a verified pause-state transition alone does not
reset an established epoch. It is not an authoritative game battle identifier. The generated reader_session_id distinguishes invocations.

Run from repository root on the existing verified process:

    python -m tools.game_update.en_live_reader --adb <adb-path> --serial <serial> --binding <verified-binding.json> --sha256 <binding-sha256> --samples 50 --hz 5

The binding is local/ignored and must not be copied between processes or
accepted from an untrusted source. Restart, address change, unsupported build
or absent battle fails closed; automatic rediscovery is not implemented.
No public network listener is opened; optional native transport below uses a temporary private channel. Sampling is bounded (1–300 samples,
1–10 Hz). Sampled_ms is the host monotonic start of the guarded read,
captured_ms is its completed validation time; sample_duration_ms includes
preflight, observation_age_bound_ms measures the conservative read-to-validation
bound, not the game's internal age or cross-machine delay. >250 ms age is
rejected. Poll cadence depends on measured end-to-end duration. The strict
frame guard may reject samples during advancing gameplay; the integrated
reader's moving-battle acceptance remains to be measured.

This first slice is deliberately separate from the offline-only observation
contract and is not an MAA integration. No inference of pause solely from
clock stability, no exact HP/SP, no entity membership, no DP/lives/kill
counter interpretation. These capabilities are unavailable rather than
simulated. Automatic scene transitions, restart recovery, extended live
accuracy/overhead and sustained-rate acceptance remain open.

Run the independent regression suite:

    python -m unittest tools.game_update.test_en_live_reader -v

## Optional upstream native transport

The optional transport reuses the unmodified upstream C helper at
`tools/enemy_health/memsrv.c` (protocol v5). Compile from the reviewed local
source, outside tracked source paths, and pin the resulting SHA-256
independently. The original ADB-dd reader remains the default/reference.

Example build (Zig installed):

    zig cc -target x86_64-linux-musl -static -O2 -o <local-cache>/memsrv-x86_64 tools/enemy_health/memsrv.c

Add `--memsrv <binary> --memsrv-sha256 <pinned-digest>` to the same reader
command. The existing APK and process gates still run before helper deployment.
This test uses the emulator's primary x86-64 ABI; the Android game is ARM64.
Both source-built ARM64 and x86-64 binaries returned the protocol banner.
Do not infer binary compatibility solely from the target application's ABI.

The adapter uses only bounded packed reads, not scans, RNG, arbitrary
user-supplied read requests, or game writes. It temporarily uploads and verifies
the executable inside a private per-session directory, launches a single-client
Unix-domain socket with a 90-second device-side timeout, forwards an ephemeral
local port through ADB, and removes only its own resources on exit. It does not
restart adbd, change root privileges, install a system service, or expose a
device TCP listener. Nominal native polling duration is capped at 60 seconds.
MuMu's adb shell converts LF into CRLF even in non-PTY mode; direct shell
stdout is therefore not a byte-preserving transport. The private socket
preserves binary payloads. Protocol mismatch, short response, timeout or EOF
fails closed; no automatic reconnect or fallback within a session.

This is still the same experimental observation reader. Validation and
publication remain on the host. Native transaction plans and device-side
sampling loops are not implemented here. Automatic restart rediscovery,
full scene lifecycle, moving-battle acceptance, entity support remain open; the versioned profile is described below. No claim of publisher approval or full EN support.

## Version-specific observation profile and stage identity

The bundled `tools/game_update/profiles/en-37.7.41-observation.json`
contains the verified APK/build identity, metadata and stage-table
fingerprints, field offsets, wire types and evidence labels for the narrow
live reader. No process-specific address is stored in this profile. It is
reviewed repository configuration, not an arbitrary external read-plan
interface. A changed profile requires review and revalidation; its digest
is included in observed output. The native helper remains unchanged.

To add live stage resource identification and optional static resolution,
pass `--stage-table <pinned-EN-stage_table.json>` with either transport.
The table is the separately pinned community EN game-data snapshot from
ArknightsAssets/ArknightsGamedata, not the APK's own serialized stage table.
The reader validates the live string object, exact resource string and
before/after guards. It publishes the resource string as a live field,
and stage ID, code and name as separate static reference data only when
the exact resource has a unique table match. Ambiguous or absent matches
never choose an arbitrary variant. No map data, enemy wave schedules,
or live entity collections are added in this slice.

The actual paused OF-3 ("Race Walking") session yielded 30/30 samples with
the exact resource and unique stage-table match at 9.874 Hz, median full
sample duration 62 ms, p95 observation age bound 32 ms. Active battle
sampling and automatic process/battle lifecycle remain unverified.

## Static Phantom map context (offline)

`tools/game_update/en_stage_context.py` normalizes all 54 previously pinned
EN Phantom level assets into a static context index. It verifies the exact
manifest digest, regional revision, individual file sizes and hashes. Tile
indices are resolved and source rows reversed exactly once to the documented
bottom-left coordinate convention. Authored tile properties, route definitions,
extra routes and options are preserved. The wave count is authored, not the
actual runtime schedule. Exact full resource lookup (case normalization only)
never falls back to a basename. No runtime occupancy or active entity data is
inferred. The stage assets are a separate community data snapshot, not proof
of the active map or selected IS variant. The index is intentionally separate
from the live JSONL stream and not deployed to MAA.

    python -m tools.game_update.en_stage_context <pinned-phantom-levels> <research-output.json>

This step is entirely offline and does not connect to MuMu or interrupt farming.

## Experimental unit membership and plain IDs

Add `--units` to the native reader command to enable the candidate unit
observation domain. It follows the exact EN BattleController/UnitManager
fields and separately labeled upstream candidate array-layout definitions.
Container classes, array bounds, unique non-null member pointers, object
classes and strings are checked. Token inheritance must be verified before
reading its inherited plain ID. A final same-frame confirmation re-reads
roots, headers, members and IDs. Unit-domain rejection does not replace
otherwise valid core observations. The unit frame can differ from the core
frame; both timestamps remain explicit. No claim that membership equals
visible/alive entities, and sample-local indices are not durable instance
IDs. The output is experimental and separate from the validated contract.

Actual live IS tests during MAA farming: first pass accepted 67/100 unit
samples; after class-identity caching and Token ancestry checks, 58/100
accepted, 40 frame-change and 2 binding-change rejections. Core observations
100/100 in both tests. Second median full sample 109.5 ms. Captured Fang,
Wang, Degenbrecher, Kroos, Blue Poison, Reserve Operator - Melee, enemies,
and `token_10064_wang_stone1` (six separate members in one sample). IDs are
plain game strings; names may be resolved against pinned static data.
No independent visual membership/position verification or stable instance
identity yet. Future work: tighter batch confirmation, entity position and
visible status validation; no protected counters, gameplay inputs, or MAA
integration in this slice.

## Offline battlefield recording inspector

`tools/game_update/en_battlefield_inspector.py` generates a standalone HTML
viewer from a hash-pinned JSONL recording, static map catalog and static
identity catalog. It never reads the device. Run with `--help` for the six
input path/digest arguments and output path.

The viewer provides manual screenshot comparison, navigation and an optional
skip-unavailable filter. Select a screenshot, manually confirm its alignment
with the selected observation, select a unit member, then click a reference
map tile. Each annotation is bound to the recording, observation, session,
battle, unit frame, domain and sample-local member index. Navigation resets
selection and alignment. The exported JSON explicitly labels coordinates as
manual screenshot annotations, with user-asserted rather than independently
verified alignment. It is not a live-data or MAA input contract. No recorded
coordinates are invented, no annotation is automatically propagated between
observations, and no durable entity identities are inferred. Screenshot files
stay local to the browser. The browser does not persist annotations across
reload; export before closing.

The v2 generated viewer was exercised in an isolated headless Edge profile:
navigation to the last accepted observation, 88 map cells, annotation gating,
manual tile selection and marker rendering, provenance in the export document,
no marker leakage into other samples, return to annotated sample, clearing,
and skipping unavailable samples. This is a UI smoke test with a dummy image,
not verification of actual screenshot alignment or game coordinates.

## Experimental map-relative unit tiles

Use `--units --unit-tiles` to add candidate grid positions. The live Map
and Tiles2D roots are type-checked, the array length must equal rows times
columns, and the map must contain unique non-null tile references. A unit's
root/current tile must be a member of that map and have verified Tile class
ancestry. Token root-tile reads require Character ancestry. Unrecognized
units or missing/nonmember tiles retain null positions. Coordinates follow
the upstream row-major bottom-left convention; independent orientation
verification is still pending. These are root/current tiles, not continuous
enemy positions, not independently verified visible occupancy. The original
ID-only mode remains available. Repeated identical confirmation reads are
deduplicated; inconsistent discovery values and changed guards are rejected.

Actual moving IS observation, Traveler From Afar, 11x7 map: 120 attempts,
120 core observations, 66 accepted unit/tile snapshots, 54 frame-change
rejections, median full duration140ms. All accepted live dimensions match
the pinned static map. Across accepted snapshots 462/462 Character and
300/300 Token member occurrences yielded tile coordinates; 30/36 Enemy
occurrences yielded coordinates, 66 Trap occurrences were unsupported.
Counts are repeated per-sample member occurrences, not unique entities.
An independent graphic-coordinate/static-key cross-check was attempted
afterwards but the battle was no longer active; no cross-check result.
No new persistent identities, HP/SP, protected fields, or game actions.

## Experimental plain unit details and packed confirmation

Use `--units --unit-details`, optionally with `--unit-tiles`, to request
plain HP, creation time, respawn count and enemy previous-frame position
candidates. Entity instance candidates are opaque reader-epoch-scoped
hashes of object reference, creation time, respawn count and type. They
distinguish same-type members and can recur across accepted snapshots, but
are not authoritative engine instance IDs; object reuse/lifecycle semantics
remain unverified. No raw object addresses are published. Invalid numeric
fields remain null. SP and protected fields are deliberately not decoded.

When tiles and details are both enabled, a separate optional TileGraphic
coordinate agreement field is collected only for the expected class.
Unrecognized graphics remain null. Previous-position coordinates are kept
in their engine coordinate convention without automatically converting them
to a current tile. Position and HP are experimental, not externally verified.

First active IS detail recording: From Afar (12x8), 100 core observations,
16 accepted unit snapshots, 73 frame-change and 11 binding-change
rejections, median full duration187.5ms. 20 distinct candidate IDs,19
recurring,9 IDs with changing HP and5 with changing fractional enemy
position. All178 enemy occurrences with both fields had round(x)=col and
round(y)=row. This corroborates the coordinate convention across two
runtime fields, not independent visual alignment. TileGraphic agreement
unavailable in all sampled members. All recognized Character/Token/Enemy
occurrences had candidate HP and identity; Trap remains unsupported.

Subsequently increased the bounded packed native read limit from64 to512
requests (upstream max8192; per-request192-byte limit unchanged). Frame
reads bracket the confirmation and mutable HP/position values inside one
packed request when it fits. Structural fields still match their discovery
values; mutable HP/position are taken from the final guarded pass rather
than required to remain unchanged during discovery. This is not an atomic
engine transaction. The follow-up live benchmark found no active battle
in100 attempts, so improved live acceptance and throughput are not yet
established. Regression tests cover the larger packed read and bounds,
frame rejection, final-pass HP, invalid numeric fields, identity scope and
creation/respawn changes, and graphic agreement fixtures.

## Active packed confirmation and batched discovery

Active packed-confirmation run: 120 attempts, 39 valid core observations,
33 accepted unit snapshots (84.6% of active samples), 6 binding-change
rejections, no unit-frame-change rejections. Then 25 not_verified_playing
and 56 no_active_battle observations. This provides a real battle-exit
sequence, not a complete cross-battle lifecycle test.

Native discovery now batches named fields after class checks, with per-sample
read reuse and final guard revalidation. Array, object, string, ancestry,
identity and age checks are retained. The next live run collected 150/150
core observations and 115/150 detailed unit snapshots (76.7%), with 34
binding-change and one frame-change rejection. Median full sample125ms
versus187ms in the preceding packed-confirmation run (different battles,
not a controlled speed comparison). Median age bound94ms. 33 identity
candidates,32 recurring,18 with HP changes,18 with position changes and
six with changed collection indices. No observed ID/type conflicts.
1034/1064 enemy previous-position/tile pairs round to the same tile;
the remaining30 differ by at most0.581 grid units on either axis.
The two fields represent different time/position semantics; no forced
rounding or independent visual validation. All173 combined tests pass.

## Frame-aligned stage and unit observations; plain additional attributes

Optional `--unit-attributes` requires `--units --unit-details`. It adds
location boolean, raw direction code, raw finish-reason code and maximum
SP candidates for supported entity classes. Unknown or invalid values
remain null; zero and false are preserved. No direction/finish-code semantic
mapping is asserted. Current SP and cached maximum HP remain unavailable
because the upstream paths use protected layouts.

Whenever unit observations are accepted, the final frame-guarded acquisition
also reads and validates the stage clock and total enemies. The outer stage
fields then represent the same guarded frame as the unit observation.
If final stage validation fails, the original core observation is retained
and the unit domain is unavailable. This is not an atomic engine snapshot.

Live IS resource Obt/Roguelike/RO1/level_rogue1_1-4:120/120 core,
115/120 detailed accepted (95.8%), five binding-change rejections,
no frame-change rejections; 115/115 stage/unit frame agreement,
median full acquisition109ms. Fang/Kroos/Wang maximum SP25/4/50;
five Stones maximum SP0, HP1080 in last accepted sample. Raw enum codes
and candidate HP not independently verified. An attempted screenshot
bracket immediately afterward encountered no_active_battle in all ten
attempts; no paired screenshot or visual verification obtained.
Six new regression tests,179 combined PASS.

## Optional read-only current SP and cached combat attributes

The user explicitly requested completeness of ordinary gameplay information,
including the encoded numeric values displayed or represented by the game.
This extends the earlier plain-only scope for unit SP and named cached
attributes. It does not change the helper or any game state, integrity
mechanism, account/security data, or network traffic. The existing native
helper opens process memory O_RDONLY.

Exact local Global37.7.41 metadata and ARM64 ELF inspection confirmed
Entity.m_sp is Torappu.ObscuredFP; Entity.m_attributes is
Torappu.Battle.Attributes; Attributes.m_cachedData is ObscuredFP[];
the value type wraps CodeStage.AntiCheat.ObscuredTypes.ObscuredLong.
Its extracted value-type fields (after subtracting the boxed object header)
and the 40-byte inline field span agree with the upstream representation.
The exact EN AttributeType enum confirms the nine selected indices.
No generic field/address API or write capability is added.

Use the explicit `--cached-stats` option with `--units --unit-details
--unit-attributes` (and optionally `--unit-tiles`). The additional fields
are collected in the final guarded frame. The cached attribute object and
array identity, length and binding are checked. Uninitialized, malformed
or inconsistent active check values remain unavailable; no repair or
substitution is attempted. The host publishes only interpreted candidates,
never encoded payloads or keys. A set cache-dirty bit conservatively
suppresses the corresponding selected attribute (bit/index correspondence
is the upstream layout assumption, not independently validated). The
status distinguishes complete, partial and unavailable cached candidates.
These fields are experimental, not externally verified or authoritative.
The default reader remains unchanged unless the optional fields are enabled.

Live Vintage Transport (resource Obt/Roguelike/RO1/level_rogue1_3-3):
120/120 core,111/120 detailed accepted (92.5%),111/111 same-frame
alignment,5 binding and4 frame rejections. Median full125ms, p95 141ms.
Across accepted samples,1270 member occurrences (369 friendly,901 enemy)
all yielded SP and maximum HP candidates within current/max bounds.
1267 complete and3 partial cached attribute records; the latter had a
set dirty bit for ATK. 20 distinct identity candidates,3 with changing
SP. Fang SP0?24/25; Wang SP0?50/50. Example frame384: Fang HP1347/1431,
SP17/25, ATK354 DEF356 RES5; Wang HP1704/1704 SP41/50 ATK804 DEF183 RES5.
No independent visual comparison in this run.

## P6-I1: essential battlefield counter candidates

Use the optional --counters flag with the native transport. Named fields
from the exact EN APK metadata and upstream container conventions provide
DP, life points, deployment limit, active player character count, candidate
available slots, finished/killed/valid-finished/valid-killed/valid-missed
counts, and remaining finite Wang Stone card stock. No writes or integrity
changes. Values with invalid numeric representation or missing sources
are unavailable rather than replaced by zero. The player side is explicit,
the cost manager owner is checked, and side dictionaries, arrays, card
identity, deck ownership and finite-token status are checked. The Stone
stock is the remaining card count, not the number of deployed Stones or
a guarantee that deployment is currently possible. A missing Stone card
does not mean zero inventory. The available-slots derivation is a candidate
based on limit minus active count, not independently established for all
stage modifiers and exceptions.

The counter domain has its own frame, acquisition timestamps and guard
pass, independently of the unit and core frame. Do not treat combined
domains as a single atomic snapshot. A failed counter read retains valid
core data. Optional source failures are isolated where possible; final
structural/frame validation remains mandatory.

Live benchmark resource Obt/Roguelike/RO1/level_rogue1_4-3:120/120 core,
119/120 counter snapshots accepted, one frame-change rejection, median
full duration125ms, all eleven candidate fields available in every
accepted counter sample. DP1-17, lives11, deployment limit7, occupied1-3,
available4-6, finished/killed/valid-finished/valid-killed0-4, valid-missed0,
Stone stock0/7/8. Separate screenshot bracket frames2884-2916, capture
request656ms: HUD11 lives,12/27 enemy progress,0 available slots,14 DP,
Stone card x7. Lives/slots/progress stable in both observations; DP13->14
and Stone stock7->6 changed during bracket, and screenshot agrees with
an endpoint for each, not an exact simultaneous match. Nonzero missed
count and distinction of raw/valid finished/killed semantics remain
unverified by external evidence.

Afterward tightened nested TokenCard namespace validation to the extracted
empty namespace, isolated optional discovery failures and added nine
synthetic tests. The combined benchmark encountered no_active_battle in
all100 attempts, so final class restriction and combined latency have
not yet been verified on an active battle. No game inputs or helper
persistence. I1 first readings and HUD corroboration achieved; full
acceptance remains open until those limitations are addressed.

### P6-I1 combined active verification (Dec 10)

The finalized counter reader, including the tightened nested TokenCard
class check, was subsequently exercised with units, tiles, details and
plain attributes enabled (extended cached stats disabled). Active IS
resource Obt/Roguelike/RO1/level_rogue1_5-4:150/150 core,148/150 counter,
141/150 both unit and counter domains accepted; two counter binding
rejections, median combined172ms among accepted counter rows. All eleven
counter candidates available in each accepted counter domain; DP3-42,
lives11, limit7, occupied5-7, available0-2, finished/killed and valid
counts12-20, missed0, Stone stock1/4/5/6/7/8. Counter frame minus unit
frame0-5 among rows accepting both domains. Preserve separate timestamps;
no claim atomic combined snapshot. Nonzero escaped count and distinction
of raw/valid counters remain externally unverified. No deliberate leaks
or game inputs to manufacture test cases.

## P6-I2: controller lifecycle candidates

Optional --lifecycle enables guarded controller observations before and
after a battlefield sample. Exact EN metadata confirms controller state
enum NONE=0, INITED_BUT_NOT_START=1, PLAYING=2, FINISHED=3 and result
NOT_YET=0, WIN=1, LOSE=2; loaded flag is a declared boolean. Outside battle
means a verified null controller slot, not a particular navigation scene.
The playing/paused distinction uses the upstream pause-key collection
interpretation with class and count checks; a failed pause binding is
playing_pause_unknown, never an assumed unpaused state. The generic
container layout and actual paused behavior remain candidate evidence.
Do not infer pause from a stationary clock. Non-playing states and a
transition during acquisition suppress battlefield domains. The reader
epoch also includes the resource identity, and a counter frame preceding
the stage/unit frame is rejected. Conservative discontinuity behavior
may split one true battle into multiple reader epochs; these are not
authoritative engine battle identifiers. No automatic process rediscovery.

First live lifecycle-only (core plus lifecycle) run on resource
Obt/Roguelike/RO1/level_rogue1_5-3:250/250 playing observations,
pause_key_count0 throughout, one reader epoch, median full188ms,
wall51.125s. No actual pause, completion or next battle in this interval.
Seven synthetic regression tests cover preparation, active, pause/resume,
completion, null slot, next battle, stationary clock, unknown pause,
mid-sample completion, torn null slot, invalid enum and process mismatch.
Live transition/paused validation and full combined lifecycle latency
remain outstanding. Keep I1 nonzero missed verification open as well.

### P6-I2 additional lifecycle safeguards

Playing controllers must be loaded and have result NOT_YET before
battlefield acquisition. Otherwise classify as playing_not_loaded or
finishing; neither publishes battlefield values. Match the actual core
controller/native identity to the pre/post lifecycle observations.
Reconfirm the core binding, including scheduler and stage identity when
available, after optional acquisition domains. A changed binding discards
the entire row rather than publishing an earlier core snapshot. Four
additional fixture tests;205 combined regression tests pass.

Live combined lifecycle/units/tiles/details/plain attributes/counters
run:200 attempts,50.641s wall, all observed verified null-controller
outside_battle phase, all battlefield domains withheld, zero stale-data
violations. No active battle or transition in this interval; combined
active performance, actual pause/completion and next-battle recovery
remain unverified. User reported a naturally escaped enemy in a battle
that had already ended; no corresponding counter observation captured.
Do not infer a nonzero counter reading from that report.


### Pause-state transition identity regression

Live user-controlled practice captures reproduced a mid-sample pause/resume
transition that discarded the row correctly but reset the reader epoch.
Keep the last accepted identity/frame only when both lifecycle observations
verify the same controller/native identity, the core identity (including
scheduler and resource) matches the last accepted core, the frame has not
regressed, and both phases are active (playing, paused, or pause unknown).
The rejected row still has no battlefield values or battle ID. Its tentative
generation/frame is not committed; the next valid row can reuse the previous
epoch. All other failures remain conservative discontinuities; verified
completion, teardown, new preparation and outside-battle clear continuity.
This does not prove continuity over arbitrary missing observations or
process restarts. Four synthetic regressions cover mid-sample pause/resume,
frame regression, real exit and changed core.


## P6-I3 first slice: bounded connection supervision

Optional --managed wraps the existing reader without changing its acquisition
or gameplay behavior. A fresh reader and transport are constructed per attempt;
the original exact build and process checks still apply. Normal outside-battle,
preparation, pause transitions and transient frame rejection do not reconnect.
Recognized connection failures or a closed native channel discard the entire
observation, clear reader state and close owned resources before another attempt.
A new reader session never inherits old battle identities or values.

The default total budget is three connection attempts per bounded CLI run,
with one- and two-second backoff. Explicit incompatible builds, pin/protocol
mismatch or failed cleanup block further attempts. A failed cleanup may be
retried by final shutdown, not by opening another helper. Unavailable output
contains no stage or collection data. Managed rows carry connection_session_id,
connection_sequence, connection_attempt, connection_state and, when applicable,
connection_failure_reason; these do not replace reader-scoped identities.
This is a bounded polling supervisor, not an installed service or a promise
of hard real-time startup latency. Individual transport operations retain
their existing timeouts. The managed CLI still requires a hash-pinned binding
file; automatic discovery of a new process binding is NOT implemented.
The injected provider interface permits a future verified discovery source.
Synthetic tests validate restart with a supplied fresh binding, not live
restart rediscovery. No game restart, privilege escalation or MAA integration.

Run with the existing arguments plus --managed. Run regression tests:
    python -m unittest tools.game_update.test_en_connection -v


### P6-I3: narrow automatic binding resolution

The optional --managed --discover-binding --lifecycle mode requires the
existing pinned native helper and explicit emulator serial. Do not supply
--binding or --sha256 in this mode. Exact installed APK checks remain.
The resolver uses the pinned EN metadata SHA-256, verified file mapping,
and the two exact metadata string offsets for BattleController. It searches
only the known scudo primary allocator mappings for that one class signature.
No arbitrary search interface, raw memory dumps, instance enumeration, or
game input is introduced. Search work is capped at 512 MiB of selected
mapping ranges, 8 MiB chunks with boundary overlap, 32 candidate hits and
a 15-second scan deadline checked between requests. Existing native helper
timeouts still apply. The upstream scan protocol does not report partial
read coverage: uniqueness is limited to returned, structurally validated
candidates, not a proof of exhaustive process coverage. Missing, invalid
or ambiguous candidates fail closed. Verify metadata strings, class and
parent identities, static fields, singleton slot, stable structural
bindings and unchanged process identity before handing the result to the
existing guarded reader. The normal per-sample guards remain unchanged.

Discovery mode separates process/readiness retries from the three charged
connection attempts. Missing/uninitialized process or mapping may be
retried at five-second intervals for up to 45 seconds (at most nine failed
readiness attempts per outage). Cleanup must succeed before reconnecting.
Explicit compatibility or candidate ambiguity errors block rather than
repeat discovery. The elapsed limits are checked between operations, not
hard real-time deadlines, and the original bounded CLI sample count applies.
No automatic app/device restart, privilege escalation, new persistent
service, or MAA integration.

Live startup without any existing binding file succeeded on the selected
test emulator (15/15 connected, outside battle). An observer-only socket
fault-injection test independently resolved the binding twice, connected
on attempt 2 after backoff, used a new reader session, and retained no
battlefield data during disconnect. Actual game-process restart and emulator
restart recovery still require user-controlled live tests. The known
metadata path and allocator layout are intentionally version/environment
specific; do not broaden them automatically on failure.

Post-reboot permission check: a real MuMu reboot changed both boot ID and
game PID while keeping the configured ADB endpoint. The shell returned UID
2000, and Android denied process-map access. Check the existing UID 0
prerequisite before reading maps, report existing_root_unavailable as a
terminal connection error, and do not request root or restart ADB.
A managed CLI run that ends disconnected also exits nonzero. Actual
post-reboot successful discovery is pending restoration of the previously
authorized emulator environment by its owner.


### P6-I3: environment preparation and opt-in ADB transport recovery

Keep administrator-controlled emulator preparation separate from the
observer. In the local test environment the already existing, independently
tested Battle Cats ADB recovery helper restored the previously configured
debug-emulator root after the user requested preparation. Its existing
controller/watchdog guards were honored. No Battle Cats account data was
read or changed, and the observer does not import this machine-local helper.

With --managed --recover-adb, the observer checks the explicit loopback TCP
endpoint before each new connection. An already healthy transport is left
untouched. Missing transports receive at most three targeted connection
attempts; only a listing-confirmed offline matching endpoint may be
disconnected. No automatic alternative serial, global ADB restart, game
restart, or permission change. The optional flag does not repair an
unresponsive shell on an otherwise healthy transport, and missing root
continues to block with existing_root_unavailable. Recovery is bounded by
per-command timeouts and the attempt budget, not a hard real-time deadline.
The operator is responsible for selecting the correct account/device.

After a real MuMu reboot and separate environment preparation, automatic
binding discovery with no old binding file produced 30/30 observed playing
samples in the new game process, with zero stale-data violations and clean
shutdown. This validates fresh startup after a reboot, not uninterrupted
observer survival through a reboot. Active observer recovery when device
cleanup cannot be confirmed still fails closed.


### P6-I3: defer cleanup during actual device disappearance

A user-controlled complete emulator shutdown during observation exposed
a terminal cleanup failure. The old device-side directory survived reboot,
although the old helper process and ADB forward were gone. No battlefield
values were published during the outage. With --recover-adb, the supervisor
now retains the exact old transport and retries cleanup for up to 45 seconds
at bounded intervals. No new reader or helper may start until cleanup
succeeds; exhausted cleanup remains terminal. The targeted transport
preflight can run before cleanup retries, without changing permissions.

Cleanup checks the exact owned forward mapping, tolerates an already
removed or reused local port, and preserves directory identity until the
forward has been resolved. A nonzero/timeout host child exit leaves remote
exit unconfirmed; a verified changed emulator boot ID proves that the old
device-side process is gone. An unchanged or unknown boot does not prove
remote termination. Remove only the two known files in the exact owned
directory and tolerate an already absent directory. No broad deletion.
Restoration of the emulator's previously configured root remains external;
without it, root-owned cleanup can remain blocked. Cleanup and readiness
limits are checked between operations, not hard real-time deadlines.

The real game-only restart test passed in one observer session before this
patch. The full emulator shutdown exposed the above failure; the patched
deferred-cleanup path has synthetic regression coverage, but still requires
another real shutdown with separately prepared permissions on the new boot.
The known leftover directory was verified against the pinned helper digest
and removed after the explicitly configured environment was prepared;
ordinary fresh startup then passed again with no remaining resources.

The deferred-cleanup live retest entered pending cleanup correctly but reached
its original 45-second deadline before external root preparation completed.
Final cleanup succeeded, with no residual directory or forward and no stale
battlefield publication. For an explicitly extended managed restart test,
--cleanup-wait 120 allows bounded deferred cleanup for two minutes and raises
the nominal overall polling allowance to at most 180 seconds (still at most
300 samples). The default 45-second cleanup and 60-second polling allowance
remain unchanged. Individual native helper timeouts remain 90 seconds; a
helper timeout or unconfirmed cleanup is not overridden by the extended
host-side budget. External preparation is still separate.


### P6-I4: independent paused HUD accuracy and empty active-count table

The first same-frame paired screenshot after reboot was a paused OF-5
battle at logical frame76 with no deployed units or visible enemies.
Three observations before and three after the screenshot agreed on the
same battle/frame: DP12, lives3, enemy total35, progress0, deployment limit8
and empty ally/enemy memberships. The independently viewed HUD showed
DP12, lives3, progress0/35, Unit Limit8. The initial counter implementation
withheld occupied/available slots because the initialized active-count
table was empty. Empty is not malformed: after exact table/array identity,
capacity and frame/binding checks, accept zero occupied as a scoped
candidate only for an entirely empty active-count table. A missing side
in a nonempty table, null or malformed array, and changed table remain
unavailable. The same paused frame was recaptured after the fix; all six
observations now gave occupied0/available8. Screenshot bytes were identical
to the pre-fix reference. This independently supports the narrow empty
case, not arbitrary absent entries or general deployment eligibility.

Historical moving HUD comparison on RO1 level_rogue1_4-3 remains bracket
evidence: progress12/27, lives11 and available0 stable, DP13 to14 and
Stone stock7 to6 across the 656ms screenshot request. The actual image
shows DP14 and Stone card x7; endpoint agreement is not a same-frame
confirmation. Populated unit identity/tile/HP/SP accuracy still needs a
time-aligned visible reference. Membership is not proof of visibility.
No account data changes or gameplay inputs were made.

### Pre-expiry host safety lease (P6 maintenance)

The remote helper retains its existing 90-second device-side timeout. A
host-monotonic 75-second lease starts immediately before helper launch.
Checks before native requests, during/after receive, and before publication
withhold the entire sample when the lease expires, even if an optional
domain swallowed an error. Managed observation treats this as terminal:
close the owned transport and finish bounded deferred cleanup if required;
do not start another helper automatically. Unmanaged polling also stops.
This does not extend the device timeout, change permissions, or relax the
existing remote-exit proof. In particular a nonzero helper exit on the
same boot still does not establish process termination. The lease is a
best-effort early-stop guard, not a hard realtime deadline against host
suspension or blocked OS calls. Synthetic regressions verify the cutoff,
late reply rejection, no post-expiry publication, no automatic replacement,
and retained cleanup ownership. Actual live expiry/cleanup and multi-battle
endurance have not been retested; no persistent integration is enabled.

### P0 Stone registry, v2 adapter and bounded reliability follow-up

Optional Stone collection uses the exact pinned EN plain-field offsets from
the local metadata/ARM64 ELF. Generic container layouts remain candidates;
the regular collector is limited to the previously checked S3 registry.
The structural confirmation and core clock are bracketed in one bounded
request. Records require dictionary key/position agreement, valid boolean
flags, unique membership and map bounds. No trigger/lifetime or visibility
semantics are inferred. Missing environments and changed/malformed data are
unavailable, not empty. Unit and counter frames remain independently timed.

A 20-row active run yielded 18 accepted Stone domains and two binding-change
rejections, exit0. A 282-row combined run (75.7s) stopped at the host lease
with expected exit2, zero cleanup-error rows or residual helper directory /
forward. It covered a battle exit, not sustained multiple battles. Of 63
active rows, 59 unit and 63 counter domains succeeded; Stone succeeded for
24, then 39 were unmapped_read after a new Stone placement. Median full
active sample313ms; not a controlled throughput benchmark. New bounded
region-refresh mitigation rechecks the exact process identity before and
after refreshing readable ranges, only between samples after a rejected
named read, at most three times per connection with a two-second cooldown.
The original discovery scan mappings are unchanged. Invalid requests remain
rejected. Synthetic coverage passes; live allocation retest pending.

The optional v2 managed output requires an explicit account scope and
lifecycle, with candidates only. It never authenticates the account itself.
The existing v1 output remains default. See EN_OBSERVATION_V2.md. No MAA
change, game input, privilege change, persistent helper or deployment.
Unexpected same-boot termination proof, multi-battle endurance and actual
Stone allocation retest remain pending; publisher compatibility/account risk
has not been cleared.
