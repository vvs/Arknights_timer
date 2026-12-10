import struct
import unittest

from tools.game_update.en_unit_observation import collect, UnitReadError
from tools.game_update.en_observation_profile import OFFSET, PROFILE


def q(n):
    return struct.pack("<Q", n)


def i(n):
    return struct.pack("<i", n)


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
        self.setptr(0x8000+o["character_root_tile"],addresses[4])
        self.setptr(0x8100+o["character_root_tile"],addresses[5])
        self.setptr(0x8200+o["enemy_current_tile"],addresses[2])
        self.setptr(0x8300+o["enemy_current_tile"],0)

    def collect(self,tiles=False):
        return collect(self,self.controller,self.slot,self.static,
                       [(self.slot,8)],[q(self.controller)],self.clock,tiles=tiles)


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

    def test_collection_root_change_rejected(self):
        f=Fixture()
        f.change=lambda: f.setptr(f.slot,0x9999)
        with self.assertRaisesRegex(UnitReadError,"unit_binding_changed"):
            f.collect()


if __name__ == "__main__":
    unittest.main()
