import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

from tools.game_update.en_live_reader import (
    AdbReadOnly, APK_HASHES, META_HASH, PACKAGE, Reader, Unavailable, MemsrvReadOnly,
    decode_clock, load_binding,
)

from tools.game_update.en_observation_profile import (
    PROFILE, PROFILE_DIGEST, load_profile, load_stage_index, make_stage_index, valid_resource,
)

def q(v):
    return struct.pack("<Q", v)


def i(v):
    return struct.pack("<i", v)


class FixtureIO:
    """Only public synthetic values; no Android or process access."""
    def __init__(self):
        self.b = {
            "package": PACKAGE, "local_metadata_sha256": META_HASH,
            "class_name": "Torappu.Battle.BattleController",
            "process": {"pid": 42, "start_ticks": 7, "boot_id": "fixture"},
            "class_address": "0x1000", "static_fields_address": "0x2000",
            "metadata_name_pointers": ["0x3000", "0x4000"],
        }
        self.process = dict(self.b["process"])
        self.blocks = {
            (0x1000+0x58, 8): q(0x5000),
            (0x5000+0xb8, 8): q(0x6000),
            (0x6000, 8): q(0x7000),
            (0x7000+0x30, 8): q(0x8000),
            (0x8000, 8): q(0x9000),
            (0x9000+16, 16): q(0xa000)+q(0xb000),
            (0x1000+16, 16): q(0x3000)+q(0x4000),
            (0x1000+0xb8, 8): q(0x2000),
            (0x7000, 8): q(0x1000),
            (0x7000+0x10, 8): q(0xc000),
            (0x7000+0x214, 4): i(2),
            (0x8000+0x130, 8): q(0x7000),
            (0x8000+0x128, 4): i(38),
        }
        self.classes = {
            0x1000: ("BattleController", "Torappu.Battle"),
            0x5000: ("SingletonMonoBehaviour`1", "Torappu"),
            0x9000: ("Scheduler", "Torappu.Battle"),
        }
        self.set_clock(660)
        self.mutate = None

    def set_clock(self, frame):
        t = frame / 30
        self.blocks[0x2000+0x14, 4] = struct.pack("<I", frame)
        self.blocks[0x2000+0x18, 8] = struct.pack("<q", round(t*2**32))
        self.blocks[0x2000+0x28, 4] = struct.pack("<f", t)
        self.blocks[0x2000+0x48, 8] = struct.pack("<q", round(2**32/30))

    def bind(self, expected):
        if self.process != expected:
            raise Unavailable("process_identity_changed")

    def identity(self):
        return dict(self.process)

    def class_identity(self, k):
        return self.classes[k]

    def read(self, addr, n):
        if (addr,n) not in self.blocks:
            raise Unavailable("unmapped_read")
        return self.blocks[addr,n]

    def ptr(self, addr):
        return struct.unpack("<Q", self.read(addr,8))[0]

    def read_many(self, requests):
        result = [self.read(a,n) for a,n in requests]
        if self.mutate:
            self.mutate(requests,result)
        return result


class Clock:
    def __init__(self):
        self.now = 0
        self.step = 20

    def __call__(self):
        self.now += self.step
        return self.now


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.io = FixtureIO()
        self.clock = Clock()
        self.reader = Reader(self.io,self.io.b,self.clock)

    def test_publishes_only_validated_fields(self):
        x = self.reader.sample()
        self.assertEqual(x["status"],"observed")
        self.assertEqual(set(x["stage"]),{"fixed_frame","game_time_s","total_enemies"})
        self.assertEqual(x["stage"]["fixed_frame"]["value"],660)
        self.assertEqual(x["stage"]["total_enemies"]["value"],38)
        self.assertEqual(x["collections"],{})
        self.assertLessEqual(x["stage"]["game_time_s"]["sampled_ms"],x["captured_ms"])
        self.assertEqual(x["battle_identity_scope"],"reader_local_epoch")

    def test_unit_stage_frame_replaces_earlier_core_frame(self):
        from unittest.mock import patch
        self.reader.units=True
        def confirmation(*args,**kwargs):
            self.io.set_clock(664)
            values=self.io.read_many(kwargs["stage_requests"])
            return {"status":"candidate_observed","frame":664,"_stage_confirmation":values}
        with patch("tools.game_update.en_unit_observation.collect",side_effect=confirmation):
            x=self.reader.sample()
        self.assertEqual(x["stage"]["fixed_frame"]["value"],664)
        self.assertEqual(x["unit_observation"]["frame"],664)
        self.assertEqual(x["unit_observation"]["stage_alignment"],"same_frame_guarded_pass")
        self.assertNotIn("_stage_confirmation",x["unit_observation"])

    def test_unit_stage_mismatch_keeps_core_only(self):
        from unittest.mock import patch
        self.reader.units=True
        def confirmation(*args,**kwargs):
            return {"status":"candidate_observed","frame":999,"_stage_confirmation":self.io.read_many(kwargs["stage_requests"])}
        with patch("tools.game_update.en_unit_observation.collect",side_effect=confirmation):
            x=self.reader.sample()
        self.assertEqual(x["stage"]["fixed_frame"]["value"],660)
        self.assertEqual(x["unit_observation"],{"status":"unavailable","reason":"unit_stage_frame_mismatch"})

    def test_advance_and_reset(self):
        a = self.reader.sample()
        self.io.set_clock(989)
        b = self.reader.sample()
        self.io.set_clock(10)
        c = self.reader.sample()
        self.assertEqual(a["battle_id"],b["battle_id"])
        self.assertNotEqual(b["battle_id"],c["battle_id"])
        self.assertEqual(c["sequence"],3)

    def test_discontinuity_discards_state(self):
        a = self.reader.sample()
        self.io.blocks[0x6000,8] = q(0)
        b = self.reader.sample()
        self.assertEqual(b["reason"],"no_active_battle")
        self.assertEqual(b["stage"],{})
        self.assertIsNone(b["battle_id"])
        self.io.blocks[0x6000,8] = q(0x7000)
        c = self.reader.sample()
        self.assertNotEqual(a["battle_id"],c["battle_id"])

    def test_process_mismatch(self):
        self.io.process["start_ticks"] += 1
        self.assertEqual(self.reader.sample()["reason"],"process_identity_changed")

    def test_inactive_controller(self):
        self.io.blocks[0x7000+0x214,4] = i(3)
        self.assertEqual(self.reader.sample()["reason"],"not_verified_playing")

    def test_scheduler_back_reference(self):
        self.io.blocks[0x8000+0x130,8] = q(0x7777)
        self.assertEqual(self.reader.sample()["reason"],"not_verified_playing")

    def test_torn_guard(self):
        self.io.mutate = lambda req,out: out.__setitem__(-1,b"x"*16)
        self.assertEqual(self.reader.sample()["reason"],"binding_changed")

    def test_frame_changes_during_read(self):
        def change(req,out):
            idx = [j for j,x in enumerate(req) if x == (0x2000+0x14,4)]
            out[idx[-1]] = i(661)
        self.io.mutate = change
        self.assertEqual(self.reader.sample()["reason"],"frame_changed_during_read")

    def test_publication_checks_lease_even_if_core_sample_succeeds(self):
        def expired():
            raise Unavailable("native_lease_expiring")
        self.io._check_lease = expired
        row = self.reader.sample()
        self.assertEqual(row["reason"], "native_lease_expiring")
        self.assertEqual(row["stage"], {})
        self.assertEqual(row["collections"], {})
        self.assertIsNone(row["battle_id"])

    def test_sample_expiry(self):
        self.clock.step = 251
        self.assertEqual(self.reader.sample()["reason"],"sample_expired")

    def test_zero_counter_is_not_unknown(self):
        self.io.blocks[0x8000+0x128,4] = i(0)
        self.assertEqual(self.reader.sample()["stage"]["total_enemies"]["value"],0)

    def test_negative_counter_rejected(self):
        self.io.blocks[0x8000+0x128,4] = i(-1)
        self.assertEqual(self.reader.sample()["reason"],"total_invalid")

    def test_clock_disagreement(self):
        self.io.blocks[0x2000+0x28,4] = struct.pack("<f",100)
        self.assertEqual(self.reader.sample()["reason"],"clock_invalid")

    def test_binding_digest_pin(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"binding.json"
            raw = json.dumps(self.io.b).encode()
            p.write_bytes(raw)
            self.assertEqual(load_binding(p,hashlib.sha256(raw).hexdigest()),self.io.b)
            with self.assertRaisesRegex(Unavailable,"binding_digest_mismatch"):
                load_binding(p,"0"*64)

    def test_wrong_version_rejected_before_hashing(self):
        io = AdbReadOnly("fake","fixture")
        io.text = lambda *a,**kw: "versionName=37.7.42"
        with self.assertRaisesRegex(Unavailable,"build_mismatch"):
            io.verify_build()

    def test_correct_version_but_wrong_apk_digest(self):
        io = AdbReadOnly("fake","fixture")
        def text(*a,**kw):
            if a[1] == "dumpsys":
                return "versionName=37.7.41\nversionCode=2000194\nprimaryCpuAbi=arm64-v8a\n"
            if a[1] == "pm":
                return "".join(f"package:/fixture/{n}\n" for n in APK_HASHES)
            return "0"*64 + "  fixture"
        io.text = text
        with self.assertRaisesRegex(Unavailable,"apk_digest_mismatch"):
            io.verify_build()


class FakeSocket:
    def __init__(self, response):
        self.response = bytearray(response)
        self.sent = []
        self.closed = False

    def sendall(self, value):
        self.sent.append(value)

    def recv(self, size):
        # Exercise fragmented stream delivery.
        n = min(size, 3)
        data = bytes(self.response[:n])
        del self.response[:n]
        return data

    def close(self):
        self.closed = True


class NativeTransportTests(unittest.TestCase):
    def fixture(self, response):
        io = MemsrvReadOnly("fake", "fixture", "fake", "0"*64)
        io.regions = [(0x1000, 0x2000)]
        sock = FakeSocket(response)
        io.sock = sock
        return io, sock

    def test_fragmented_binary_response(self):
        data = b"\x00\n\r\xff"
        io, sock = self.fixture(struct.pack("<Qq", 1, len(data))+data)
        self.assertEqual(io.read_many([(0x1000,4)]), [data])
        self.assertEqual(len(sock.sent),1)
        io.close()
        self.assertTrue(sock.closed)

    def test_multiple_reads(self):
        io, sock = self.fixture(struct.pack("<Qqq",2,4,8)+b"abcd"+b"12345678")
        self.assertEqual(io.read_many([(0x1000,4),(0x1100,8)]),[b"abcd",b"12345678"])
        self.assertFalse(sock.closed)

    def test_native_large_packed_read(self):
        requests=[(0x1000,4)]*128
        response=struct.pack("<Q",128)+struct.pack("<"+"q"*128,*([4]*128))+b"abcd"*128
        io,sock=self.fixture(response)
        self.assertEqual(io.read_many(requests),[b"abcd"]*128)
        self.assertEqual(len(sock.sent),1)

    def test_native_read_count_limit(self):
        io,sock=self.fixture(b"")
        with self.assertRaisesRegex(Unavailable,"read_count_limit"):
            io.read_many([(0x1000,4)]*513)
        self.assertEqual(sock.sent,[])

    def test_unmapped_rejected_before_io(self):
        io, sock = self.fixture(b"")
        with self.assertRaisesRegex(Unavailable,"unmapped_read"):
            io.read_many([(0x1fff,4)])
        self.assertEqual(sock.sent,[])

    def test_wrong_response_count_closes_channel(self):
        io, sock = self.fixture(struct.pack("<Q",2))
        with self.assertRaisesRegex(Unavailable,"native_count_mismatch"):
            io.read_many([(0x1000,4)])
        self.assertTrue(sock.closed)
        self.assertIsNone(io.sock)

    def test_negative_or_short_native_read(self):
        for size in (-5,3):
            with self.subTest(size=size):
                io, sock = self.fixture(struct.pack("<Qq",1,size))
                with self.assertRaisesRegex(Unavailable,"short_native_read"):
                    io.read_many([(0x1000,4)])
                self.assertTrue(sock.closed)

    def test_eof_never_publishes_partial(self):
        io, sock = self.fixture(struct.pack("<Qq",1,4)+b"ab")
        with self.assertRaisesRegex(Unavailable,"native_eof"):
            io.read_many([(0x1000,4)])
        self.assertIsNone(io.sock)
        self.assertTrue(sock.closed)

    def test_closed_channel_not_reopened(self):
        io, sock = self.fixture(b"")
        io.close()
        with self.assertRaisesRegex(Unavailable,"native_channel_closed"):
            io.read_many([(0x1000,4)])

class ProfileAndStageTests(unittest.TestCase):
    def setUp(self):
        self.io = FixtureIO()
        self.resource = "Activities/ACT3D0/level_act3d0_03"
        self.ref = {"stage_id": "a003_03", "code": "OF-3", "name": "Race Walking"}
        self.index = make_stage_index({"a003_03": {
            "stageId": "a003_03", "code": "OF-3", "name": "Race Walking",
            "levelId": self.resource,
        }})
        self.set_resource(self.resource)

    def set_resource(self, value):
        raw = value.encode("utf-16-le")
        self.io.blocks[0x7000+0x2c0,8] = q(0xd000)
        self.io.blocks[0xd000,8] = q(0xe000)
        self.io.classes[0xe000] = ("String", "System")
        self.io.blocks[0xd000+0x10,4] = i(len(value))
        self.io.blocks[0xd000+0x14,len(raw)] = raw

    def reader(self):
        return Reader(self.io,self.io.b,Clock(),stage_index=self.index)

    def test_exact_live_resource_static_reference(self):
        row = self.reader().sample()
        self.assertEqual(row["status"],"observed")
        self.assertEqual(row["stage"]["level_resource_id"]["value"],self.resource)
        self.assertEqual(row["stage_reference"],self.ref)
        self.assertEqual(row["profile_sha256"],PROFILE_DIGEST)
        self.assertNotIn("stage_id",row["stage"])

    def test_unknown_resource_does_not_invent_static_reference(self):
        self.set_resource("Activities/UNKNOWN/level_unknown")
        row = self.reader().sample()
        self.assertEqual(row["status"],"observed")
        self.assertIn("level_resource_id",row["stage"])
        self.assertNotIn("stage_reference",row)

    def test_ambiguous_resource_not_resolved(self):
        index = make_stage_index({
            "a": {"stageId":"a","levelId":self.resource},
            "b": {"stageId":"b","levelId":self.resource},
        })
        self.assertEqual(index,{})

    def test_invalid_resource_not_published(self):
        for value in ("../stage", "a//b", "a b", "a/./b", "a/../b", "/a", "a/"):
            with self.subTest(value=value):
                self.assertFalse(valid_resource(value))
                self.set_resource(value)
                row = self.reader().sample()
                self.assertEqual(row["status"],"observed")
                self.assertNotIn("level_resource_id",row["stage"])

    def test_changed_resource_guard_rejects_sample(self):
        def change(req,out):
            idx = [j for j,x in enumerate(req) if x == (0x7000+0x2c0,8)]
            out[idx[-1]] = q(0xffff)
        self.io.mutate = change
        row = self.reader().sample()
        self.assertEqual(row["reason"],"binding_changed")
        self.assertEqual(row["stage"],{})

    def test_stage_table_digest_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"table.json"
            p.write_text('{"stages":{}}',encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"stage table digest mismatch"):
                load_stage_index(p)

    def test_profile_missing_field_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"profile.json"
            profile = json.loads(json.dumps(PROFILE))
            del profile["fields"]["clock_frame"]
            p.write_text(json.dumps(profile),encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"missing or unexpected"):
                load_profile(p)

    def test_profile_unvalidated_field_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"profile.json"
            profile = json.loads(json.dumps(PROFILE))
            profile["fields"]["clock_frame"]["evidence"] = "guess"
            p.write_text(json.dumps(profile),encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"unsupported field"):
                load_profile(p)


if __name__ == "__main__":
    unittest.main()

class ReadableRegionRefreshTests(unittest.TestCase):
    def make_io(self):
        io = AdbReadOnly("fake","fixture")
        io.pid = 42
        io.bound_identity = {"pid":42,"start_ticks":7,"boot_id":"fixture"}
        io.regions = [(0x1000,0x2000)]
        io.mapping_rows = [(0x1000,0x2000,"rw-p",0,"fixture")]
        io.identity = lambda: dict(io.bound_identity)
        io.text = lambda *args: "1000-2000 rw-p 00000000 00:00 0 fixture\n3000-4000 rw-p 00000000 00:00 0 new"
        io.region_clock = lambda: 10
        return io

    def test_rejected_region_only_refreshes_between_samples(self):
        io = self.make_io()
        self.assertFalse(io.refresh_regions_if_requested())
        with self.assertRaisesRegex(Unavailable,"unmapped_read"):
            io._validate_read_region(0x3000,8)
        self.assertTrue(io.region_refresh_pending)
        self.assertTrue(io.refresh_regions_if_requested())
        io._validate_read_region(0x3000,8)
        self.assertEqual(io.mapping_rows,[(0x1000,0x2000,"rw-p",0,"fixture")])

    def test_invalid_request_never_requests_refresh(self):
        io = self.make_io()
        for addr,size in ((0,8),(True,8),(0x1000,193),(0x1000,0)):
            with self.assertRaisesRegex(Unavailable,"invalid_read_request"):
                io._validate_read_region(addr,size)
        self.assertFalse(io.region_refresh_pending)

    def test_identity_change_never_adopts_new_mappings(self):
        io = self.make_io()
        io.region_refresh_pending = True
        old = list(io.regions)
        identities = iter([dict(io.bound_identity),dict(io.bound_identity,start_ticks=8)])
        io.identity = lambda: next(identities)
        with self.assertRaisesRegex(Unavailable,"process_identity_changed"):
            io.refresh_regions_if_requested()
        self.assertEqual(io.regions,old)

    def test_refresh_cooldown_and_budget(self):
        io = self.make_io()
        io.region_refresh_pending = True
        self.assertTrue(io.refresh_regions_if_requested())
        io.region_refresh_pending = True
        self.assertFalse(io.refresh_regions_if_requested())
        self.assertTrue(io.region_refresh_pending)
        io.region_clock = lambda: 12
        self.assertTrue(io.refresh_regions_if_requested())
        io.region_refresh_pending = True
        io.region_clock = lambda: 14
        self.assertTrue(io.refresh_regions_if_requested())
        io.region_refresh_pending = True
        io.region_clock = lambda: 100
        self.assertFalse(io.refresh_regions_if_requested())
        self.assertEqual(io.region_refresh_attempts,3)


class NativeCleanupTests(unittest.TestCase):
    def make_transport(self):
        io = MemsrvReadOnly("fake","fixture","fake","0"*64)
        io.directory="/data/local/tmp/ak-observe-ABCDEFGH"
        io.port="1234"
        io.owner_boot="11111111-1111-1111-1111-111111111111"
        io.remote_exit_pending=True
        return io

    def test_host_lease_stops_before_remote_timeout(self):
        io = self.make_transport()
        io.lease_started = 10
        io.lease_clock = lambda: 84.999
        io._check_lease()
        io.lease_clock = lambda: 85
        with self.assertRaisesRegex(Unavailable, "native_lease_expiring"):
            io._check_lease()
        # No request or socket operation is attempted after the lease.
        with self.assertRaisesRegex(Unavailable, "native_lease_expiring"):
            io.read_many([(0, 1)])

    def test_reply_crossing_lease_is_discarded(self):
        io = self.make_transport()
        io.lease_started = 0
        now = [74.9]
        io.lease_clock = lambda: now[0]
        class Reply:
            def recv(self, size):
                now[0] = 75
                return b"x"
        io.sock = Reply()
        with self.assertRaisesRegex(Unavailable, "native_lease_expiring"):
            io._exact(1)

    def test_reboot_allows_cleanup_without_old_forward(self):
        io=self.make_transport()
        calls=[]
        def text(*args,**kwargs):
            if args==("forward","--list"):
                return "other tcp:1234 localfilesystem:/other/channel"
            if args==("shell","cat","/proc/sys/kernel/random/boot_id"):
                return "22222222-2222-2222-2222-222222222222"
            return "present"
        io.text=text
        io.run=lambda *args,**kwargs:calls.append(args)
        io.close()
        self.assertIsNone(io.port)
        self.assertIsNone(io.directory)
        self.assertFalse(io.remote_exit_pending)
        self.assertEqual(len(calls),2)
        self.assertTrue(all(c[0]=="shell" for c in calls))

    def test_same_boot_cannot_prove_remote_exit(self):
        io=self.make_transport()
        calls=[]
        io.text=lambda *args,**kwargs: "" if args[0]=="forward" else io.owner_boot
        io.run=lambda *args,**kwargs:calls.append(args)
        with self.assertRaisesRegex(Unavailable,"remote_exit_unconfirmed"):
            io.close()
        self.assertTrue(io.remote_exit_pending)
        self.assertIsNotNone(io.directory)
        self.assertEqual(calls,[])

    def test_already_absent_owned_directory_is_idempotent(self):
        io=self.make_transport()
        io.remote_exit_pending=False
        io.text=lambda *args,**kwargs:"" if args[0]=="forward" else "absent"
        io.run=lambda *args,**kwargs:self.fail("unexpected removal")
        io.close()
        io.close()
        self.assertIsNone(io.directory)
        self.assertIsNone(io.port)

    def test_failed_forward_cleanup_retains_directory_identity(self):
        io=self.make_transport()
        io.remote_exit_pending=False
        calls=[]
        def unavailable(*args,**kwargs):
            raise Unavailable("adb_failed")
        io.text=unavailable
        io.run=lambda *args,**kwargs:calls.append(args)
        with self.assertRaisesRegex(Unavailable,"forward_cleanup_failed"):
            io.close()
        self.assertEqual(io.port,"1234")
        self.assertIsNotNone(io.directory)
        self.assertEqual(calls,[])
        io.text=lambda *args,**kwargs:"" if args[0]=="forward" else "present"
        io.close()
        self.assertIsNone(io.port)
        self.assertIsNone(io.directory)
        self.assertEqual(len(calls),2)
