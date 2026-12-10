import unittest
from tools.game_update.en_battlefield_inspector import normalize_record, build_payload, render

class InspectorTests(unittest.TestCase):
    def fixture(self):
        return {"sequence":1,"status":"observed","stage":{"level_resource_id":{"state":"current","value":"Test/Map"}},
                "unit_observation":{"status":"candidate_observed","frame":10,"collections":{
                  k:{"count":2,"membership":"complete","identity_coverage":"complete","entities":[
                    {"sample_member_index":i,"type_id":"unit","class_name":"Character"} for i in range(2)]}
                  for k in ("allies","enemies")}}}
    def catalog(self):
        return {"characters":{"unit":{"name":"Unit"}},"enemies":{}}
    def test_duplicates_and_no_positions(self):
        x=normalize_record(self.fixture(),{"test/map":{}},self.catalog())
        self.assertEqual(x["map"],"test/map")
        self.assertEqual(len(x["units"]["allies"]["members"]),2)
        self.assertIsNone(x["units"]["allies"]["members"][0]["position"])
    def test_unavailable_never_reuses_previous_data(self):
        r=self.fixture()
        r["unit_observation"]={"status":"unavailable","reason":"unit_frame_changed"}
        self.assertIsNone(normalize_record(r,{},self.catalog())["units"])
    def test_count_mismatch(self):
        r=self.fixture();r["unit_observation"]["collections"]["allies"]["count"]=3
        with self.assertRaises(ValueError):normalize_record(r,{},self.catalog())
    def test_html_script_escape(self):
        s=render({"records":[{"name":"</script><script>bad()</script>"}],"maps":{}},"fixture")
        self.assertNotIn("</script><script>bad()",s)
    def test_duplicate_observation_rejected(self):
        row=self.fixture()
        row["reader_session_id"]="session"
        with self.assertRaisesRegex(ValueError,"duplicate recording observation"):
            build_payload([row,row],{"levels":{}},self.catalog())
    def test_distinct_sessions_keep_same_sequence(self):
        a,b=self.fixture(),self.fixture()
        a["reader_session_id"]="a"
        b["reader_session_id"]="b"
        payload=build_payload([a,b],{"levels":{}},self.catalog())
        self.assertEqual([r["session"] for r in payload["records"]],["a","b"])
    def test_data_placeholder_not_replaced(self):
        s=render({"records":[{"name":"__DIGEST__"}],"maps":{}},"fixture")
        self.assertIn('"name":"__DIGEST__"',s)
    def test_empty_recording(self):
        with self.assertRaises(ValueError):build_payload([],{"levels":{}},self.catalog())
if __name__=="__main__":unittest.main()
