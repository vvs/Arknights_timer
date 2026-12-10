# Standalone synthetic transport lab

This intentionally separate experiment accepts only fixed synthetic test
frames, not game observations. It uses a one-slot immutable mailbox with
receipt-age expiration, a whole-frame read deadline, sequence and producer
clock checks, and terminal invalidation on EOF/error. Each new connection
requires a new mailbox. No actual MAA or game reader integration.

Run from repository root:
`python -m unittest tools.transport_lab.test_stream_lab`

The producer timestamp is in its own clock domain. Host receipt age is
not acquisition age; do not infer source freshness or one-way latency
without a conservative clock mapping. Test callback costs are not part
of the transport contract. Reconnect supervision and device process
cleanup are outside this module.

## Android streaming experiment

The included Java publisher generates only deterministic synthetic bytes and
its own elapsed-realtime timestamps. It opens one uniquely named abstract
socket, sends a bounded number of fixed-size frames, and exits. The Python
runner compiles that fixture using the existing Android SDK and Java tools,
creates a temporary device directory and one owned ADB reverse mapping per
case, and cleans them up. It never installs an app, inspects another process
or accesses game data.

Run from repository root with explicit local tool paths and the intended
test device serial:

```powershell
python -m tools.transport_lab.bench_android --adb <adb.exe> --serial <test-device> --sdk <Android-Sdk> --javac <javac.exe>
```

The runner uses SDK platform 28 and build-tools 28.0.2 (D8). It tests
30/60/120 Hz, clean EOF, a deliberate producer stall, truncation, and a
fresh explicitly created connection. Its whole-frame receive deadline is
100 ms. Timing uses perf_counter_ns (Windows QPC), not the coarse Windows
GetTickCount64 monotonic clock of the tested Python build. Query timings
are for the immutable metadata slot, not for copying a complete real
observation. Source-clock timestamps are not mapped to host time, so
arrival intervals do not establish end-to-end acquisition freshness.
A previously returned immutable record is not revoked; consumers must
query the slot again and respect its receipt-age limit.

This is not an unattended daemon. Session replacement is driven by the
benchmark, not automatic production reconnection. No forced device loss,
multi-hour endurance or independent account authentication is established.

## Independent clock experiment

ClockEcho is a bounded test-only program answering 600 numbered probes
with its own elapsed-realtime receive/send timestamps. ClockLab estimates
a conditional offset interval from the four causal timestamps; it does
not assume symmetric delays. A caller must justify a relative rate bound
and pin both clock epochs. Recent intervals are intersected, and stale
or contradictory bounds are rejected. The result is a range, not a
guaranteed exact timestamp or an independently certified clock mapping.

The Dec 10 isolated experiment used a 1000 ppm assumed drift bound, a
250 ms probe age limit and a rolling window of 20 probes. Three separate
sessions completed successfully. These short tests neither establish that
rate bound for all conditions nor calibrate any existing game source or
continuous publisher session. No live reader or MAA integration uses
this module.

## Bounded endurance and interruption trial

Add `--endurance` to the same benchmark invocation. This selects a
60-second, 120 Hz standalone stream and three fault/replacement pairs:
deliberate nonzero producer exit (17, without normal socket shutdown),
producer silence, and truncated frame. Every replacement uses its own
test socket and fresh mailbox; no previous session may regain validity.
The trial checks exact synthetic frame counts, ordering, terminal
invalidation and owned cleanup. A 100 ms whole-frame deadline remains
unchanged. The Java fixture is bounded to at most 60 seconds of samples.

The measured replacement gap starts at receiver termination and ends
at the first complete frame of the subsequent test connection; it
includes fixture teardown and startup. This is controlled benchmark
recovery, not a production reconnect supervisor. The host CPU metric
is process CPU time divided by measured receiving/polling wall time
(one logical core = 100%); it excludes ADB and Android CPU and does
not measure their memory consumption. Benchmark diagnostic arrays are
bounded by the experiment duration, unlike the single-slot mailbox.
No device-wide disconnection or game process is used.
