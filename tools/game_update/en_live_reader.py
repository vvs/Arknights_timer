"""Bounded read-only EN37.7.41 clock/total-enemy observation, no game actions.

Requires a previously verified process-specific binding; no heap discovery,
helper installation, privilege changes, protected-counter decoding or writes.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shlex
import struct
import subprocess
import time
import uuid

PACKAGE = "com.YoStarEN.Arknights"
VERSION = "37.7.41"
VERSION_CODE = 2000194
APK_HASHES = {
    "base.apk": "7725c2dc5ff92bb3fa2408e2f4ac7e2703605ce1fba4b5dabc35876ce55fcc21",
    "split_config.arm64_v8a.apk": "6ca5f492c27a5f0ab8ecef517e8b79cbbb3c184ff6c8a97976396c7540e34ebc",
}
META_HASH = "3fd3cfbe2a0e31b6af567dad043c3147807b2248ca9287e937aa4a8d436512db"


class Unavailable(RuntimeError):
    pass


def require(ok, reason):
    if not ok:
        raise Unavailable(reason)


def monotonic_ms():
    return time.monotonic_ns() // 1_000_000


def load_binding(path, digest):
    raw = Path(path).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, "binding_digest_mismatch")
    b = json.loads(raw)
    require(b["package"] == PACKAGE and b["local_metadata_sha256"] == META_HASH
            and b["class_name"] == "Torappu.Battle.BattleController", "binding_source_mismatch")
    return b


class AdbReadOnly:
    def __init__(self, adb, serial):
        self.command = [str(adb), "-s", serial]
        self.pid = None
        self.regions = []

    def run(self, *args, timeout=10):
        p = subprocess.run(self.command + list(args), capture_output=True, timeout=timeout)
        require(p.returncode == 0, "adb_failed")
        return p.stdout

    def text(self, *args, **kw):
        return self.run(*args, **kw).decode("utf-8", "strict")

    def verify_build(self):
        info = self.text("shell", "dumpsys", "package", PACKAGE)
        require(re.search(r"^\s*versionName=37\.7\.41\s*$", info, re.M)
                and re.search(r"^\s*versionCode=2000194\b", info, re.M)
                and re.search(r"^\s*primaryCpuAbi=arm64-v8a\s*$", info, re.M),
                "build_mismatch")
        files = {}
        for line in self.text("shell", "pm", "path", PACKAGE).splitlines():
            if line.startswith("package:"):
                p = line[8:]
                name = p.rsplit("/", 1)[-1]
                if name in APK_HASHES:
                    require(name not in files, "ambiguous_apk")
                    files[name] = p
        require(files.keys() == APK_HASHES.keys(), "missing_apk")
        for name, p in files.items():
            digest = self.text("shell", "sha256sum " + shlex.quote(p), timeout=30).split()[0]
            require(digest == APK_HASHES[name], "apk_digest_mismatch")

    def identity(self):
        # Query PID, start ticks and boot ID in one read-only shell round trip.
        lines = self.text("shell", f'p=$(pidof {PACKAGE}) && [ -n "$p" ] && '
                          'printf "%s\n" "$p" && cat "/proc/$p/stat" '
                          '&& cat /proc/sys/kernel/random/boot_id').splitlines()
        require(len(lines) == 3 and lines[0].isdecimal(), "process_unavailable")
        pid, stat, boot = lines
        require(stat.startswith(pid + " ("), "process_identity_changed")
        ticks = int(stat.rsplit(")", 1)[1].split()[19])
        return {"pid": int(pid), "start_ticks": ticks, "boot_id": boot}

    def bind(self, expected):
        self.verify_build()
        require(self.identity() == expected, "process_identity_changed")
        self.pid = expected["pid"]
        self.regions = []
        for line in self.text("shell", "cat", f"/proc/{self.pid}/maps").splitlines():
            p = line.split(maxsplit=5)
            if len(p) >= 5 and p[1].startswith("r"):
                start, end = (int(x, 16) for x in p[0].split("-"))
                self.regions.append((start, end))

    def read_many(self, requests):
        require(0 < len(requests) <= 64, "read_count_limit")
        commands = []
        for addr, size in requests:
            require(type(addr) is int and type(size) is int and 0 < size <= 192
                    and any(a <= addr and addr + size <= z for a, z in self.regions),
                    "unmapped_read")
            commands.append(f"dd if=/proc/{self.pid}/mem bs=1 skip={addr} count={size} 2>/dev/null")
        raw = self.run("exec-out", " && ".join(commands))
        require(len(raw) == sum(n for _, n in requests), "short_read")
        result = []
        pos = 0
        for _, n in requests:
            result.append(raw[pos:pos+n])
            pos += n
        return result

    def read(self, addr, size):
        return self.read_many([(addr, size)])[0]

    def ptr(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def class_identity(self, klass):
        name, ns = struct.unpack("<QQ", self.read(klass + 16, 16))
        return tuple(self.read(p, 96).split(b"\0", 1)[0].decode("ascii") for p in (name, ns))


def decode_clock(frame_raw, fp_raw, float_raw, delta_raw):
    frame = struct.unpack("<I", frame_raw)[0]
    fp = struct.unpack("<q", fp_raw)[0] / 2**32
    sec = struct.unpack("<f", float_raw)[0]
    delta = struct.unpack("<q", delta_raw)[0] / 2**32
    require(all(math.isfinite(x) for x in (fp, sec, delta))
            and 0 <= sec <= 864000 and 0 < delta <= 1
            and abs(fp - sec) <= .1, "clock_invalid")
    return frame, fp, sec, delta


class Reader:
    def __init__(self, io, binding, clock=monotonic_ms):
        self.io, self.b, self.clock = io, binding, clock
        self.klass = int(binding["class_address"], 16)
        self.sf = int(binding["static_fields_address"], 16)
        self.signature = struct.pack("<QQ", *(int(x, 16) for x in binding["metadata_name_pointers"]))
        self.session = uuid.uuid4().hex
        self.sequence = 0
        self.generation = 0
        self.previous = None
        self.scheduler_binding = None
        self.io.bind(binding["process"])
        require(self.io.class_identity(self.klass) == ("BattleController", "Torappu.Battle"),
                "class_identity_mismatch")
        self.parent = self.io.ptr(self.klass + 0x58)
        require(self.io.class_identity(self.parent) == ("SingletonMonoBehaviour`1", "Torappu"),
                "parent_identity_mismatch")
        self.slot = self.io.ptr(self.parent + 0xb8)

    def sample(self):
        self.sequence += 1
        started = self.clock()
        try:
            row = self._sample(started)
        except (Unavailable, OSError, ValueError, UnicodeError, struct.error,
                subprocess.SubprocessError, IndexError) as exc:
            self.previous = None
            self.scheduler_binding = None
            reason = str(exc) if isinstance(exc, Unavailable) else "transport_or_decode_failure"
            return {"version": 1, "source": "en37.7.41-readonly-experimental",
                    "reader_session_id": self.session,
                    "sequence": self.sequence, "captured_ms": self.clock(),
                    "battle_id": None, "status": "unavailable", "reason": reason,
                    "stage": {}, "collections": {}}
        return row

    def _sample(self, started):
        io = self.io
        require(io.identity() == self.b["process"], "process_identity_changed")
        obj = io.ptr(self.slot)
        require(obj != 0, "no_active_battle")
        sched = io.ptr(obj + 0x30)
        if self.scheduler_binding is None or self.scheduler_binding[:2] != (obj, sched):
            sklass = io.ptr(sched)
            require(io.class_identity(sklass) == ("Scheduler", "Torappu.Battle"),
                    "scheduler_identity_mismatch")
            self.scheduler_binding = (obj, sched, sklass, io.read(sklass+16,16))
        _, _, sklass, scheduler_signature = self.scheduler_binding
        guards = [(self.klass+16,16), (self.klass+0xb8,8), (self.klass+0x58,8),
                  (self.parent+0xb8,8), (self.slot,8), (obj,8), (obj+0x10,8),
                  (obj+0x30,8), (obj+0x214,4), (sched+0x130,8),
                  (sched,8), (sklass+16,16)]
        fields = [(self.sf+0x14,4), (self.sf+0x18,8), (self.sf+0x28,4),
                  (self.sf+0x48,8), (sched+0x128,4), (self.sf+0x14,4)]
        sampled = self.clock()
        blocks = io.read_many(guards + fields + guards)
        n = len(guards)
        before, data, after = blocks[:n], blocks[n:n+len(fields)], blocks[n+len(fields):]
        require(before == after, "binding_changed")
        q = lambda i: struct.unpack("<Q", before[i])[0]
        require(before[0] == self.signature and q(1) == self.sf and q(2) == self.parent
                and q(3) == self.slot and q(4) == obj and q(5) == self.klass
                and q(6) != 0 and q(7) == sched and q(9) == obj
                and q(10) == sklass and before[11] == scheduler_signature
                and struct.unpack("<i", before[8])[0] == 2, "not_verified_playing")
        require(data[0] == data[-1], "frame_changed_during_read")
        frame, fp, sec, delta = decode_clock(*data[:4])
        total = struct.unpack("<i", data[4])[0]
        require(0 <= total <= 10000, "total_invalid")
        require(io.identity() == self.b["process"], "process_identity_changed")
        captured = self.clock()
        require(captured >= sampled >= started, "clock_regressed")
        require(captured - sampled <= 250, "sample_expired")
        key = (obj, q(6), sched)
        if self.previous is None or self.previous[0] != key or frame < self.previous[1]:
            self.generation += 1
        self.previous = (key, frame)
        # Timestamp conservatively at read start; no cross-process clock inference.
        def current(v):
            return {"state": "current", "value": v, "sampled_ms": sampled}
        return {"version": 1, "source": "en37.7.41-readonly-experimental",
                "reader_session_id": self.session,
                "sequence": self.sequence, "captured_ms": captured,
                "battle_id": f"{self.session}-{self.generation}", "status": "observed",
                "battle_identity_scope": "reader_local_epoch",
                "sample_duration_ms": captured-started,
                "observation_age_bound_ms": captured-sampled,
                "stage": {"fixed_frame": current(frame), "game_time_s": current(fp),
                          "total_enemies": current(total)},
                "collections": {},
                "clock_diagnostics": {"float_seconds": sec, "delta_seconds": delta}}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--adb", required=True)
    p.add_argument("--serial", required=True)
    p.add_argument("--binding", required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--samples", type=int, default=10)
    p.add_argument("--hz", type=float, default=5)
    a = p.parse_args()
    try:
        require(1 <= a.samples <= 300 and math.isfinite(a.hz) and 1 <= a.hz <= 10,
                "bounded_polling_required")
        reader = Reader(AdbReadOnly(a.adb, a.serial), load_binding(a.binding, a.sha256))
    except (Unavailable, OSError, ValueError, UnicodeError, struct.error,
            subprocess.SubprocessError, IndexError, KeyError, TypeError) as exc:
        reason = str(exc) if isinstance(exc, Unavailable) else "startup_validation_failed"
        print(json.dumps({"version": 1, "source": "en37.7.41-readonly-experimental",
                          "status": "unavailable", "reason": reason, "battle_id": None,
                          "stage": {}, "collections": {}}), flush=True)
        return 2
    for i in range(a.samples):
        start = time.monotonic()
        print(json.dumps(reader.sample(), allow_nan=False, separators=(",", ":")), flush=True)
        if i+1 < a.samples:
            time.sleep(max(0, 1/a.hz - (time.monotonic()-start)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
