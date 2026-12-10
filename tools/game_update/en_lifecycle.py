"""Bounded controller lifecycle candidates, independent of clock advancement.

No scene discovery or game actions. Class/slot identity is inherited from the
version-checked reader and reconfirmed before accepting each lifecycle sample.
"""
import struct
from tools.game_update.en_observation_profile import PROFILE, OFFSET

class LifecycleError(ValueError):
    pass

def check(ok,reason):
    if not ok:
        raise LifecycleError(reason)

def observe(reader):
    io=reader.io
    started=reader.clock()
    check(io.identity()==reader.b["process"],"process_identity_changed")
    o=PROFILE["lifecycle_candidate_fields"]
    roots={}
    def read(addr,size):
        key=(addr,size)
        if key not in roots:
            roots[key]=io.read(addr,size)
        return roots[key]
    def ptr(addr):
        return struct.unpack("<Q",read(addr,8))[0]
    def integer(addr):
        return struct.unpack("<i",read(addr,4))[0]
    def expect(addr,identity):
        check(bool(addr),"lifecycle_null_object")
        check(io.class_identity(ptr(addr))==identity,"lifecycle_class_mismatch")
    check(read(reader.klass+OFFSET["class_identity"],16)==reader.signature
          and ptr(reader.klass+OFFSET["class_parent"])==reader.parent
          and ptr(reader.parent+OFFSET["class_static"])==reader.slot,
          "lifecycle_slot_invalid")
    obj=ptr(reader.slot)
    native=0
    phase="outside_battle"
    result=None
    loaded=None
    count=None
    if obj:
        check(ptr(obj)==reader.klass,"lifecycle_controller_mismatch")
        native=ptr(obj+OFFSET["object_native"])
        state=integer(obj+OFFSET["controller_state"])
        result_code=integer(obj+o["result"])
        loaded_raw=read(obj+o["loaded"],1)
        check(str(state) in PROFILE["lifecycle_enums"]["state"]
              and str(result_code) in PROFILE["lifecycle_enums"]["result"]
              and loaded_raw in (bytes([0]),bytes([1])),
              "lifecycle_state_invalid")
        phase=PROFILE["lifecycle_enums"]["state"][str(state)]
        result=PROFILE["lifecycle_enums"]["result"][str(result_code)]
        loaded=bool(loaded_raw[0])
        if not native:
            phase="controller_teardown"
        elif phase=="playing" and result!="not_yet":
            phase="finishing"
        elif phase=="playing" and not loaded:
            phase="playing_not_loaded"
        elif phase=="playing":
            # The key-count interpretation is inherited from upstream; the
            # EN generic container offsets are candidates, not proven semantics.
            prior=dict(roots)
            try:
                pause=ptr(obj+o["pause_state"])
                expect(pause,("EnableStateWithKey`1","Torappu"))
                keys=ptr(pause+o["pause_keys"])
                expect(keys,("ListSet`1","Torappu"))
                items=ptr(keys+o["listset_items"])
                expect(items,("List`1","System.Collections.Generic"))
                n=integer(items+o["list_count"])
                check(0<=n<=256,"pause_count_invalid")
                count=n
                phase="paused" if count else "playing"
            except (ValueError,RuntimeError,KeyError,IndexError,struct.error):
                roots=prior
                phase="playing_pause_unknown"
    check(io.read_many(list(roots))==list(roots.values()),"lifecycle_binding_changed")
    check(io.identity()==reader.b["process"],"process_identity_changed")
    ended=reader.clock()
    check(0<=ended-started<=200,"lifecycle_expired")
    return ((obj,native),{"status":"candidate_observed","phase":phase,
                         "loaded":loaded,"result":result,"pause_key_count":count,
                         "sampled_ms":started,"validated_ms":ended,
                         "scope":"controller_lifecycle_not_navigation_scene"})
