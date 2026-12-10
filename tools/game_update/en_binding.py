"""Narrow, build-specific metadata binding resolution.

No instance enumeration or memory dumps. A fixed class signature from the
verified metadata mapping is searched only in the known allocator regions.
"""
import struct
import time

from tools.game_update.en_connection import Unavailable
from tools.game_update.en_observation_profile import PROFILE, OFFSET

PACKAGE = PROFILE["package"]
METADATA_PATH = ("/storage/emulated/0/Android/data/" + PACKAGE
                 + "/files/il2cpp/Metadata/global-metadata.dat")
# Exact offsets independently verified against the pinned metadata SHA-256.
NAME_OFFSET = 0x3abe41
NAMESPACE_OFFSET = 0x39fabe
NAME = b"BattleController\x00"
NAMESPACE = b"Torappu.Battle\x00"
MAX_SCAN_BYTES = 512 * 1024 * 1024
CHUNK = 8 * 1024 * 1024
MAX_HITS = 32


def check(ok, reason):
    if not ok:
        raise Unavailable(reason)


def parse_maps(lines):
    rows = []
    for line in lines:
        fields = line.split(maxsplit=5)
        if len(fields) < 5:
            continue
        start, end = (int(x, 16) for x in fields[0].split("-"))
        rows.append((start, end, fields[1], int(fields[2],16),
                     fields[5] if len(fields)>5 else ""))
    return rows


def metadata_signature(rows):
    matches = [(s,e) for s,e,mode,off,path in rows
               if path == METADATA_PATH and mode.startswith("r") and off == 0
               and s+NAME_OFFSET+len(NAME)<=e
               and s+NAMESPACE_OFFSET+len(NAMESPACE)<=e]
    check(len(matches)==1,"metadata_mapping_unavailable")
    base = matches[0][0]
    return struct.pack("<QQ",base+NAME_OFFSET,base+NAMESPACE_OFFSET)


def discover(io, expected, clock=time.monotonic):
    check(io.identity()==expected,"process_identity_changed")
    rows = io.mapping_rows
    signature = metadata_signature(rows)
    name,ns = struct.unpack("<QQ",signature)
    check(io.metadata_digest()==PROFILE["metadata_sha256"],
          "metadata_digest_mismatch")
    check(io.read(name,len(NAME))==NAME and io.read(ns,len(NAMESPACE))==NAMESPACE,
          "metadata_identity_mismatch")
    regions = [(s,e) for s,e,mode,off,path in rows
               if mode=="rw-p" and path=="[anon:scudo:primary]"]
    total = sum(e-s for s,e in regions)
    check(0<total<=MAX_SCAN_BYTES,"binding_discovery_budget")
    start = clock()
    hits = set()
    for lo,hi in regions:
        pos=lo
        while pos<hi:
            check(clock()-start<15,"binding_discovery_timeout")
            end=min(hi,pos+CHUNK)
            # Include overlap at chunk boundaries; never cross a mapping.
            scan_end=min(hi,end+len(signature)-1)
            for hit in io.find_controller_signature(pos,scan_end-pos,signature):
                check(pos<=hit and hit+len(signature)<=scan_end,
                      "binding_scan_response_invalid")
                hits.add(hit)
            check(len(hits)<=MAX_HITS,"binding_candidate_limit")
            pos=end
    candidates=[]
    for hit in sorted(hits):
        klass=hit-OFFSET["class_identity"]
        if klass<=0 or klass%8:
            continue
        try:
            if io.read(hit,16)!=signature:
                continue
            if io.class_identity(klass)!=("BattleController","Torappu.Battle"):
                continue
            parent=io.ptr(klass+OFFSET["class_parent"])
            if io.class_identity(parent)!=("SingletonMonoBehaviour`1","Torappu"):
                continue
            sf=io.ptr(klass+OFFSET["class_static"])
            slot=io.ptr(parent+OFFSET["class_static"])
            if not sf or not slot:
                continue
            io.read(sf+OFFSET["clock_frame"],4)
            obj=io.ptr(slot)
            if obj and io.ptr(obj)!=klass:
                continue
            if io.read(hit,16)!=signature or io.ptr(klass+OFFSET["class_parent"])!=parent:
                continue
            if io.ptr(klass+OFFSET["class_static"])!=sf or io.ptr(parent+OFFSET["class_static"])!=slot:
                continue
            if io.ptr(slot)!=obj:
                continue
            candidates.append((klass,sf))
        except (Unavailable,ValueError,KeyError,IndexError,struct.error) as exc:
            if isinstance(exc,Unavailable) and str(exc) not in ("unmapped_read",):
                raise
            continue
    check(io.identity()==expected,"process_identity_changed")
    check(len(candidates)==1,"binding_not_ready" if not candidates else "binding_ambiguous")
    klass,sf=candidates[0]
    return {"package":PACKAGE,"class_name":"Torappu.Battle.BattleController",
            "local_metadata_sha256":PROFILE["metadata_sha256"],
            "process":dict(expected),"class_address":hex(klass),
            "static_fields_address":hex(sf),
            "metadata_name_pointers":[hex(name),hex(ns)]}
