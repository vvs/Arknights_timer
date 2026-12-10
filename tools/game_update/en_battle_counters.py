"""Bounded read-only EN counter candidates, independent of unit snapshot timing."""
import struct
from tools.game_update.en_observation_profile import PROFILE, OFFSET

FIELDS = ("dp","lives","deployment_limit","occupied_slots","available_slots",
          "finished","killed","valid_finished","valid_killed","valid_missed",
          "stone_stock")
STONE = "token_10064_wang_stone1"

class CounterError(ValueError):
    pass

def check(ok, reason):
    if not ok:
        raise CounterError(reason)

def obscured_int(raw):
    if len(raw)!=20 or raw[8]!=1 or raw[16] not in (0,1):
        return None
    key,hidden=struct.unpack_from("<II",raw)
    if not key:
        return None
    bits=key^hidden
    if raw[16] and bits!=struct.unpack_from("<I",raw,12)[0]:
        return None
    return bits-(1<<32) if bits&(1<<31) else bits

def collect(io, controller, scheduler, static, guards, expected, clock):
    o=PROFILE["counter_candidate_fields"]
    started=clock()
    roots=dict(zip(guards,expected))
    names={}
    def remember(addr,size):
        req=(addr,size)
        if req not in roots:
            roots[req]=io.read(addr,size)
        return roots[req]
    def ptr(addr):
        return struct.unpack("<Q",remember(addr,8))[0]
    def identity(addr,name=None,namespace=None):
        check(addr!=0,"counter_null_object")
        klass=ptr(addr)
        if klass not in names:
            names[klass]=io.class_identity(klass)
        found=names[klass]
        check(name is None or found[0]==name,"counter_class_mismatch")
        check(namespace is None or found[1]==namespace,"counter_namespace_mismatch")
        return found
    def integer(addr):
        return struct.unpack("<i",remember(addr,4))[0]
    def array(addr,name,namespace,limit):
        identity(addr,name,namespace)
        n=struct.unpack("<Q",remember(addr+24,8))[0]
        check(n<=limit,"counter_array_limit")
        return n
    side=integer(controller+o["player_side"])
    check(0<=side<=16,"counter_side_invalid")
    def side_entry(table,kind,allow_empty=False):
        identity(table,"ListDict`2","Torappu")
        items,n,version=struct.unpack("<Qii",remember(table+16,16))
        cap=array(items,"KeyValuePair`2[]","System.Collections.Generic",4096)
        check(0<=n<=16 and n<=cap,"counter_table_size")
        if n==0:
            check(allow_empty and kind=="plain","counter_table_size")
            # An initialized, guarded empty active-character count table
            # contains no active characters on any side. This narrow
            # candidate is distinct from an absent key in a nonempty table.
            return None
        stride={"pointer":16,"obscured":24,"plain":8}[kind]
        keys=[integer(items+32+i*stride) for i in range(n)]
        check(len(set(keys))==len(keys) and side in keys,"counter_side_missing")
        return items+32+keys.index(side)*stride+(8 if kind=="pointer" else 4)
    def read_string(addr):
        identity(addr,"String","System")
        n=integer(addr+OFFSET["string_length"])
        check(0<n<=96,"counter_string_length")
        return remember(addr+OFFSET["string_data"],n*2).decode("utf-16-le")
    requests={}
    errors={}
    empty_active_count=False
    def bind(name,fn):
        # A missing optional source must not discard other counter sources.
        nonlocal empty_active_count
        previous = dict(roots)
        try:
            request=fn()
            if request is None:
                check(name=="occupied_slots","counter_source_unavailable")
                empty_active_count=True
            else:
                requests[name]=request
        except (ValueError,KeyError,IndexError,struct.error,RuntimeError) as exc:
            roots.clear()
            roots.update(previous)
            errors[name]=str(exc) if isinstance(exc,CounterError) else "counter_source_unavailable"
    def cost():
        manager=ptr(controller+o["cost_manager"])
        identity(manager,"BattleCostManager","Torappu.Battle")
        check(ptr(manager+o["cost_owner"])==controller,"cost_owner_mismatch")
        status=ptr(side_entry(ptr(manager+o["cost_table"]),"pointer"))
        identity(status,"CostStatus","Torappu.Battle")
        return (status+o["cost_value"],20,"encoded")
    bind("dp",cost)
    bind("lives",lambda:(side_entry(ptr(controller+o["life_table"]),"obscured"),20,"encoded"))
    bind("deployment_limit",lambda:(side_entry(ptr(controller+o["limit_table"]),"obscured"),20,"encoded"))
    def active_count():
        manager=ptr(controller+o["unit_manager"])
        identity(manager,"UnitManager","Torappu.Battle")
        entry=side_entry(ptr(manager+o["active_count_table"]),"plain",allow_empty=True)
        return None if entry is None else (entry,4,"plain")
    bind("occupied_slots",active_count)
    for name in ("finished","killed","valid_finished","valid_killed","valid_missed"):
        requests[name]=(scheduler+o[name],20,"encoded")
    def stone():
        deck=ptr(side_entry(ptr(controller+o["deck_table"]),"pointer"))
        identity(deck,"Deck","Torappu.Battle")
        check(integer(deck+o["deck_side"])==side,"deck_side_mismatch")
        cards=ptr(deck+o["deck_cards"])
        n=array(cards,"Card[]","",128)
        matches=[]
        for i in range(n):
            card=ptr(cards+32+i*8)
            if not card: continue
            name,ns=identity(card)
            if (name,ns)!=("TokenCard",""):continue
            check(ptr(card+o["card_deck"])==deck,"card_deck_mismatch")
            data=ptr(card+o["card_data"])
            identity(data,"BattleCharacterData","Torappu.Battle")
            if read_string(ptr(data+o["data_id"]))!=STONE:continue
            check(remember(data+o["data_is_token"],1)==b"\x01","stone_token_flag")
            check(remember(card+o["card_infinite"],1)==b"\x00","stone_infinite_or_unknown")
            matches.append(card)
        check(len(matches)==1,"stone_card_missing_or_ambiguous")
        return matches[0]+o["card_remaining"],4,"plain"
    bind("stone_stock",stone)
    f=(static+OFFSET["clock_frame"],4)
    values_req=[(a,n) for a,n,_ in requests.values()]
    req=[f]+list(roots)+values_req+[f]
    check(len(req)<=getattr(io,"max_batch",64),"counter_batch_limit")
    raw=io.read_many(req)
    check(len(raw)==len(req) and raw[0]==raw[-1],"counter_frame_changed")
    check(raw[1:1+len(roots)]==list(roots.values()),"counter_binding_changed")
    result={name:{"state":"unavailable","reason":errors.get(name,"counter_not_confirmed")} for name in FIELDS}
    for (name,(_,_,encoding)),value in zip(requests.items(),raw[1+len(roots):-1]):
        v=obscured_int(value) if encoding=="encoded" else struct.unpack("<i",value)[0]
        if v is not None and 0<=v<=10000:
            result[name]={"state":"candidate","value":v}
        else:
            result[name]={"state":"unavailable","reason":"counter_invalid_value"}
    if empty_active_count:
        result["occupied_slots"]={"state":"candidate","value":0,
                                  "scope":"guarded_empty_active_count_table"}
    limit=result["deployment_limit"].get("value")
    occupied=result["occupied_slots"].get("value")
    if limit is not None and occupied is not None and 0<=occupied<=limit:
        scope=("limit_minus_guarded_empty_active_count_table" if empty_active_count
               else "limit_minus_active_count_unverified")
        result["available_slots"]={"state":"candidate","value":limit-occupied,"scope":scope}
    ended=clock()
    check(0<=ended-started<=200,"counter_sample_expired")
    return {"status":"candidate_observed","frame":struct.unpack("<I",raw[0])[0],
            "sampled_ms":started,"validated_ms":ended,"fields":result,
            "scope":"independently_frame_guarded_counter_candidates"}
