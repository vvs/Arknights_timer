"""Bounded read-only EN37.7.41 clock/total-enemy observation, no game actions.

Requires a previously verified process-specific binding; no heap discovery,
game-memory writes, privilege changes or integrity modifications.
Optional native transport temporarily deploys a hash-pinned upstream helper.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shlex
import struct
import socket
import subprocess
import sys
import time
import uuid

from tools.game_update.en_observation_profile import (
    PROFILE, PROFILE_DIGEST, OFFSET, valid_resource, load_stage_index,
)
from tools.game_update.en_lifecycle import observe as observe_lifecycle, LifecycleError

PACKAGE = PROFILE["package"]
VERSION = PROFILE["version"]
VERSION_CODE = PROFILE["version_code"]
APK_HASHES = PROFILE["apk_hashes"]
META_HASH = PROFILE["metadata_sha256"]


from tools.game_update.en_connection import Unavailable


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
    transport = "adb-dd"

    def __init__(self, adb, serial):
        self.command = [str(adb), "-s", serial]
        self.pid = None
        self.regions = []
        self.bound_identity = None
        self.region_refresh_pending = False
        self.region_refresh_attempts = 0
        self.region_refresh_last = None
        self.region_clock = time.monotonic

    def run(self, *args, timeout=10):
        p = subprocess.run(self.command + list(args), capture_output=True, timeout=timeout)
        require(p.returncode == 0, "adb_failed")
        return p.stdout

    def text(self, *args, **kw):
        return self.run(*args, **kw).decode("utf-8", "strict")

    def verify_build(self):
        info = self.text("shell", "dumpsys", "package", PACKAGE)
        require(re.search(r"^\s*versionName=" + re.escape(VERSION) + r"\s*$", info, re.M)
                and re.search(r"^\s*versionCode=" + str(VERSION_CODE) + r"\b", info, re.M)
                and re.search(r"^\s*primaryCpuAbi=" + re.escape(PROFILE["abi"]) + r"\s*$", info, re.M),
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
        lines = self.text("shell", f'p=$(pidof {PACKAGE}); '
                          'if [ -z "$p" ]; then echo process_unavailable; else '
                          'printf "%s\n" "$p" && cat "/proc/$p/stat" '
                          '&& cat /proc/sys/kernel/random/boot_id; fi').splitlines()
        require(len(lines) == 3 and lines[0].isdecimal(), "process_unavailable")
        pid, stat, boot = lines
        require(stat.startswith(pid + " ("), "process_identity_changed")
        ticks = int(stat.rsplit(")", 1)[1].split()[19])
        return {"pid": int(pid), "start_ticks": ticks, "boot_id": boot}

    def bind(self, expected):
        self.verify_build()
        require(self.identity() == expected, "process_identity_changed")
        self.pid = expected["pid"]
        from tools.game_update.en_binding import parse_maps
        self.mapping_rows = parse_maps(self.text("shell", "cat", f"/proc/{self.pid}/maps").splitlines())
        require(self.identity() == expected, "process_identity_changed")
        self.regions = [(s,e) for s,e,mode,_,_ in self.mapping_rows if mode.startswith("r")]
        self.bound_identity = dict(expected)
        self.region_refresh_pending = False
        self.region_refresh_attempts = 0
        self.region_refresh_last = None

    def _validate_read_region(self, addr, size):
        require(type(addr) is int and addr > 0 and type(size) is int
                and 0 < size <= 192, "invalid_read_request")
        if not any(a <= addr and addr + size <= z for a, z in self.regions):
            self.region_refresh_pending = True
            raise Unavailable("unmapped_read")

    def refresh_regions_if_requested(self):
        # Refresh only between samples after a rejected named request.
        # Binding discovery retains its original mapping_rows and scan scope.
        if not self.region_refresh_pending or self.region_refresh_attempts >= 3:
            return False
        now = self.region_clock()
        if self.region_refresh_last is not None and now - self.region_refresh_last < 2:
            return False
        require(self.bound_identity is not None and self.identity() == self.bound_identity,
                "process_identity_changed")
        self.region_refresh_pending = False
        self.region_refresh_attempts += 1
        self.region_refresh_last = now
        from tools.game_update.en_binding import parse_maps
        rows = parse_maps(self.text("shell", "cat", f"/proc/{self.pid}/maps").splitlines())
        require(self.identity() == self.bound_identity, "process_identity_changed")
        regions = [(s,e) for s,e,mode,_,_ in rows if mode.startswith("r")]
        require(bool(regions), "readable_mapping_unavailable")
        self.regions = regions
        return True

    def read_many(self, requests):
        require(0 < len(requests) <= 64, "read_count_limit")
        commands = []
        for addr, size in requests:
            self._validate_read_region(addr, size)
            commands.append(f"dd if=/proc/{self.pid}/mem bs=1 skip={addr} count={size} 2>/dev/null")
        raw = self.run("exec-out", " && ".join(commands))
        require(len(raw) == sum(n for _, n in requests), "short_read")
        result = []
        pos = 0
        for _, n in requests:
            result.append(raw[pos:pos+n])
            pos += n
        return result

    def close(self):
        pass

    def read(self, addr, size):
        return self.read_many([(addr, size)])[0]

    def ptr(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def class_identity(self, klass):
        name, ns = struct.unpack("<QQ", self.read(klass + OFFSET["class_identity"], 16))
        return tuple(self.read(p, 96).split(b"\0", 1)[0].decode("ascii") for p in (name, ns))


class MemsrvReadOnly(AdbReadOnly):
    """Reuse the upstream native binary in a bounded single-client session.

    No native service discovery, root restart, generic scan API or persistent
    Android TCP listener. The host still validates the same observation fields.
    """
    transport = "memsrv-v5"
    max_batch = 512  # bounded well below upstream MAX_REQ=8192
    batch_discovery = True
    # Stop before the existing 90-second remote timeout; never extend it.
    HOST_LEASE_SECONDS = 75

    def __init__(self, adb, serial, binary, digest):
        super().__init__(adb, serial)
        self.binary = Path(binary)
        self.digest = digest
        self.directory = None
        self.port = None
        self.child = None
        self.sock = None
        self.owner_boot = None
        self.remote_exit_pending = False
        self.lease_started = None
        self.lease_clock = time.monotonic

    def _check_lease(self):
        if self.lease_started is not None:
            require(self.lease_clock() - self.lease_started < self.HOST_LEASE_SECONDS,
                    "native_lease_expiring")

    def bind(self, expected):
        # Check the existing permission prerequisite before accessing maps.
        # A reboot may leave ADB in unprivileged shell mode.
        require(self.text("shell", "id -u").strip() == "0",
                "existing_root_unavailable")
        super().bind(expected)
        raw = self.binary.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == self.digest,
                "helper_digest_mismatch")
        require(raw[:6] == b"\x7fELF\x02\x01" and len(raw) >= 20
                and int.from_bytes(raw[18:20], "little") in (62, 183),
                "helper_abi_mismatch")
        d = self.text("shell", "mktemp -d /data/local/tmp/ak-observe-XXXXXXXX").strip()
        require(re.fullmatch(r"/data/local/tmp/ak-observe-[A-Za-z0-9]{8}", d),
                "invalid_temporary_directory")
        self.directory = d
        self.owner_boot = expected["boot_id"]
        remote, path = d + "/memsrv", d + "/channel"
        self.run("push", str(self.binary), remote, timeout=30)
        require(self.text("shell", "sha256sum " + remote).split()[0] == self.digest,
                "remote_helper_digest_mismatch")
        self.run("shell", "chmod", "700", remote)
        require(self.identity() == expected, "process_identity_changed")
        # A single connection only. A device-side time limit also bounds
        # orphan lifetime if the host unexpectedly disappears.
        command = f"exec toybox timeout 90 toybox nc -U -l -s {path} {remote} {self.pid}"
        self.lease_started = self.lease_clock()
        self.child = subprocess.Popen(self.command + ["shell", "-T", command],
                                      stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.remote_exit_pending = True
        for _ in range(40):
            self._check_lease()
            require(self.child.poll() is None, "native_helper_exited")
            if self.text("shell", "test -S " + path + " && echo ready || echo pending").strip() == "ready":
                break
            time.sleep(.05)
        else:
            raise Unavailable("native_socket_not_ready")
        port = self.text("forward", "tcp:0", "localfilesystem:" + path).strip()
        require(port.isdecimal() and 0 < int(port) < 65536, "invalid_forward_port")
        self.port = port
        self.sock = socket.create_connection(("127.0.0.1", int(port)), timeout=3)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        require(self._exact(8) == b"AKMSRV5\n", "native_protocol_mismatch")

    def class_identity(self, klass):
        name, ns = struct.unpack("<QQ", self.read(klass + OFFSET["class_identity"], 16))
        return tuple(raw.split(b"\0",1)[0].decode("ascii")
                     for raw in self.read_many([(name,96),(ns,96)]))

    def metadata_digest(self):
        from tools.game_update.en_binding import METADATA_PATH
        return self.text("shell", "sha256sum "+shlex.quote(METADATA_PATH),
                         timeout=30).split()[0]

    def find_controller_signature(self, addr, size, signature):
        """Fixed metadata signature only; return hit addresses, never memory bytes."""
        self._check_lease()
        from tools.game_update.en_binding import metadata_signature, CHUNK, MAX_HITS
        require(signature==metadata_signature(self.mapping_rows)
                and 0<size<=CHUNK+15
                and any(s<=addr and addr+size<=e and mode=="rw-p"
                        and path=="[anon:scudo:primary]"
                        for s,e,mode,_,path in self.mapping_rows),
                "binding_scan_scope_invalid")
        require(self.sock is not None,"native_channel_closed")
        try:
            self.sock.sendall(struct.pack("<QQQII",0xffffffffffffffff,addr,size,1,16)+signature)
            count=struct.unpack("<q",self._exact(8))[0]
            require(0<=count<=MAX_HITS,"binding_candidate_limit")
            return struct.unpack("<"+"Q"*count,self._exact(count*8))
        except (Unavailable,OSError,struct.error):
            self.sock.close()
            self.sock=None
            raise

    def _exact(self, size):
        out = bytearray()
        while len(out) < size:
            self._check_lease()
            data = self.sock.recv(size - len(out))
            require(bool(data), "native_eof")
            out.extend(data)
        self._check_lease()
        return bytes(out)

    def read_many(self, requests):
        self._check_lease()
        require(0 < len(requests) <= self.max_batch, "read_count_limit")
        for addr, size in requests:
            self._validate_read_region(addr, size)
        require(self.sock is not None, "native_channel_closed")
        try:
            self.sock.sendall(struct.pack("<QQ", 0xfffffffffffffffe, len(requests))
                              + b"".join(struct.pack("<QQ", *r) for r in requests))
            count = struct.unpack("<Q", self._exact(8))[0]
            require(count == len(requests), "native_count_mismatch")
            sizes = struct.unpack("<" + "q"*count, self._exact(8*count))
            require(sizes == tuple(size for _, size in requests), "short_native_read")
            raw = self._exact(sum(sizes))
            result = []
            offset = 0
            for size in sizes:
                result.append(raw[offset:offset+size])
                offset += size
            return result
        except (Unavailable, OSError, struct.error):
            self.sock.close()
            self.sock = None
            raise

    def close(self):
        errors = []
        if self.sock is not None:
            try:
                self.sock.sendall(struct.pack("<Q", 0))
            except OSError:
                pass
            finally:
                self.sock.close()
                self.sock = None
        if self.port is not None:
            try:
                # ADB may already have removed the forward at device loss.
                # Never remove a reused port belonging to another session.
                expected = [self.command[2], "tcp:" + self.port,
                            "localfilesystem:" + self.directory + "/channel"]
                listing = self.text("forward", "--list").splitlines()
                if any(line.split() == expected for line in listing):
                    self.run("forward", "--remove", "tcp:" + self.port)
                self.port = None
            except (Unavailable, OSError, subprocess.SubprocessError):
                errors.append("forward_cleanup_failed")
        if self.child is not None:
            try:
                if self.child.wait(timeout=3) == 0:
                    self.remote_exit_pending = False
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=3)
            self.child = None
        if self.remote_exit_pending:
            try:
                boot = self.text("shell", "cat", "/proc/sys/kernel/random/boot_id").strip()
                if (self.owner_boot and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", boot)
                        and boot != self.owner_boot):
                    # An actual reboot proves the old device process is gone.
                    self.remote_exit_pending = False
            except (Unavailable, OSError, subprocess.SubprocessError):
                pass
            if self.remote_exit_pending:
                errors.append("remote_exit_unconfirmed")
        if self.directory is not None and not self.remote_exit_pending and self.port is None:
            try:
                # Only this instance's exact directory; tolerate already absent files.
                path = self.directory
                state = self.text("shell", "if [ ! -e " + path +
                                  " ]; then echo absent; else echo present; fi").strip()
                require(state in ("present", "absent"), "cleanup_path_unknown")
                if state == "present":
                    self.run("shell", "rm", "-f", path + "/memsrv", path + "/channel")
                    self.run("shell", "rmdir", path)
                self.directory = None
            except (Unavailable, OSError, subprocess.SubprocessError):
                errors.append("temporary_helper_cleanup_failed")
        require(not errors, ",".join(errors))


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
    def __init__(self, io, binding, clock=monotonic_ms, stage_index=None, units=False, unit_tiles=False, unit_details=False,
                 unit_attributes=False, cached_stats=False, counters=False, lifecycle=False, stones=False):
        automatic = binding is None
        if automatic:
            from tools.game_update.en_binding import discover
            expected=io.identity()
            io.bind(expected)
            binding=discover(io,expected)
        self.io, self.b, self.clock = io, binding, clock
        self.stage_index = stage_index
        self.units = units
        self.unit_tiles = unit_tiles
        self.unit_details = unit_details
        self.unit_attributes = unit_attributes
        self.cached_stats = cached_stats
        self.counters = counters
        self.lifecycle = lifecycle
        self.stones = stones
        self.klass = int(binding["class_address"], 16)
        self.sf = int(binding["static_fields_address"], 16)
        self.signature = struct.pack("<QQ", *(int(x, 16) for x in binding["metadata_name_pointers"]))
        self.session = uuid.uuid4().hex
        self.sequence = 0
        self.generation = 0
        self.previous = None
        self.scheduler_binding = None
        if not automatic:
            self.io.bind(binding["process"])
        require(self.io.class_identity(self.klass) == ("BattleController", "Torappu.Battle"),
                "class_identity_mismatch")
        self.parent = self.io.ptr(self.klass + OFFSET["class_parent"])
        require(self.io.class_identity(self.parent) == ("SingletonMonoBehaviour`1", "Torappu"),
                "parent_identity_mismatch")
        self.slot = self.io.ptr(self.parent + OFFSET["class_static"])

    def sample(self):
        self.sequence += 1
        started = self.clock()
        lifecycle_observation = None
        prior = self.previous
        prior_generation = self.generation
        preserve_epoch = False
        try:
            check_lease = getattr(self.io, "_check_lease", None)
            if check_lease is not None:
                check_lease()
            refresh = getattr(self.io, "refresh_regions_if_requested", None)
            if refresh is not None:
                refresh()
            if self.lifecycle:
                lifecycle_key,lifecycle_observation = observe_lifecycle(self)
                require(lifecycle_observation["phase"] in ("playing","paused","playing_pause_unknown"),
                        "lifecycle_not_playing")
            row = self._sample(started)
            if self.lifecycle:
                final_key,final_lifecycle = observe_lifecycle(self)
                phase_before=lifecycle_observation["phase"]
                lifecycle_observation=final_lifecycle
                same_controller = (final_key == lifecycle_key
                                   and self.previous is not None
                                   and self.previous[0][:2] == lifecycle_key)
                # Withhold the torn sample, but keep the last accepted epoch
                # only for a verified pause-state transition on the same core.
                # Never advance committed frame/identity from a rejected row.
                preserve_epoch = (same_controller and prior is not None
                                  and self.previous[0] == prior[0]
                                  and self.previous[1] >= prior[1]
                                  and self.generation == prior_generation
                                  and final_lifecycle["phase"] in
                                  ("playing", "paused", "playing_pause_unknown")
                                  and final_lifecycle["phase"] != phase_before)
                require(same_controller and final_lifecycle["phase"]==phase_before,
                        "lifecycle_transition_during_sample")
                captured=self.clock()
                sampled=row["stage"]["fixed_frame"]["sampled_ms"]
                require(0<=captured-sampled<=250,"sample_expired")
                row["captured_ms"]=captured
                row["sample_duration_ms"]=captured-started
                row["observation_age_bound_ms"]=captured-sampled
                row["lifecycle_observation"]=lifecycle_observation
            # Optional domains may suppress a local transport error; the lease
            # must still gate publication of the entire observation.
            check_lease = getattr(self.io, "_check_lease", None)
            if check_lease is not None:
                check_lease()
        except (Unavailable, OSError, ValueError, UnicodeError, struct.error,
                subprocess.SubprocessError, IndexError,KeyError) as exc:
            self.previous = prior if preserve_epoch else None
            self.generation = prior_generation
            self.scheduler_binding = None
            reason = str(exc) if isinstance(exc, (Unavailable,LifecycleError)) else "transport_or_decode_failure"
            result = {"version": 1, "source": "en37.7.41-readonly-experimental",
                    "reader_session_id": self.session,
                    "sequence": self.sequence, "captured_ms": self.clock(),
                    "battle_id": None, "status": "unavailable", "reason": reason,
                    "stage": {}, "collections": {}}
            if self.lifecycle:
                # A failed post-check must not publish the earlier phase as current.
                if reason=="lifecycle_not_playing" or reason=="lifecycle_transition_during_sample":
                    result["lifecycle_observation"]=lifecycle_observation
                else:
                    result["lifecycle_observation"]={"status":"unavailable","reason":reason}
            return result
        return row

    def _sample(self, started):
        io = self.io
        require(io.identity() == self.b["process"], "process_identity_changed")
        obj = io.ptr(self.slot)
        require(obj != 0, "no_active_battle")
        sched = io.ptr(obj + OFFSET["controller_scheduler"])
        if self.scheduler_binding is None or self.scheduler_binding[:2] != (obj, sched):
            sklass = io.ptr(sched)
            require(io.class_identity(sklass) == ("Scheduler", "Torappu.Battle"),
                    "scheduler_identity_mismatch")
            self.scheduler_binding = (obj, sched, sklass, io.read(sklass+OFFSET["class_identity"],16))
        _, _, sklass, scheduler_signature = self.scheduler_binding
        o = OFFSET
        guards = [(self.klass+o["class_identity"],16), (self.klass+o["class_static"],8),
                  (self.klass+o["class_parent"],8), (self.parent+o["class_static"],8),
                  (self.slot,8), (obj,8), (obj+o["object_native"],8),
                  (obj+o["controller_scheduler"],8), (obj+o["controller_state"],4),
                  (sched+o["scheduler_controller"],8), (sched,8),
                  (sklass+o["class_identity"],16)]
        fields = [(self.sf+o["clock_frame"],4), (self.sf+o["clock_fixed"],8),
                  (self.sf+o["clock_float"],4), (self.sf+o["clock_delta"],8),
                  (sched+o["scheduler_total"],4), (self.sf+o["clock_frame"],4)]
        level = None
        if self.stage_index is not None:
            level = self._level_binding(obj)
            if level is not None:
                addr, klass, size, raw = level
                guards += [(obj+o["controller_level_resource"],8), (addr,8),
                           (addr+o["string_length"],4), (addr+o["string_data"],size*2)]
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
        resource = None
        if level is not None:
            addr, klass, size, raw = level
            require(before[12:] == [struct.pack("<Q", addr), struct.pack("<Q", klass),
                                    struct.pack("<i", size), raw], "stage_binding_changed")
            resource = raw.decode("utf-16-le")
        require(data[0] == data[-1], "frame_changed_during_read")
        frame, fp, sec, delta = decode_clock(*data[:4])
        total = struct.unpack("<i", data[4])[0]
        require(0 <= total <= 10000, "total_invalid")
        key = (obj, q(6), sched, resource)
        next_generation = self.generation + int(self.previous is None or self.previous[0] != key or frame < self.previous[1])
        unit_observation = None
        if self.units:
            from tools.game_update.en_unit_observation import collect, UnitReadError
            try:
                unit_observation = collect(io,obj,self.slot,self.sf,guards,before,self.clock,tiles=self.unit_tiles,
                                           details=self.unit_details,identity_scope_key=f"{self.session}-{next_generation}",
                                           stage_requests=fields,attributes=self.unit_attributes,cached_stats=self.cached_stats)
                confirmed = unit_observation.pop("_stage_confirmation")
                require(confirmed[0] == confirmed[-1], "unit_stage_frame_changed")
                uf, ufp, usec, udelta = decode_clock(*confirmed[:4])
                require(uf == unit_observation["frame"] and uf >= frame, "unit_stage_frame_mismatch")
                utotal = struct.unpack("<i", confirmed[4])[0]
                require(0 <= utotal <= 10000, "unit_stage_total_invalid")
                frame, fp, sec, delta, total = uf, ufp, usec, udelta, utotal
                unit_observation["stage_alignment"] = "same_frame_guarded_pass"
            except (UnitReadError, Unavailable) as exc:
                unit_observation = {"status":"unavailable","reason":str(exc)}
            except (ValueError, OSError, UnicodeError, struct.error,
                    subprocess.SubprocessError, IndexError):
                unit_observation = {"status":"unavailable","reason":"unit_validation_failed"}
        stone_observation = None
        if self.stones:
            from tools.game_update.en_stone_observation import collect as collect_stones, StoneReadError
            try:
                stone_observation = collect_stones(
                    io, obj, self.sf, guards, before, self.clock,
                    reader_session_id=self.session,
                    battle_id=f"{self.session}-{next_generation}",
                    stage_requests=fields)
                confirmed = stone_observation.pop("_stage_confirmation")
                sf, sfp, ssec, sdelta = decode_clock(*confirmed[:4])
                require(sf == stone_observation["frame"] and sf >= frame,
                        "stone_stage_frame_mismatch")
                stotal = struct.unpack("<i", confirmed[4])[0]
                require(0 <= stotal <= 10000, "stone_stage_total_invalid")
                frame, fp, sec, delta, total = sf, sfp, ssec, sdelta, stotal
                if unit_observation and unit_observation.get("status") == "candidate_observed":
                    unit_observation["stage_alignment"] = (
                        "same_frame_guarded_pass" if unit_observation["frame"] == frame
                        else "independently_frame_guarded")
            except (StoneReadError, Unavailable) as exc:
                stone_observation = {"status":"unavailable","reason":str(exc)}
            except (ValueError,OSError,UnicodeError,struct.error,
                    subprocess.SubprocessError,IndexError,KeyError):
                stone_observation = {"status":"unavailable","reason":"stone_validation_failed"}
        counter_observation = None
        if self.counters:
            from tools.game_update.en_battle_counters import collect as collect_counters, CounterError
            try:
                counter_observation = collect_counters(io,obj,sched,self.sf,guards,before,self.clock)
                require(counter_observation["frame"]>=frame,"counter_frame_regressed")
            except (CounterError,Unavailable) as exc:
                counter_observation = {"status":"unavailable","reason":str(exc)}
            except (ValueError,OSError,UnicodeError,struct.error,subprocess.SubprocessError,IndexError,KeyError):
                counter_observation = {"status":"unavailable","reason":"counter_validation_failed"}
        if self.lifecycle:
            # Recheck the exact core binding after optional domains. A matching
            # controller phase alone does not establish stage or scheduler identity.
            require(io.read_many(guards)==before,"final_battle_binding_changed")
        require(io.identity() == self.b["process"], "process_identity_changed")
        captured = self.clock()
        require(captured >= sampled >= started, "clock_regressed")
        require(captured - sampled <= 250, "sample_expired")
        self.generation = next_generation
        self.previous = (key, frame)
        # Timestamp conservatively at read start; no cross-process clock inference.
        def current(v):
            return {"state": "current", "value": v, "sampled_ms": sampled}
        result = {"version": 1, "source": "en37.7.41-readonly-experimental",
                "profile_sha256": PROFILE_DIGEST, "reader_session_id": self.session,
                "sequence": self.sequence, "captured_ms": captured,
                "battle_id": f"{self.session}-{self.generation}", "status": "observed",
                "battle_identity_scope": "reader_local_epoch",
                "sample_duration_ms": captured-started,
                "observation_age_bound_ms": captured-sampled,
                "stage": {"fixed_frame": current(frame), "game_time_s": current(fp),
                          "total_enemies": current(total)},
                "collections": {},
                "clock_diagnostics": {"float_seconds": sec, "delta_seconds": delta}}
        if resource is not None:
            result["stage"]["level_resource_id"] = current(resource)
            reference = self.stage_index.get(resource)
            if reference is not None:
                result["stage_reference"] = dict(reference)
        if unit_observation is not None:
            result["unit_observation"] = unit_observation
        if counter_observation is not None:
            result["counter_observation"] = counter_observation
        if stone_observation is not None:
            result["stone_observation"] = stone_observation
        return result

    def _level_binding(self, obj):
        io, o = self.io, OFFSET
        addr = io.ptr(obj+o["controller_level_resource"])
        if not addr:
            return None
        klass = io.ptr(addr)
        if io.class_identity(klass) != ("String", "System"):
            return None
        size = struct.unpack("<i", io.read(addr+o["string_length"],4))[0]
        if not 1 <= size <= 96:
            return None
        raw = io.read(addr+o["string_data"],size*2)
        return (addr,klass,size,raw) if valid_resource(raw.decode("utf-16-le")) else None


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--adb", required=True)
    p.add_argument("--serial", required=True)
    p.add_argument("--binding")
    p.add_argument("--sha256")
    p.add_argument("--discover-binding", action="store_true",
                   help="resolve only the pinned EN controller metadata binding")
    p.add_argument("--memsrv", help="source-built native helper binary")
    p.add_argument("--memsrv-sha256", help="independently pinned helper digest")
    p.add_argument("--stage-table", help="pinned EN stage table for resource resolution")
    p.add_argument("--units", action="store_true", help="experimental unit collection identities")
    p.add_argument("--unit-tiles", action="store_true", help="experimental map-relative unit tiles")
    p.add_argument("--unit-details", action="store_true", help="experimental plain combat fields and identity candidates")
    p.add_argument("--unit-attributes", action="store_true", help="experimental plain location/direction/finish/max-SP fields")
    p.add_argument("--cached-stats", action="store_true", help="experimental current SP and cached combat stats")
    p.add_argument("--counters", action="store_true", help="experimental independently guarded battlefield counters")
    p.add_argument("--stones", action="store_true", help="experimental S3 Stone position registry candidates")
    p.add_argument("--lifecycle", action="store_true", help="experimental explicit controller lifecycle checks")
    p.add_argument("--managed", action="store_true", help="bounded connection recovery")
    p.add_argument("--contract-v2", action="store_true",
                   help="emit only v2 experimental observation envelopes")
    p.add_argument("--account-scope", choices=("MAIN","ALT","FUN"),
                   help="explicit caller-supplied account scope, never auto-detected")
    p.add_argument("--recover-adb", action="store_true",
                   help="reconnect only the explicit loopback TCP endpoint; never change permissions")
    p.add_argument("--cleanup-wait", type=int, default=45,
                   help="deferred cleanup budget in seconds (managed ADB recovery only, max 120)")
    p.add_argument("--samples", type=int, default=10)
    p.add_argument("--hz", type=float, default=5)
    a = p.parse_args()
    io = None
    status = 0
    try:
        require(1 <= a.samples <= 300 and math.isfinite(a.hz) and 1 <= a.hz <= 10,
                "bounded_polling_required")
        require(bool(a.memsrv) == bool(a.memsrv_sha256), "helper_and_digest_required")
        require((a.discover_binding and not a.binding and not a.sha256
                 and a.managed and a.memsrv and a.lifecycle)
                or (not a.discover_binding and a.binding and a.sha256),
                "binding_mode_invalid")
        require(not a.recover_adb or a.managed, "adb_recovery_requires_managed")
        require(not a.contract_v2 or (a.managed and a.lifecycle and a.account_scope),
                "contract_v2_requires_managed_lifecycle_and_account_scope")
        require(not a.account_scope or a.contract_v2, "account_scope_requires_contract_v2")
        require(0 <= a.cleanup_wait <= 120, "invalid_cleanup_budget")
        require(a.cleanup_wait == 45 or (a.managed and a.recover_adb),
                "cleanup_budget_requires_managed_recovery")
        if a.memsrv:
            # Explicitly extended managed restart tests may outlast one helper.
            # Each individual native helper retains its existing device timeout.
            limit = 180 if a.managed and a.recover_adb and a.cleanup_wait > 45 else 60
            require(a.samples / a.hz <= limit, "native_session_limit")
        def recovery_preflight():
            if a.recover_adb:
                from tools.game_update.en_adb_transport import ensure_transport
                ensure_transport(a.adb, a.serial)
        def transport_factory():
            recovery_preflight()
            if a.memsrv:
                return MemsrvReadOnly(a.adb, a.serial, a.memsrv, a.memsrv_sha256)
            return AdbReadOnly(a.adb, a.serial)
        stage_index = load_stage_index(a.stage_table) if a.stage_table else None
        require(not a.units or bool(a.memsrv), "units_require_native_transport")
        require(not a.unit_tiles or a.units, "unit_tiles_require_units")
        require(not a.unit_details or a.units, "unit_details_require_units")
        require(not a.unit_attributes or a.unit_details, "unit_attributes_require_details")
        require(not a.cached_stats or a.unit_attributes, "cached_stats_require_attributes")
        require(not a.counters or bool(a.memsrv), "counters_require_native_transport")
        require(not a.stones or (bool(a.memsrv) and a.lifecycle), "stones_require_native_lifecycle")
        def binding_provider():
            return None if a.discover_binding else load_binding(a.binding, a.sha256)
        def reader_factory(transport, binding):
            return Reader(transport, binding, stage_index=stage_index,
                          units=a.units, unit_tiles=a.unit_tiles, unit_details=a.unit_details,
                          unit_attributes=a.unit_attributes, cached_stats=a.cached_stats,
                          counters=a.counters, lifecycle=a.lifecycle, stones=a.stones)
        if a.managed:
            from tools.game_update.en_connection import ConnectionSupervisor
            io = ConnectionSupervisor(transport_factory, binding_provider, reader_factory,
                                      readiness_wait=45 if a.discover_binding else 0,
                                      cleanup_wait=a.cleanup_wait if a.recover_adb else 0,
                                      cleanup_preflight=recovery_preflight if a.recover_adb else None)
            reader = io
        else:
            io = transport_factory()
            reader = reader_factory(io, binding_provider())
        adapter = None
        if a.contract_v2:
            from tools.game_update.observation_stream import ManagedObservationAdapter
            identity = {"kind":"runtime", "producer":"en-reader",
                        "producer_version":"1", "build_id":VERSION + ":" + PROFILE_DIGEST,
                        "account_scope":a.account_scope,
                        "session_id":"pending:" + io.session,
                        "clock_id":"host-monotonic:" + uuid.uuid4().hex}
            adapter = ManagedObservationAdapter(
                identity=identity, connection_session_id=io.session,
                expected_source="en37.7.41-readonly-experimental",
                expected_profile=PROFILE_DIGEST)
        for i in range(a.samples):
            start = time.monotonic()
            row = reader.sample()
            if not a.managed:
                row["transport"] = io.transport
            output = adapter.accept(row) if adapter is not None else row
            print(json.dumps(output, allow_nan=False, separators=(",", ":")), flush=True)
            if (row.get("reason") == "native_lease_expiring"
                    or (a.managed and reader.last_reason == "native_lease_expiring"
                        and reader.pending_cleanup is None)):
                status = 2
                break
            if i+1 < a.samples:
                time.sleep(max(0, 1/a.hz - (time.monotonic()-start)))
        if a.managed and (reader.terminal or reader.reader is None):
            status = 2
    except (Unavailable, OSError, ValueError, UnicodeError, struct.error,
            subprocess.SubprocessError, IndexError, KeyError, TypeError) as exc:
        reason = str(exc) if isinstance(exc, Unavailable) else "startup_validation_failed"
        if a.contract_v2:
            print("observation_unavailable: " + reason, file=sys.stderr, flush=True)
        else:
            print(json.dumps({"version": 1, "source": "en37.7.41-readonly-experimental",
                              "status": "unavailable", "reason": reason, "battle_id": None,
                              "stage": {}, "collections": {}}), flush=True)
        status = 2
    finally:
        if io is not None:
            try:
                io.close()
            except (Unavailable, OSError, subprocess.SubprocessError) as exc:
                if a.contract_v2:
                    print("cleanup_failed: " + str(exc), file=sys.stderr, flush=True)
                else:
                    print(json.dumps({"status": "cleanup_failed", "reason": str(exc)}), flush=True)
                status = 3
    return status


if __name__ == "__main__":
    raise SystemExit(main())
