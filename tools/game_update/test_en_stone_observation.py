"""Synthetic known-layout tests; no device access."""
import struct
import unittest

from tools.game_update.en_observation_profile import OFFSET, PROFILE
from tools.game_update.en_stone_observation import collect, StoneReadError


def q(n):
    return struct.pack("<Q", n)


def i(n):
    return struct.pack("<i", n)


class Fixture:
    def __init__(self):
        self.data = {}
        self.classes = {}
        self.objects = {}
        self.next = 0x10000
        self.max_batch = 512
        self.time = 0
        self.change = None
        self.controller = self.alloc("BattleController", "Torappu.Battle")
        self.static = 0x5000
        self.slot = 0x6000
        self.frame = (self.static + OFFSET["clock_frame"], 4)
        self.put(self.frame[0], i(10))
        self.put(self.slot, q(self.controller))
        self.guards = [(self.slot, 8)]
        self.expected = [q(self.controller)]
        self.stage_requests = [self.frame, self.frame]
        self.o = PROFILE["stone_candidate_fields"]

        m = self.alloc("Map", "Torappu.Battle")
        tiles = self.alloc("Tiles2D", "")
        ta = self.array("Tile[]", "Torappu.Battle", 88)
        self.put(self.controller + self.o["controller_map"], q(m))
        self.put(m + self.o["map_tiles"], q(tiles))
        self.put(tiles + self.o["tiles_header"], struct.pack("<Qii", ta, 11, 8))
        env = self.alloc("GlobalEnvSystemController", "Torappu.Battle")
        system = self.alloc("GlobalEnvSystem", "Torappu.Battle")
        name = self.string("env_043_stone_trigger")
        registry = self.dictionary([(name, system)])
        self.put(self.controller + self.o["controller_environment"], q(env))
        self.put(env + self.o["environment_registry"], q(registry))
        self.put(system + self.o["environment_id"], q(name))
        manager = self.alloc("WangStoneTriggerManager", "Torappu.Battle")
        managers = self.array("EnvManager[]", "", 1, [manager])
        self.put(system + self.o["environment_managers"], q(managers))
        maps = [self.alloc("StoneTriggerMap", "") for _ in range(3)]
        backing = self.array("StoneTriggerMap[]", "", 4, maps)
        ls = self.alloc("List`1", "System.Collections.Generic")
        self.put(ls + self.o["list_items"], struct.pack("<Qii", backing, 3, 1))
        self.put(manager + self.o["manager_maps"], q(ls))
        for kind, a in enumerate(maps):
            self.put(a + self.o["map_stone_type"], i(kind))
        self.stones = maps[2]
        self.set_stones([(3, 0, True, True), (2, 6, False, False)])

    def alloc(self, name, ns):
        addr = self.next
        self.next += 0x1000
        klass = self.next
        self.next += 0x1000
        self.classes[klass] = (name, ns)
        self.put(addr, q(klass))
        return addr

    def put(self, addr, raw):
        for index, value in enumerate(raw):
            self.data[addr+index] = value

    def read(self, addr, size):
        return bytes(self.data[addr+i] for i in range(size))

    def read_many(self, req):
        if self.change:
            self.change()
        return [self.read(*r) for r in req]

    def class_identity(self, klass):
        return self.classes[klass]

    def clock(self):
        self.time += 1
        return self.time

    def array(self, name, ns, length, values=()):
        a = self.alloc(name, ns)
        self.put(a + self.o["array_length"], q(length))
        self.put(a + self.o["array_items"], b"".join(q(v) for v in values))
        return a

    def dictionary(self, entries, freed=False):
        a = self.alloc("Dictionary`2", "System.Collections.Generic")
        backing = self.array("Entry[]", "", max(4, len(entries)+1))
        raw = b"".join(struct.pack("<iiQQ", j, -1, k, v)
                       for j, (k, v) in enumerate(entries))
        if freed:
            raw += struct.pack("<iiQQ", -1, -1, 0, 0)
        self.put(backing + self.o["array_items"], raw)
        self.put(a + self.o["dictionary_entries"],
                 struct.pack("<Qiiii", backing, len(entries)+int(freed),
                             len(entries) if freed else -1, int(freed), 1))
        return a

    def string(self, value):
        a = self.alloc("String", "System")
        self.put(a + OFFSET["string_length"], i(len(value)))
        self.put(a + OFFSET["string_data"], value.encode("utf-16-le"))
        return a

    def set_stones(self, records, freed=False):
        entries = []
        self.info = []
        for r, c, origin, trigger in records:
            a = self.alloc("StoneInfo", "")
            self.info.append(a)
            self.put(a+self.o["info_triggered"], struct.pack("<B3xiiB", trigger, r, c, origin))
            entries.append((struct.unpack("<Q", struct.pack("<ii", r, c))[0], a))
        self.dictionary_addr = self.dictionary(entries, freed)
        self.put(self.stones+self.o["map_dictionary"], q(self.dictionary_addr))

    def sample(self):
        return collect(self, self.controller, self.static, self.guards,
                       self.expected, self.clock, reader_session_id="reader",
                       battle_id="battle", stage_requests=self.stage_requests)


class StoneReaderTests(unittest.TestCase):
    def test_positions_origins_flags_and_frame(self):
        f = Fixture()
        r = f.sample()
        self.assertEqual(r["frame"], 10)
        self.assertEqual(r["dimensions"]["rows"], 8)
        self.assertEqual(r["dimensions"]["cols"], 11)
        self.assertEqual(r["records"], [
            {"tile":{"row":3,"col":0},"origin":"manual","triggered":True},
            {"tile":{"row":2,"col":6},"origin":"generated","triggered":False}])
        self.assertEqual(r["coverage"], "partial_registry")
        self.assertEqual(r["reader_session_id"], "reader")
        self.assertEqual(r["battle_id"], "battle")

    def test_empty_initialized_registry(self):
        f = Fixture()
        f.set_stones([])
        self.assertEqual(f.sample()["records"], [])

    def test_deleted_entry_ignored(self):
        f = Fixture()
        f.set_stones([(3,0,True,False)], freed=True)
        self.assertEqual(len(f.sample()["records"]), 1)

    def test_key_and_record_must_agree(self):
        f = Fixture()
        f.put(f.info[0]+f.o["info_triggered"],struct.pack("<B3xiiB",1,4,0,1))
        with self.assertRaisesRegex(StoneReadError, "stone_key_position_mismatch"):
            f.sample()

    def test_duplicate_key(self):
        f = Fixture()
        f.set_stones([(3,0,True,False),(3,0,False,True)])
        with self.assertRaisesRegex(StoneReadError,"stone_dictionary_membership"):
            f.sample()

    def test_invalid_flag(self):
        f = Fixture()
        f.put(f.info[0]+f.o["info_triggered"], bytes([2]))
        with self.assertRaisesRegex(StoneReadError,"stone_flag_invalid"):
            f.sample()

    def test_changed_membership_rejected(self):
        f = Fixture()
        f.change = lambda: f.put(f.info[0]+f.o["info_triggered"], bytes([0]))
        with self.assertRaisesRegex(StoneReadError,"stone_binding_changed"):
            f.sample()

    def test_confirmation_budget(self):
        f = Fixture()
        f.max_batch = 4
        with self.assertRaisesRegex(StoneReadError,"stone_confirmation_budget"):
            f.sample()


if __name__ == "__main__":
    unittest.main()
