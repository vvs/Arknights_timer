"""Synthetic metadata discovery; no emulator or game access."""
import struct
import unittest

from tools.game_update.en_binding import (
    discover, metadata_signature, METADATA_PATH, NAME, NAMESPACE,
    NAME_OFFSET, NAMESPACE_OFFSET, MAX_SCAN_BYTES, CHUNK, parse_maps,
)
from tools.game_update.en_connection import Unavailable
from tools.game_update.en_observation_profile import PROFILE, OFFSET
from tools.game_update.test_en_live_reader import FixtureIO, FakeSocket, q
from tools.game_update.en_live_reader import MemsrvReadOnly, AdbReadOnly


class DiscoveryFixture(FixtureIO):
    def __init__(self):
        super().__init__()
        self.mapping_rows = [
            (0x10000000,0x14000000,"r--s",0,METADATA_PATH),
            (0x1000,0x10000,"rw-p",0,"[anon:scudo:primary]"),
            (0x20000000,0x21000000,"rw-p",0,"[anon:unrelated]"),
        ]
        self.signature=metadata_signature(self.mapping_rows)
        name,ns=struct.unpack("<QQ",self.signature)
        self.blocks[name,len(NAME)]=NAME
        self.blocks[ns,len(NAMESPACE)]=NAMESPACE
        self.hit=0x1000+OFFSET["class_identity"]
        self.blocks[self.hit,16]=self.signature
        self.hits=[self.hit]
        self.scans=[]
        self.digest=PROFILE["metadata_sha256"]
        self.scan_hook=None

    def metadata_digest(self):
        return self.digest

    def find_controller_signature(self,addr,size,signature):
        self.scans.append((addr,size,signature))
        if self.scan_hook:
            self.scan_hook()
        return [v for v in self.hits if addr<=v and v+16<=addr+size]


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.io=DiscoveryFixture()
        self.expected=self.io.identity()

    def resolve(self):
        return discover(self.io,self.expected,clock=lambda:0)

    def test_exact_metadata_and_allocator_scope(self):
        b=self.resolve()
        self.assertEqual(b["process"],self.expected)
        self.assertEqual(b["class_address"],"0x1000")
        self.assertEqual(b["static_fields_address"],"0x2000")
        self.assertEqual(b["metadata_name_pointers"],
                         [hex(0x10000000+NAME_OFFSET),hex(0x10000000+NAMESPACE_OFFSET)])
        self.assertEqual(self.io.scans,[(0x1000,0xf000,self.io.signature)])

    def test_metadata_relocation(self):
        self.io.mapping_rows[0]=(0x30000000,0x34000000,"r--s",0,METADATA_PATH)
        signature=metadata_signature(self.io.mapping_rows)
        name,ns=struct.unpack("<QQ",signature)
        self.io.signature=signature
        self.io.blocks[name,len(NAME)]=NAME
        self.io.blocks[ns,len(NAMESPACE)]=NAMESPACE
        self.io.blocks[self.io.hit,16]=signature
        self.assertEqual(self.resolve()["metadata_name_pointers"][0],hex(name))

    def test_digest_mismatch_prevents_search(self):
        self.io.digest="wrong"
        with self.assertRaisesRegex(Unavailable,"metadata_digest_mismatch"):
            self.resolve()
        self.assertEqual(self.io.scans,[])

    def test_missing_mapping_prevents_search(self):
        self.io.mapping_rows.pop(0)
        with self.assertRaisesRegex(Unavailable,"metadata_mapping_unavailable"):
            self.resolve()
        self.assertEqual(self.io.scans,[])

    def test_budget_prevents_search(self):
        self.io.mapping_rows[1]=(0x1000,0x1000+MAX_SCAN_BYTES+1,"rw-p",0,
                                 "[anon:scudo:primary]")
        with self.assertRaisesRegex(Unavailable,"binding_discovery_budget"):
            self.resolve()
        self.assertEqual(self.io.scans,[])

    def test_process_change_during_search(self):
        self.io.scan_hook=lambda:self.io.process.update(pid=99)
        with self.assertRaisesRegex(Unavailable,"process_identity_changed"):
            self.resolve()

    def test_null_slot_can_resolve(self):
        self.io.blocks[0x6000,8]=q(0)
        self.assertEqual(self.resolve()["class_address"],"0x1000")

    def test_unready_candidate_does_not_resolve(self):
        self.io.blocks[0x1000+OFFSET["class_static"],8]=q(0)
        with self.assertRaisesRegex(Unavailable,"binding_not_ready"):
            self.resolve()

    def test_ambiguous_candidates_rejected(self):
        self.io.blocks[0x6000,8]=q(0)
        other=0x1100
        self.io.classes[other]=self.io.classes[0x1000]
        self.io.blocks[other+OFFSET["class_identity"],16]=self.io.signature
        self.io.blocks[other+OFFSET["class_parent"],8]=q(0x5000)
        self.io.blocks[other+OFFSET["class_static"],8]=q(0x2000)
        self.io.hits.append(other+OFFSET["class_identity"])
        with self.assertRaisesRegex(Unavailable,"binding_ambiguous"):
            self.resolve()

    def test_map_parsing(self):
        self.assertEqual(parse_maps(["1000-2000 rw-p 00000000 00:00 0 [anon:scudo:primary]"]),
                         [(0x1000,0x2000,"rw-p",0,"[anon:scudo:primary]")])

class NativeDiscoveryTests(unittest.TestCase):
    def make_transport(self, response):
        io = MemsrvReadOnly("fake","fixture","fake","0"*64)
        io.mapping_rows=DiscoveryFixture().mapping_rows
        io.sock=FakeSocket(response)
        return io,io.sock,metadata_signature(io.mapping_rows)

    def test_fragmented_fixed_signature_search(self):
        io,sock,signature=self.make_transport(struct.pack("<qQ",1,0x1010))
        self.assertEqual(io.find_controller_signature(0x1000,0x100,signature),(0x1010,))
        self.assertEqual(len(sock.sent),1)
        self.assertEqual(sock.sent[0][-16:],signature)

    def test_arbitrary_signature_rejected_without_transport(self):
        io,sock,signature=self.make_transport(b"")
        with self.assertRaisesRegex(Unavailable,"binding_scan_scope_invalid"):
            io.find_controller_signature(0x1000,0x100,b"x"*16)
        self.assertEqual(sock.sent,[])

    def test_outside_allocator_rejected_without_transport(self):
        io,sock,signature=self.make_transport(b"")
        with self.assertRaisesRegex(Unavailable,"binding_scan_scope_invalid"):
            io.find_controller_signature(0x20000000,0x100,signature)
        self.assertEqual(sock.sent,[])

    def test_excessive_count_closes_channel(self):
        io,sock,signature=self.make_transport(struct.pack("<q",33))
        with self.assertRaisesRegex(Unavailable,"binding_candidate_limit"):
            io.find_controller_signature(0x1000,0x100,signature)
        self.assertTrue(sock.closed)
        self.assertIsNone(io.sock)

    def test_missing_process_distinct_from_adb_failure(self):
        io=AdbReadOnly("fake","fixture")
        io.text=lambda *args,**kwargs:"process_unavailable"
        with self.assertRaisesRegex(Unavailable,"process_unavailable"):
            io.identity()

    def test_existing_permission_checked_before_map_access(self):
        io = MemsrvReadOnly("fake","fixture","fake","0"*64)
        calls=[]
        def text(*args,**kwargs):
            calls.append(args)
            return "2000"
        io.text=text
        with self.assertRaisesRegex(Unavailable,"existing_root_unavailable"):
            io.bind({"pid":42,"start_ticks":7,"boot_id":"fixture"})
        self.assertEqual(calls,[("shell","id -u")])
        self.assertIsNone(io.directory)
        self.assertIsNone(io.sock)
