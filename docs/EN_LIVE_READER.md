# EN live reader — first bounded acquisition slice

**Status:** experimental, observation-only, tested on the user's existing
MuMu Global Android 37.7.41 ARM64 process. No game input, memory writes,
persistent helper installation, privilege changes, protected-counter decoding, or MAA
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
A local observation epoch changes on root change, frame regression or a
failed sample; it is not an authoritative game battle identifier. The generated reader_session_id distinguishes invocations.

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
full scene lifecycle, moving-battle acceptance, metadata externalization and
entity support remain open. No claim of publisher approval or full EN support.
