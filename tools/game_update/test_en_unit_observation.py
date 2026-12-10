import struct
import unittest

from tools.game_update.en_unit_observation import collect, UnitReadError, decode_obscured_fp
from tools.game_update.en_observation_profile import OFFSET, PROFILE


def q(n):
    return struct.pack("<Q", n)


def i(n):
    return struct.pack("<i", n)


def numeric_fixture(value, initialized=1, active=1, check_value=None):
    raw=bytearray(40)
    bits=round(value*(1<<32)) & ((1<<64)-1)
    key=0x123456789abcdef0
    struct.pack_into("<QQ",raw,0,key,key^bits)
    raw[16]=initialized
    struct.pack_into("<Q",raw,24,bits if check_value is None else check_value)
    raw[32]=active
    return bytes(raw)


class Fixture:
    def __init__(self):
        self.data = {}
        self.classes = {}
        self.clock_value = 0
        self.change = None
        self.o = {k:v["offset"] for k,v in PROFILE["unit_candidate_fields"].items()}
        self.controller = 0x1000
        self.manager = 0x2000
        self.static = 0x3000
        self.slot = 0x4000
        self.data[self.slot,8] = q(self.controller)
        self.data[self.static+OFFSET["clock_frame"],4] = i(10)
        self.setptr(self.controller+self.o["controller_unit_manager"],self.manager)
        self.object(self.manager,0x5100,("UnitManager","Torappu.Battle"))
        self.container("manager_characters",0x6000,0x7000,[0x8000,0x8100])
        self.container("manager_enemies",0x6100,0x7100,[0x8200,0x8300])
        self.entity(0x8000,0x5200,"Character","char_fixture")
        self.entity(0x8100,0x5300,"Token","token_fixture")
        self.setptr(0x5300+OFFSET["class_parent"],0x5200)
        self.entity(0x8200,0x5400,"Enemy","enemy_fixture")
        self.entity(0x8300,0x5400,"Enemy","enemy_fixture")

    def setptr(self,addr,value):
        self.data[addr,8] = q(value)

    def object(self,addr,klass,name):
        self.setptr(addr,klass)
        self.classes[klass] = name

    def container(self,field,container,array,members):
        o=self.o
        self.setptr(self.manager+o[field],container)
        self.object(container,0x5500,("UnorderedArray`1","Torappu"))
        self.setptr(container+o["unordered_items"],array)
        self.data[container+o["unordered_count"],4]=i(len(members))
        self.object(array,0x5600,("Unit[]","Torappu.Battle"))
        self.data[array+o["array_length"],8]=q(32)
        if members:
            self.data[array+o["array_items"],8*len(members)]=b"".join(q(x) for x in members)

    def entity(self,addr,klass,name,id):
        self.object(addr,klass,(name,"Torappu.Battle"))
        string = addr+0x10000
        self.setptr(addr+self.o["entity_id"],string)
        self.object(string,0x5700,("String","System"))
        raw=id.encode("utf-16-le")
        self.data[string+OFFSET["string_length"],4]=i(len(id))
        self.data[string+OFFSET["string_data"],len(raw)]=raw

    def read(self,addr,size):
        return self.data[addr,size]

    def read_many(self,req):
        if self.change:
            self.change()
        return [self.read(*r) for r in req]

    def class_identity(self,k):
        return self.classes[k]

    def clock(self):
        self.clock_value+=10
        return self.clock_value

    def add_map(self):
        o=self.o
        self.setptr(self.controller+o["controller_map"],0x9000)
        self.object(0x9000,0x9100,("Map","Torappu.Battle"))
        self.setptr(0x9000+o["map_tiles"],0x9200)
        self.object(0x9200,0x9300,("Tiles2D","Torappu"))
        self.data[0x9200+o["tiles_header"],16]=struct.pack("<Qii",0x9400,3,2)
        self.object(0x9400,0x9500,("Tile[]","Torappu.Battle"))
        self.data[0x9400+o["array_length"],8]=q(6)
        addresses=[0xa000+i*0x100 for i in range(6)]
        self.data[0x9400+o["array_items"],48]=b"".join(q(a) for a in addresses)
        for a in addresses:
            self.object(a,0x9600,("Tile","Torappu.Battle"))
            self.setptr(a+o["tile_graphic"],0)
        self.setptr(0x8000+o["character_root_tile"],addresses[4])
        self.setptr(0x8100+o["character_root_tile"],addresses[5])
        self.setptr(0x8200+o["enemy_current_tile"],addresses[2])
        self.setptr(0x8300+o["enemy_current_tile"],0)

    def add_details(self):
        for addr,field in ((0x8000,"character_created"),(0x8100,"character_created"),
                           (0x8200,"enemy_created"),(0x8300,"enemy_created")):
            self.data[addr+self.o[field],8]=struct.pack("<q",1<<30)
            self.data[addr+self.o["entity_respawn_count"],4]=i(0)
            self.data[addr+self.o["entity_hp"],8]=struct.pack("<q",100<<32)
        for addr in (0x8200,0x8300):
            self.data[addr+self.o["enemy_previous_position"],8]=struct.pack("<ff",1.25,2.5)

    def add_attributes(self):
        for addr in (0x8000,0x8100,0x8200,0x8300):
            for field,value in (("entity_direction",3),("entity_finish_reason",0),("entity_max_sp",25)):
                self.data[addr+self.o[field],4]=i(value)
            self.data[addr+self.o["entity_located"],1]=b"\x01"

    def add_cached_stats(self):
        for index,member in enumerate((0x8000,0x8100,0x8200,0x8300)):
            self.data[member+self.o["entity_sp"],40]=numeric_fixture(12.5)
            attr,array=0x20000+index*0x1000,0x30000+index*0x1000
            self.setptr(member+self.o["entity_attributes"],attr)
            self.object(attr,0x5900,("Attributes","Torappu.Battle"))
            self.setptr(attr+self.o["attributes_cached"],array)
            self.data[attr+self.o["attributes_dirty_mask"],8]=q(0)
            self.object(array,0x5a00,("ObscuredFP[]","Torappu"))
            self.data[array+self.o["array_length"],8]=q(38)
            for i,value in enumerate((200,30,20,5,8,2,1,100,1.05)):
                self.data[array+self.o["array_items"]+i*40,40]=numeric_fixture(value)

    def collect(self,tiles=False,details=False,scope="test-epoch",attributes=False,stage_requests=(),cached_stats=False):
        return collect(self,self.controller,self.slot,self.static,
                       [(self.slot,8)],[q(self.controller)],self.clock,tiles=tiles,
                       details=details,identity_scope_key=scope,attributes=attributes,stage_requests=stage_requests,cached_stats=cached_stats)


class UnitObservationTests(unittest.TestCase):
    def test_duplicates_and_token_preserved(self):
        f=Fixture()
        x=f.collect()
        self.assertEqual(x["status"],"candidate_observed")
        self.assertEqual(x["identity_scope"],"sample_only")
        self.assertEqual(x["collections"]["allies"]["entities"][1]["type_id"],"token_fixture")
        enemies=x["collections"]["enemies"]
        self.assertEqual(enemies["count"],2)
        self.assertEqual([e["type_id"] for e in enemies["entities"]],["enemy_fixture"]*2)
        self.assertNotEqual(enemies["entities"][0]["sample_member_index"],enemies["entities"][1]["sample_member_index"])

    def test_empty_collection(self):
        f=Fixture()
        f.container("manager_enemies",0x6100,0x7100,[])
        x=f.collect()["collections"]["enemies"]
        self.assertEqual(x["count"],0)
        self.assertEqual(x["entities"],[])
        self.assertEqual(x["membership"],"complete")

    def test_duplicate_pointer_rejected(self):
        f=Fixture()
        f.container("manager_enemies",0x6100,0x7100,[0x8200,0x8200])
        with self.assertRaisesRegex(UnitReadError,"unit_membership_invalid"):
            f.collect()

    def test_invalid_capacity_rejected(self):
        f=Fixture()
        f.data[0x7100+f.o["array_length"],8]=q(1)
        with self.assertRaisesRegex(UnitReadError,"unit_array_capacity_invalid"):
            f.collect()

    def test_changed_member_count_rejected(self):
        f=Fixture()
        f.change=lambda: f.data.__setitem__((0x6100+f.o["unordered_count"],4),i(1))
        with self.assertRaisesRegex(UnitReadError,"unit_binding_changed"):
            f.collect()

    def test_frame_change_rejected(self):
        f=Fixture()
        f.change=lambda: f.data.__setitem__((f.static+OFFSET["clock_frame"],4),i(11))
        with self.assertRaisesRegex(UnitReadError,"unit_frame_changed"):
            f.collect()

    def test_wrong_token_ancestor_not_decoded(self):
        f=Fixture()
        f.setptr(0x5300+OFFSET["class_parent"],0x5300)
        a=f.collect()["collections"]["allies"]
        self.assertEqual(a["identity_coverage"],"partial")
        self.assertNotIn("type_id",a["entities"][1])

    def test_live_map_membership_candidate_tiles(self):
        f=Fixture();f.add_map()
        x=f.collect(tiles=True)
        self.assertEqual(x["map_dimensions"]["rows"],2)
        self.assertEqual(x["map_dimensions"]["cols"],3)
        self.assertEqual(x["collections"]["allies"]["entities"][0]["tile_candidate"],{"row":1,"col":1})
        self.assertEqual(x["collections"]["allies"]["entities"][1]["tile_candidate"],{"row":1,"col":2})
        self.assertEqual(x["collections"]["enemies"]["entities"][0]["tile_candidate"],{"row":0,"col":2})
        self.assertIsNone(x["collections"]["enemies"]["entities"][1]["tile_candidate"])

    def test_map_array_length_rejected(self):
        f=Fixture();f.add_map()
        f.data[0x9400+f.o["array_length"],8]=q(5)
        with self.assertRaisesRegex(UnitReadError,"map_array_length_mismatch"):
            f.collect(tiles=True)

    def test_duplicate_map_tile_rejected(self):
        f=Fixture();f.add_map()
        f.data[0x9400+f.o["array_items"],48]=q(0xa000)*6
        with self.assertRaisesRegex(UnitReadError,"map_tile_membership_invalid"):
            f.collect(tiles=True)

    def test_unmatched_tile_not_published(self):
        f=Fixture();f.add_map()
        f.setptr(0x8200+f.o["enemy_current_tile"],0xffff)
        x=f.collect(tiles=True)
        self.assertIsNone(x["collections"]["enemies"]["entities"][0]["tile_candidate"])

    def test_changed_tile_pointer_rejected(self):
        f=Fixture();f.add_map()
        f.change=lambda: f.setptr(0x8000+f.o["character_root_tile"],0xa000)
        with self.assertRaisesRegex(UnitReadError,"unit_binding_changed"):
            f.collect(tiles=True)

    def test_id_only_mode_unchanged(self):
        f=Fixture()
        x=f.collect()
        self.assertNotIn("map_dimensions",x)
        self.assertNotIn("tile_candidate",x["collections"]["allies"]["entities"][0])

    def test_details_distinguish_same_type_and_persist(self):
        f=Fixture();f.add_details()
        a=f.collect(details=True)["collections"]["enemies"]["entities"]
        self.assertNotEqual(a[0]["instance_candidate"],a[1]["instance_candidate"])
        self.assertEqual(a[0]["hp_candidate"],100)
        self.assertEqual(a[0]["created_time_candidate_s"],.25)
        self.assertEqual(a[0]["previous_position_candidate"]["x"],1.25)
        f.data[0x8200+f.o["entity_hp"],8]=struct.pack("<q",90<<32)
        b=f.collect(details=True)["collections"]["enemies"]["entities"]
        self.assertEqual(a[0]["instance_candidate"],b[0]["instance_candidate"])
        self.assertEqual(b[0]["hp_candidate"],90)

    def test_identity_changes_on_epoch_creation_and_respawn(self):
        f=Fixture();f.add_details()
        def instance(scope="test-epoch"):
            return f.collect(details=True,scope=scope)["collections"]["enemies"]["entities"][0]["instance_candidate"]
        a=instance()
        self.assertNotEqual(a,instance("next-epoch"))
        f.data[0x8200+f.o["enemy_created"],8]=struct.pack("<q",1<<31)
        b=instance()
        self.assertNotEqual(a,b)
        f.data[0x8200+f.o["entity_respawn_count"],4]=i(1)
        self.assertNotEqual(b,instance())

    def test_invalid_plain_fields_unavailable(self):
        f=Fixture();f.add_details()
        f.data[0x8200+f.o["entity_hp"],8]=struct.pack("<q",-1)
        f.data[0x8200+f.o["enemy_previous_position"],8]=struct.pack("<ff",float("nan"),1)
        f.data[0x8200+f.o["entity_respawn_count"],4]=i(-1)
        x=f.collect(details=True)["collections"]["enemies"]["entities"][0]
        self.assertIsNone(x["hp_candidate"])
        self.assertIsNone(x["previous_position_candidate"])
        self.assertIsNone(x["instance_candidate"])

    def test_packed_frame_guard_rejects_changed_frame(self):
        f=Fixture();f.add_details();f.max_batch=512
        original=f.read_many
        def read_many(req):
            out=original(req)
            frame=(f.static+OFFSET["clock_frame"],4)
            if req[0]==frame and req[-1]==frame:
                out[-1]=i(11)
            return out
        f.read_many=read_many
        with self.assertRaisesRegex(UnitReadError,"unit_frame_changed"):
            f.collect(details=True)

    def test_packed_mutable_hp_read_in_confirmation(self):
        f=Fixture();f.add_details();f.max_batch=512
        f.change=lambda: f.data.__setitem__((0x8200+f.o["entity_hp"],8),struct.pack("<q",75<<32))
        x=f.collect(details=True)["collections"]["enemies"]["entities"][0]
        self.assertEqual(x["hp_candidate"],75)

    def test_graphic_coordinates_agree_or_disagree(self):
        f=Fixture();f.add_details();f.add_map()
        for idx in (2,4,5):
            tile=0xa000+idx*0x100
            graphic=0xc000+idx*0x100
            f.setptr(tile+f.o["tile_graphic"],graphic)
            f.object(graphic,0xd000,("TileGraphic","Torappu.Battle"))
            f.data[graphic+f.o["graphic_grid"],8]=struct.pack("<ii",*divmod(idx,3))
        x=f.collect(tiles=True,details=True)
        self.assertTrue(x["collections"]["allies"]["entities"][0]["tile_graphic_agreement"])
        f.data[0xc400+f.o["graphic_grid"],8]=struct.pack("<ii",0,0)
        x=f.collect(tiles=True,details=True)
        self.assertFalse(x["collections"]["allies"]["entities"][0]["tile_graphic_agreement"])

    def test_batched_discovery_matches_serial(self):
        f=Fixture();f.add_details();f.add_map()
        serial=f.collect(tiles=True,details=True)
        f.batch_discovery=True
        f.max_batch=512
        requests=[]
        original=f.read_many
        def read_many(req):
            requests.append(list(req))
            return original(req)
        f.read_many=read_many
        batch=f.collect(tiles=True,details=True)
        self.assertEqual(serial["collections"],batch["collections"])
        self.assertEqual(serial["map_dimensions"],batch["map_dimensions"])
        self.assertTrue(any(len(req)>1 for req in requests[:-1]))
        self.assertEqual(requests[-1][0],requests[-1][-1])

    def test_batched_discovery_rejects_changed_binding(self):
        f=Fixture();f.add_details();f.add_map()
        f.batch_discovery=True;f.max_batch=512
        original=f.read_many
        def read_many(req):
            frame=(f.static+OFFSET["clock_frame"],4)
            if req[0]==frame and req[-1]==frame:
                f.setptr(0x8000+f.o["character_root_tile"],0xa000)
            return original(req)
        f.read_many=read_many
        with self.assertRaisesRegex(UnitReadError,"unit_binding_changed"):
            f.collect(tiles=True,details=True)

    def test_plain_attributes_and_zero(self):
        f=Fixture();f.add_details();f.add_attributes()
        f.data[0x8200+f.o["entity_located"],1]=b"\x00"
        f.data[0x8200+f.o["entity_max_sp"],4]=i(0)
        x=f.collect(details=True,attributes=True)["collections"]["enemies"]["entities"][0]
        self.assertIs(x["located_candidate"],False)
        self.assertEqual(x["max_sp_candidate"],0)
        self.assertEqual(x["direction_code_candidate"],3)
        self.assertEqual(x["finish_reason_code_candidate"],0)

    def test_invalid_plain_attributes_remain_null(self):
        f=Fixture();f.add_details();f.add_attributes()
        f.data[0x8200+f.o["entity_located"],1]=b"\x02"
        f.data[0x8200+f.o["entity_max_sp"],4]=i(-1)
        f.data[0x8200+f.o["entity_direction"],4]=i(256)
        f.data[0x8200+f.o["entity_finish_reason"],4]=i(-1)
        x=f.collect(details=True,attributes=True)["collections"]["enemies"]["entities"][0]
        for field in ("located_candidate","max_sp_candidate","direction_code_candidate","finish_reason_code_candidate"):
            self.assertIsNone(x[field])

    def test_stage_requests_in_final_guarded_batch(self):
        f=Fixture();f.add_details();f.max_batch=512
        f.data[0x15000,4]=i(38)
        requests=[]
        original=f.read_many
        def read_many(req):
            requests.append(list(req))
            return original(req)
        f.read_many=read_many
        x=f.collect(details=True,stage_requests=[(0x15000,4)])
        self.assertEqual(x["_stage_confirmation"],[i(38)])
        self.assertEqual(requests[-1][-2],(0x15000,4))
        self.assertEqual(requests[-1][0],requests[-1][-1])

    def test_attributes_require_details(self):
        f=Fixture()
        with self.assertRaisesRegex(UnitReadError,"attributes_require_details"):
            f.collect(attributes=True)

    def test_encoded_numeric_fixture(self):
        for value in (0,12.5,-3.25,1431):
            self.assertEqual(decode_obscured_fp(numeric_fixture(value)),value)
        self.assertEqual(decode_obscured_fp(numeric_fixture(4,active=0,check_value=0)),4)

    def test_invalid_encoded_numeric_unavailable(self):
        for raw in (b"",numeric_fixture(1,initialized=0),numeric_fixture(1,initialized=2),
                    numeric_fixture(1,active=2),numeric_fixture(1,check_value=0)):
            self.assertIsNone(decode_obscured_fp(raw))

    def test_cached_combat_fields(self):
        f=Fixture();f.add_details();f.add_attributes();f.add_cached_stats()
        x=f.collect(details=True,attributes=True,cached_stats=True)["collections"]["allies"]["entities"][0]
        self.assertEqual(x["sp_candidate"],12.5)
        self.assertEqual(x["cached_attributes"]["max_hp_candidate"],200)
        self.assertEqual(x["cached_attributes"]["atk_candidate"],30)
        self.assertEqual(x["cached_attributes"]["block_count_candidate"],2)
        self.assertEqual(x["cached_attributes_status"],"candidate_cached")

    def test_dirty_cache_field_unavailable(self):
        f=Fixture();f.add_details();f.add_attributes();f.add_cached_stats()
        f.data[0x20000+f.o["attributes_dirty_mask"],8]=q(2)
        x=f.collect(details=True,attributes=True,cached_stats=True)["collections"]["allies"]["entities"][0]
        self.assertIsNone(x["cached_attributes"]["atk_candidate"])
        self.assertEqual(x["cached_attributes"]["def_candidate"],20)
        self.assertEqual(x["cached_attributes_status"],"partial_cached")

    def test_unrecognized_cache_array_unavailable(self):
        f=Fixture();f.add_details();f.add_attributes();f.add_cached_stats()
        f.classes[0x5a00]=("Unknown[]","Torappu")
        x=f.collect(details=True,attributes=True,cached_stats=True)["collections"]["allies"]["entities"][0]
        self.assertEqual(x["sp_candidate"],12.5)
        self.assertEqual(x["cached_attributes_status"],"unavailable")
        self.assertTrue(all(v is None for v in x["cached_attributes"].values()))

    def test_cached_stats_require_attributes(self):
        f=Fixture()
        with self.assertRaisesRegex(UnitReadError,"cached_stats_require_attributes"):
            f.collect(details=True,cached_stats=True)

    def test_collection_root_change_rejected(self):
        f=Fixture()
        f.change=lambda: f.setptr(f.slot,0x9999)
        with self.assertRaisesRegex(UnitReadError,"unit_binding_changed"):
            f.collect()


if __name__ == "__main__":
    unittest.main()
