"""Clock-bound arithmetic for isolated synthetic transport experiments.

Bounds are conditional on causal send/receive timestamps and an explicit
relative clock-rate bound; neither symmetric network delay nor equal clock
epochs is assumed. Not wired to any live observation source.
"""
from dataclasses import dataclass

PPM = 1_000_000


def _integer(value):
    return type(value) is int and value >= 0


def _widen(delta, ppm):
    return (abs(delta) * ppm + PPM - 1) // PPM


@dataclass(frozen=True)
class Probe:
    host_send_ns: int
    source_recv_ns: int
    source_send_ns: int
    host_recv_ns: int

    def __post_init__(self):
        if not all(_integer(v) for v in (self.host_send_ns, self.source_recv_ns,
                                         self.source_send_ns, self.host_recv_ns)):
            raise ValueError("invalid timestamps")
        if self.host_send_ns > self.host_recv_ns or self.source_recv_ns > self.source_send_ns:
            raise ValueError("clock regressed")

    def interval(self, source_ns, drift_ppm):
        """Conditional bounds on host minus source offset at source_ns."""
        lo = self.host_send_ns - self.source_recv_ns
        hi = self.host_recv_ns - self.source_send_ns
        lo -= _widen(source_ns - self.source_recv_ns, drift_ppm)
        hi += _widen(source_ns - self.source_send_ns, drift_ppm)
        if lo > hi:
            raise ValueError("inconsistent clock probe")
        return lo, hi


def offset_interval(probes, source_ns, host_now_ns, *, drift_ppm, max_age_ns):
    """Intersect recent same-epoch probe bounds, or reject.

    Caller must independently pin both clock epochs and justify the drift
    bound. max_age_ns bounds elapsed time since host receipt and distance
    from source probe timestamps. Never extrapolate across epoch changes.
    """
    if not all(_integer(v) for v in (source_ns, host_now_ns, drift_ppm, max_age_ns)):
        raise ValueError("invalid clock query")
    if drift_ppm > 100_000 or max_age_ns == 0:
        raise ValueError("invalid bound")
    bounds = []
    for p in probes:
        if not isinstance(p, Probe):
            raise ValueError("invalid probe")
        if host_now_ns < p.host_recv_ns:
            raise ValueError("host clock regressed")
        if host_now_ns - p.host_recv_ns > max_age_ns:
            continue
        if max(abs(source_ns-p.source_recv_ns), abs(source_ns-p.source_send_ns)) > max_age_ns:
            continue
        bounds.append(p.interval(source_ns, drift_ppm))
    if not bounds:
        raise ValueError("no recent clock probes")
    lo, hi = max(b[0] for b in bounds), min(b[1] for b in bounds)
    if lo > hi:
        raise ValueError("inconsistent clock bounds")
    return lo, hi


def age_interval(probes, source_ns, host_now_ns, *, drift_ppm, max_age_ns):
    """Conditional event age interval; future-only intervals are rejected."""
    lo, hi = offset_interval(probes, source_ns, host_now_ns,
                             drift_ppm=drift_ppm, max_age_ns=max_age_ns)
    youngest, oldest = host_now_ns-source_ns-hi, host_now_ns-source_ns-lo
    if oldest < 0:
        raise ValueError("event necessarily in future")
    return youngest, oldest
