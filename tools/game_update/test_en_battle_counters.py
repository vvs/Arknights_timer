"""Synthetic tests for the independently guarded counter domain."""
import struct
import unittest
from tools.game_update.en_battle_counters import collect, obscured_int, CounterError, STONE, FIELDS
from tools.game_update.en_observation_profile import PROFILE, OFFSET
from tools.game_update.en_live_reader import Unavailable
from tools.game_update.test_en_live_reader import q, i

def encoded(value, initialized=1, active=1, check_value=None, key=12345):
    raw=bytearray(20)
    bits=value & 0xffffffff
    struct.pack_into("<II",raw,0,key,key^bits)
    raw[8]=initialized
    struct.pack_into("<I",raw,12,bits if check_value is None else check_value)
    raw[16]=active
    return bytes(raw)

class Fixture:
    max_batch=512
    def __init__(self):
        self.data={}
        self.classes={}
        self.next=0x10000
        self.bc,self.scheduler,self.static=0x1000,0x2000,0x3000
        self.o=PROFILE["counter_candidate_fields"]
        self.data[self.bc+self.o["player_side"],4]=i(1)
        self.data[self.static+OFFSET["clock_frame"],4]=i(60)
        self.data[0x4000,8]=q(self.bc)
        self.tick=0
        self.mutate=None
        m=self.obj("BattleCostManager","Torappu.Battle")
        self.setptr(self.bc+self.o["cost_manager"],m)
        self.setptr(m+self.o["cost_owner"],self.bc)
        cost=self.obj("CostStatus","Torappu.Battle")
        self.dp=cost+self.o["cost_value"]
        self.data[self.dp,20]=encoded(12)
        self.setptr(m+self.o["cost_table"],self.table("pointer",cost))
        self.setptr(self.bc+self.o["life_table"],self.table("encoded",11))
        self.setptr(self.bc+self.o["limit_table"],self.table("encoded",7))
        um=self.obj("UnitManager","Torappu.Battle")
        self.setptr(self.bc+self.o["unit_manager"],um)
        self.setptr(um+self.o["active_count_table"],self.table("plain",5))
        for name,value in (("finished",4),("killed",3),("valid_finished",4),("valid_killed",3),("valid_missed",1)):
            self.data[self.scheduler+self.o[name],20]=encoded(value)
        deck=self.obj("Deck","Torappu.Battle")
        self.setptr(self.bc+self.o["deck_table"],self.table("pointer",deck))
        self.data[deck+self.o["deck_side"],4]=i(1)
        self.cards=self.obj("Card[]","")
        self.setptr(deck+self.o["deck_cards"],self.cards)
        self.data[self.cards+24,8]=q(1)
        card=self.obj("TokenCard","")
        self.card=card
        self.setptr(self.cards+32,card)
        self.setptr(card+self.o["card_deck"],deck)
        self.data[card+self.o["card_remaining"],4]=i(6)
        self.data[card+self.o["card_infinite"],1]=bytes([0])
        data=self.obj("BattleCharacterData","Torappu.Battle")
        self.setptr(card+self.o["card_data"],data)
        self.data[data+self.o["data_is_token"],1]=bytes([1])
        self.string=self.obj("String","System")
        self.setptr(data+self.o["data_id"],self.string)
        self.set_string(STONE)
    def set_string(self,value):
        self.data[self.string+OFFSET["string_length"],4]=i(len(value))
        raw=value.encode("utf-16-le")
        self.data[self.string+OFFSET["string_data"],len(raw)]=raw
    def obj(self,name,ns):
        addr=self.next
        self.next+=0x1000
        self.setptr(addr,addr+0x800)
        self.classes[addr+0x800]=(name,ns)
        return addr
    def setptr(self,addr,value):
        self.data[addr,8]=q(value)
    def table(self,kind,value):
        table=self.obj("ListDict`2","Torappu")
        items=self.obj("KeyValuePair`2[]","System.Collections.Generic")
        self.data[table+16,16]=struct.pack("<Qii",items,2,0)
        self.data[items+24,8]=q(2)
        stride={"pointer":16,"encoded":24,"plain":8}[kind]
        self.data[items+32,4]=i(0)
        self.data[items+32+stride,4]=i(1)
        addr=items+32+stride+(8 if kind=="pointer" else 4)
        raw=q(value) if kind=="pointer" else encoded(value) if kind=="encoded" else i(value)
        self.data[addr,len(raw)]=raw
        return table
    def read(self,addr,size):
        if (addr,size) not in self.data:raise Unavailable("unmapped_read")
        return self.data[addr,size]
    def class_identity(self,k):
        return self.classes[k]
    def read_many(self,req):
        out=[self.read(*r) for r in req]
        if self.mutate:self.mutate(req,out)
        return out
    def clock(self):
        self.tick+=1
        return self.tick
    def sample(self):
        return collect(self,self.bc,self.scheduler,self.static,[(0x4000,8)],[q(self.bc)],self.clock)

class CounterTests(unittest.TestCase):
    def test_numeric_representation_and_invalid_values(self):
        self.assertEqual(obscured_int(encoded(0)),0)
        self.assertEqual(obscured_int(encoded(-4)),-4)
        for raw in (b"",encoded(1,initialized=0),encoded(1,active=2),encoded(1,check_value=0),encoded(1,key=0)):
            self.assertIsNone(obscured_int(raw))
    def test_all_fields_and_player_side_selection(self):
        d=Fixture().sample()
        self.assertEqual(d["frame"],60)
        self.assertEqual(set(d["fields"]),set(FIELDS))
        values={k:v["value"] for k,v in d["fields"].items()}
        self.assertEqual(values,dict(dp=12,lives=11,deployment_limit=7,occupied_slots=5,available_slots=2,finished=4,killed=3,valid_finished=4,valid_killed=3,valid_missed=1,stone_stock=6))
    def test_zero_inventory_is_not_missing_card(self):
        f=Fixture()
        f.data[f.card+f.o["card_remaining"],4]=i(0)
        self.assertEqual(f.sample()["fields"]["stone_stock"]["value"],0)
        f.set_string("token_other")
        self.assertEqual(f.sample()["fields"]["stone_stock"]["state"],"unavailable")
    def test_infinite_card_not_finite_stock(self):
        f=Fixture()
        f.data[f.card+f.o["card_infinite"],1]=bytes([1])
        self.assertEqual(f.sample()["fields"]["stone_stock"]["state"],"unavailable")
    def test_invalid_cost_keeps_other_fields(self):
        f=Fixture()
        f.data[f.dp,20]=encoded(12,check_value=0)
        x=f.sample()["fields"]
        self.assertEqual(x["dp"]["state"],"unavailable")
        self.assertEqual(x["lives"]["value"],11)
    def test_missing_optional_source(self):
        f=Fixture()
        f.setptr(f.bc+f.o["cost_manager"],0)
        x=f.sample()["fields"]
        self.assertEqual(x["dp"]["state"],"unavailable")
        self.assertEqual(x["stone_stock"]["value"],6)
    def test_frame_change_rejected(self):
        f=Fixture()
        f.mutate=lambda req,out:out.__setitem__(-1,i(61))
        with self.assertRaisesRegex(CounterError,"counter_frame_changed"):f.sample()
    def test_binding_change_rejected(self):
        f=Fixture()
        f.mutate=lambda req,out:out.__setitem__(1,q(0))
        with self.assertRaisesRegex(CounterError,"counter_binding_changed"):f.sample()
    def test_frame_bound(self):
        f=Fixture()
        f.max_batch=1
        with self.assertRaisesRegex(CounterError,"counter_batch_limit"):f.sample()

    def active_count_table(self,f):
        um=struct.unpack("<Q",f.data[f.bc+f.o["unit_manager"],8])[0]
        table=struct.unpack("<Q",f.data[um+f.o["active_count_table"],8])[0]
        items=struct.unpack_from("<Q",f.data[table+16,16])[0]
        return table,items

    def test_initialized_empty_active_count_table(self):
        f=Fixture()
        table,items=self.active_count_table(f)
        f.data[table+16,16]=struct.pack("<Qii",items,0,0)
        x=f.sample()["fields"]
        self.assertEqual(x["occupied_slots"],{"state":"candidate","value":0,
                                             "scope":"guarded_empty_active_count_table"})
        self.assertEqual(x["available_slots"]["value"],7)
        self.assertEqual(x["available_slots"]["scope"],"limit_minus_guarded_empty_active_count_table")

    def test_missing_side_in_nonempty_table_not_zero(self):
        f=Fixture()
        table,items=self.active_count_table(f)
        f.data[table+16,16]=struct.pack("<Qii",items,1,0)
        x=f.sample()["fields"]
        self.assertEqual(x["occupied_slots"]["state"],"unavailable")
        self.assertEqual(x["occupied_slots"]["reason"],"counter_side_missing")
        self.assertEqual(x["available_slots"]["state"],"unavailable")

    def test_empty_active_count_table_guard_must_stay_stable(self):
        f=Fixture()
        table,items=self.active_count_table(f)
        f.data[table+16,16]=struct.pack("<Qii",items,0,0)
        def mutate(req,out):
            if (table+16,16) in req:
                out[req.index((table+16,16))]=struct.pack("<Qii",items,1,1)
        f.mutate=mutate
        with self.assertRaisesRegex(CounterError,"counter_binding_changed"):
            f.sample()

    def test_malformed_empty_table_does_not_imply_zero(self):
        f=Fixture()
        table,items=self.active_count_table(f)
        f.data[table+16,16]=struct.pack("<Qii",items,-1,0)
        self.assertEqual(f.sample()["fields"]["occupied_slots"]["state"],"unavailable")
        f.data[table+16,16]=struct.pack("<Qii",0,0,0)
        self.assertEqual(f.sample()["fields"]["occupied_slots"]["state"],"unavailable")
