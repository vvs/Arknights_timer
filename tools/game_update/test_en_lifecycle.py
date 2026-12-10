"""Synthetic controller transitions; no device access."""
import unittest
from unittest.mock import patch
from tools.game_update.en_live_reader import Reader
from tools.game_update.en_observation_profile import PROFILE, OFFSET
from tools.game_update.test_en_live_reader import FixtureIO, Clock, q, i

class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.io=FixtureIO()
        self.o=PROFILE["lifecycle_candidate_fields"]
        self.bc=0x7000
        self.set_state(2)
        self.io.blocks[self.bc+self.o["loaded"],1]=bytes([1])
        self.set_result(0)
        self.io.blocks[self.bc+self.o["pause_state"],8]=q(0xd000)
        for obj,klass,name,ns in (
            (0xd000,0xd800,"EnableStateWithKey`1","Torappu"),
            (0xe000,0xe800,"ListSet`1","Torappu"),
            (0xf000,0xf800,"List`1","System.Collections.Generic")):
            self.io.blocks[obj,8]=q(klass)
            self.io.classes[klass]=(name,ns)
        self.io.blocks[0xd000+self.o["pause_keys"],8]=q(0xe000)
        self.io.blocks[0xe000+self.o["listset_items"],8]=q(0xf000)
        self.set_pause(0)
        self.clock=Clock()
        self.clock.step=1
        self.reader=Reader(self.io,self.io.b,self.clock,lifecycle=True)

    def set_state(self,state):
        self.io.blocks[self.bc+OFFSET["controller_state"],4]=i(state)

    def set_result(self,result):
        self.io.blocks[self.bc+self.o["result"],4]=i(result)

    def set_pause(self,count):
        self.io.blocks[0xf000+self.o["list_count"],4]=i(count)

    def test_prepared_active_paused_resumed_finished_next(self):
        self.set_state(1)
        a=self.reader.sample()
        self.assertEqual(a["lifecycle_observation"]["phase"],"preparing")
        self.assertEqual(a["stage"],{})
        self.set_state(2)
        b=self.reader.sample()
        self.assertEqual(b["status"],"observed")
        self.assertEqual(b["lifecycle_observation"]["phase"],"playing")
        self.set_pause(1)
        c=self.reader.sample()
        self.assertEqual(c["lifecycle_observation"]["phase"],"paused")
        self.assertEqual(c["battle_id"],b["battle_id"])
        self.set_pause(0)
        d=self.reader.sample()
        self.assertEqual(d["lifecycle_observation"]["phase"],"playing")
        self.assertEqual(d["battle_id"],b["battle_id"])
        self.set_state(3)
        self.set_result(1)
        e=self.reader.sample()
        self.assertEqual(e["lifecycle_observation"]["phase"],"finished")
        self.assertEqual(e["lifecycle_observation"]["result"],"win")
        self.assertEqual(e["stage"],{})
        self.assertIsNone(e["battle_id"])
        self.io.blocks[0x6000,8]=q(0)
        f=self.reader.sample()
        self.assertEqual(f["lifecycle_observation"]["phase"],"outside_battle")
        self.assertEqual(f["collections"],{})
        self.io.blocks[0x6000,8]=q(self.bc)
        self.set_state(2);self.set_result(0);self.io.set_clock(10)
        g=self.reader.sample()
        self.assertEqual(g["status"],"observed")
        self.assertNotEqual(b["battle_id"],g["battle_id"])

    def test_still_clock_is_not_pause(self):
        a,b=self.reader.sample(),self.reader.sample()
        self.assertEqual(a["stage"]["fixed_frame"],{**b["stage"]["fixed_frame"],"sampled_ms":a["stage"]["fixed_frame"]["sampled_ms"]})
        self.assertEqual(b["lifecycle_observation"]["phase"],"playing")

    def test_pause_unknown_not_false(self):
        self.set_pause(-1)
        a=self.reader.sample()
        self.assertEqual(a["status"],"observed")
        self.assertEqual(a["lifecycle_observation"]["phase"],"playing_pause_unknown")
        self.assertIsNone(a["lifecycle_observation"]["pause_key_count"])

    def test_transition_rejects_stale_snapshot(self):
        original=self.reader._sample
        def finish(started):
            row=original(started)
            self.set_state(3);self.set_result(1)
            return row
        with patch.object(self.reader,"_sample",side_effect=finish):
            a=self.reader.sample()
        self.assertEqual(a["reason"],"lifecycle_transition_during_sample")
        self.assertEqual(a["lifecycle_observation"]["phase"],"finished")
        self.assertEqual(a["stage"],{})
        self.assertNotIn("unit_observation",a)
        self.assertNotIn("counter_observation",a)

    def test_unstable_slot_not_outside_battle(self):
        self.io.blocks[0x6000,8]=q(0)
        def mutate(req,out):
            if (0x6000,8) in req:
                out[req.index((0x6000,8))]=q(self.bc)
        self.io.mutate=mutate
        a=self.reader.sample()
        self.assertEqual(a["status"],"unavailable")
        self.assertEqual(a["lifecycle_observation"]["reason"],"lifecycle_binding_changed")

    def test_invalid_enum_not_classified(self):
        self.set_state(99)
        a=self.reader.sample()
        self.assertEqual(a["lifecycle_observation"]["status"],"unavailable")
        self.assertEqual(a["lifecycle_observation"]["reason"],"lifecycle_state_invalid")

    def test_process_mismatch_not_outside_battle(self):
        self.io.process["pid"]+=1
        a=self.reader.sample()
        self.assertEqual(a["lifecycle_observation"]["status"],"unavailable")
        self.assertEqual(a["reason"],"process_identity_changed")

    def test_playing_with_terminal_result_not_published(self):
        self.set_result(1)
        a=self.reader.sample()
        self.assertEqual(a["lifecycle_observation"]["phase"],"finishing")
        self.assertEqual(a["stage"],{})
        self.assertIsNone(a["battle_id"])

    def test_playing_without_loaded_flag_not_published(self):
        self.io.blocks[self.bc+self.o["loaded"],1]=bytes([0])
        a=self.reader.sample()
        self.assertEqual(a["lifecycle_observation"]["phase"],"playing_not_loaded")
        self.assertEqual(a["stage"],{})

    def test_core_binding_must_match_lifecycle(self):
        original=self.reader._sample
        def wrong_binding(started):
            row=original(started)
            key,frame=self.reader.previous
            self.reader.previous=((0x1234,*key[1:]),frame)
            return row
        with patch.object(self.reader,"_sample",side_effect=wrong_binding):
            a=self.reader.sample()
        self.assertEqual(a["reason"],"lifecycle_transition_during_sample")
        self.assertEqual(a["stage"],{})

    def test_changed_scheduler_after_counter_discards_entire_row(self):
        self.reader.counters=True
        def changed(*args,**kwargs):
            self.io.blocks[self.bc+OFFSET["controller_scheduler"],8]=q(0x1234)
            return {"status":"candidate_observed","frame":660}
        with patch("tools.game_update.en_battle_counters.collect",side_effect=changed):
            a=self.reader.sample()
        self.assertEqual(a["reason"],"final_battle_binding_changed")
        self.assertEqual(a["stage"],{})
        self.assertNotIn("counter_observation",a)
        self.assertIsNone(a["battle_id"])

    def test_mid_sample_pause_resume_preserves_accepted_epoch(self):
        first=self.reader.sample()
        previous=self.reader.previous
        generation=self.reader.generation
        original=self.reader._sample
        for count in (1,0,1,0):
            def transition(started):
                row=original(started)
                self.set_pause(count)
                return row
            with patch.object(self.reader,"_sample",side_effect=transition):
                rejected=self.reader.sample()
            self.assertEqual(rejected["reason"],"lifecycle_transition_during_sample")
            self.assertEqual(rejected["stage"],{})
            self.assertEqual(rejected["collections"],{})
            self.assertIsNone(rejected["battle_id"])
            self.assertNotIn("unit_observation",rejected)
            self.assertNotIn("counter_observation",rejected)
            self.assertEqual(self.reader.previous,previous)
            self.assertEqual(self.reader.generation,generation)
            accepted=self.reader.sample()
            self.assertEqual(accepted["battle_id"],first["battle_id"])
            self.assertEqual(accepted["lifecycle_observation"]["phase"],
                             "paused" if count else "playing")

    def test_pause_transition_with_regressed_frame_resets_epoch(self):
        first=self.reader.sample()
        self.io.set_clock(10)
        original=self.reader._sample
        def transition(started):
            row=original(started)
            self.set_pause(1)
            return row
        with patch.object(self.reader,"_sample",side_effect=transition):
            rejected=self.reader.sample()
        self.assertEqual(rejected["reason"],"lifecycle_transition_during_sample")
        self.assertIsNone(self.reader.previous)
        self.assertNotEqual(first["battle_id"],self.reader.sample()["battle_id"])

    def test_pause_transition_then_real_exit_resets_epoch(self):
        first=self.reader.sample()
        original=self.reader._sample
        def transition(started):
            row=original(started)
            self.set_pause(1)
            return row
        with patch.object(self.reader,"_sample",side_effect=transition):
            self.reader.sample()
        self.io.blocks[0x6000,8]=q(0)
        self.assertEqual(self.reader.sample()["lifecycle_observation"]["phase"],
                         "outside_battle")
        self.io.blocks[0x6000,8]=q(self.bc)
        self.assertNotEqual(first["battle_id"],self.reader.sample()["battle_id"])

    def test_pause_transition_with_changed_core_resets_epoch(self):
        first=self.reader.sample()
        original=self.reader._sample
        def transition(started):
            row=original(started)
            key,frame=self.reader.previous
            self.reader.previous=((key[0],key[1],0x1234,key[3]),frame)
            self.set_pause(1)
            return row
        with patch.object(self.reader,"_sample",side_effect=transition):
            rejected=self.reader.sample()
        self.assertEqual(rejected["reason"],"lifecycle_transition_during_sample")
        self.assertIsNone(self.reader.previous)
        self.assertNotEqual(first["battle_id"],self.reader.sample()["battle_id"])
