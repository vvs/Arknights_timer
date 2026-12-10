"""Bounded latest-sample experiment for a deliberately synthetic protocol.

No game input, process access, device discovery or production adapter.
Producer time is diagnostic only; receipt age is not capture age.
"""
from dataclasses import dataclass
import socket
import struct
import threading
import time

HEADER = struct.Struct("!4sQQ")
MAGIC = b"LAB1"
SIZE = 4911
PAYLOAD = bytes(i % 256 for i in range(SIZE - HEADER.size))


@dataclass(frozen=True)
class Sample:
    sequence: int
    producer_ns: int
    received_ns: int


def frame(sequence, producer_ns):
    return HEADER.pack(MAGIC, sequence, producer_ns) + PAYLOAD


class Latest:
    """One bounded slot for one test connection; cannot be reopened."""
    def __init__(self):
        self._lock = threading.Lock()
        self._sample = None
        self._closed = False

    def publish(self, sample):
        with self._lock:
            if self._closed:
                raise ValueError("closed session")
            if self._sample is not None and (
                sample.sequence <= self._sample.sequence
                or sample.producer_ns < self._sample.producer_ns
            ):
                self._sample = None
                self._closed = True
                raise ValueError("sequence or source clock regression")
            self._sample = sample

    def latest_received(self, max_age_ns, *, now_ns=None):
        """Receipt age only, never a statement about source capture age."""
        if type(max_age_ns) is not int or max_age_ns < 0:
            raise ValueError("invalid age")
        with self._lock:
            s = self._sample
            now = time.perf_counter_ns() if now_ns is None else now_ns
            if s is not None and 0 <= now - s.received_ns <= max_age_ns:
                return s
            return None

    def close(self):
        with self._lock:
            self._closed = True
            self._sample = None


def _receive(sock, deadline):
    data = bytearray()
    while len(data) < SIZE:
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            raise TimeoutError("frame deadline")
        sock.settimeout(remaining)
        part = sock.recv(SIZE - len(data))
        if not part:
            if data:
                raise EOFError("truncated test frame")
            return None
        if time.perf_counter() > deadline:
            raise TimeoutError("frame deadline")
        data.extend(part)
    return bytes(data)


def consume(sock, slot, *, timeout_s=0.1, on_sample=None):
    """Own a connected test socket and invalidate on EOF or any failure.

    The caller creates a new slot for each new test connection. Callback
    is optional benchmark instrumentation; it must not block.
    """
    try:
        with sock:
            if not 0 < timeout_s <= 5:
                raise ValueError("invalid timeout")
            previous = 0
            while True:
                data = _receive(sock, time.perf_counter() + timeout_s)
                if data is None:
                    return
                magic, seq, stamp = HEADER.unpack_from(data)
                if magic != MAGIC or data[HEADER.size:] != PAYLOAD:
                    raise ValueError("not a synthetic lab frame")
                if seq != previous + 1:
                    raise ValueError("missing or duplicate test frame")
                previous = seq
                sample = Sample(seq, stamp, time.perf_counter_ns())
                slot.publish(sample)
                if on_sample is not None:
                    on_sample(sample)
    finally:
        slot.close()
