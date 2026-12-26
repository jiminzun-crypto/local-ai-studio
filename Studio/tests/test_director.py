"""Offline integration of plans, Qwen/H3 adapters and revision selection."""
from test_pipeline import OfflineStudio, image, shot, core, backends
from unittest.mock import patch


class DirectionTests(OfflineStudio):
    def test_bilingual_anchors_reach_both_adapters_and_invalidate_only_users(self):
        self.project(image(prompt='[[hero]] 起跳'),image("B"),shot(shot="[[hero]] lands", assets={"first":"[[pose]]"}),
                     anchors={"hero":{"image":"灰鹤","video":"A grey crane"},"pose":{"source":"@A"}})
        self.cli("run","--only","A")
        self.review()
        self.cli("run","--only","B")
        folder=self.p/self.take()["directory"]
        graph=core.read(folder/"api.json")
        self.assertEqual(graph["prompt"]["inputs"]["prompt"],"灰鹤 起跳")
        s=self.cli("board","--show","V")["recipe"]
        h=backends.video_spec(self.p,core.state(self.p),s,"16:9")
        self.assertEqual(h["shot"],"A grey crane lands")
        self.assertEqual(h["assets"]["first"],self.take()["output"])
        self.plan["anchors"]["hero"]["image"]="红鹤"
        self.save()
        self.assertEqual(self.cli("plan")["steps"],{"A":"stale","B":"done","V":"blocked"})
        self.assertIn("[[hero]]",core.read(self.p/core.PLAN)["steps"][0]["prompt"])

    def test_missing_reference_fails_before_first_submit(self):
        self.project(image(),image('B',refs=['[[missing]]']))
        with self.assertRaisesRegex(ValueError,'missing'):self.cli('run')
        self.queues.assert_not_called()

    def test_reverse_cut_and_contact_use_delivery_order(self):
        self.project(image(),shot("B",assets={"first":"@A"},guides=[dict(frame=42,image="@A")]),
                     shot("C",assets={"last":"@B.first"}),shot("D",assets={"first":"@B.last"}),
                     deliver=["C","B","D"],direction={"B":{"contact_frame":42,"link":"continue"}})
        rows=self.cli("board")["timeline"]
        self.assertEqual([r['chain'] for r in rows],[2,1,2])
        self.assertEqual([r['connection'] for r in rows],['open','reverse','tail'])
        self.assertEqual(rows[1]["contact_frame"],114)
        self.assertEqual(rows[1]["guide_frames"],[114])
        self.plan['direction']['B']['contact_frame']=72
        self.save()
        with self.assertRaisesRegex(ValueError,"越界"):self.cli("board")

    def test_explicit_continuation_requires_actual_binding_and_matching_state(self):
        self.project(shot("L"),shot("R"),deliver=["L","R"],
                     direction={"L":{"out":{"lamp":"off"}},"R":{"link":"continue","in":{"lamp":"on"}}})
        with self.assertRaisesRegex(ValueError,"共用帧"):self.cli("pilot")
        self.plan["steps"][1]["assets"]={"first":"@L.last"}
        self.save()
        with self.assertRaisesRegex(ValueError,"lamp"):self.cli("run")
        self.plan["direction"]["R"]["link"]="auto"
        self.save()
        self.assertEqual(self.cli("board")["warnings"][0]["state_changes"],{"lamp":["off","on"]})
        self.queues.assert_not_called()

    def test_pilot_runs_one_prerequisite_stops_for_review_and_respects_user(self):
        self.project(image("unrelated"),image("hero",gate=True),shot("A"),shot("B",shot="爪击",assets={"first":"@hero"}),
                     deliver=["A","B"])
        self.assertEqual(self.cli("board")["pilot"]["path"],["hero","B"])
        self.assertEqual(self.cli("pilot"),{"wait_for_user":"hero"})
        self.assertIsNone(self.take("unrelated"))
        self.review("hero")
        self.assertEqual(self.cli("pilot")["pilot"]["action"],"wait_for_user")
        self.assertEqual(self.submit.call_count,1)
        self.review("hero","accepted")
        self.assertEqual(self.cli("plan")["pilot"]["next"],"B")

    def test_priority_never_skips_earlier_gate(self):
        self.project(image("a",gate=True),image("b"),shot("C"),deliver=["C"],direction={"C":{"priority":True}})
        self.assertEqual(self.cli("board")["pilot"]["path"],["a"])


class VariantTests(OfflineStudio):
    def branch(self,old='A',new='other',**changes):
        f=self.root/'change.json'
        core.write(f,changes)
        return self.cli("alternate",old,new,"--changes",str(f))

    def test_parked_candidate_and_reversible_pick(self):
        self.project(image())
        self.cli("run")
        self.review()
        old=self.cli("deliver")
        self.branch(seed=2)
        self.assertTrue(self.cli("check")["delivery_current"])
        self.assertEqual(self.cli("run")["parked"],["other"])
        self.assertIsNone(self.take("other"))
        self.cli("run","--only","other")
        with self.assertRaisesRegex(ValueError,'审核'):self.cli("choose","A","other","--note","B")
        self.review('other')
        history=self.cli("choose","A","other","--note","另选配色")["snapshot"]
        self.assertEqual(core.read(history)['deliver'],['A'])
        self.assertFalse(self.cli('check')['delivery_current'])
        new=self.cli("deliver")
        self.assertNotEqual(new["files"],old["files"])
        self.cli("choose","other","A","--note","回到初版")
        self.assertEqual(self.cli("board")["edit"],["A"])
        self.assertEqual(self.submit.call_count,2)
        self.assertEqual(core.sha(old["files"][0]),old['hashes'][old['files'][0]])

    def test_no_patch_bypasses_checks_or_guards(self):
        self.project(image(gate=True))
        for changes in [dict(gate=False),dict(seed=1),dict(id='new'),dict(refs=['@later']),dict(seconds=5)]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.branch(**changes)
        self.assertEqual(core.read(self.p/core.PLAN),self.plan)
        self.branch(seed=3)
        self.assertTrue(self.cli("board","--show","other")["recipe"]["gate"])

    def test_preserve_later_source_and_require_cut_acknowledgement(self):
        self.project(shot("L"),shot("R",assets={"first":"@L.last"}),deliver=["L","R"])
        def fake(p,m,r,s,folder,ratio):
            f=folder/'test.mp4';f.write_bytes(b'unit test')
            r.update(output=str(f),first=str(f),last=str(f),seconds=3)
        with patch.object(backends,'vrun',side_effect=fake):
            for key in ['L','R']:
                self.cli("run","--only",key)
                self.review(key)
            old=self.take('R')
            self.branch('L','L2',shot="fixed camera")
            self.cli('run','--only','L2')
            self.review('L2')
            with self.assertRaisesRegex(ValueError,'失去原有接帧'):
                self.cli('choose','L','L2','--note','test')
            self.cli('choose','L','L2','--note','keep R','--cut')
            self.assertEqual(self.cli('board')['edit'],['L2','R'])
            self.assertEqual(self.cli('run')['steps']['R'],'done')
            self.assertEqual(self.take('R'),old)
            self.assertEqual(self.cli('board','--show','R')['recipe']['assets']['first'],'@L.last')


    def test_pin_reverse_and_forward_neighbours_without_replacing_slots(self):
        self.project(shot("hit"),shot("pre",assets={"last":"@hit.first"}),
                     shot("post",assets={"first":"@hit.last"}),deliver=["pre","hit","post"],
                     direction={"hit":{"link":"continue"},"post":{"link":"continue"}})
        def fake(p,m,r,s,folder,ratio):
            f=folder/'test.mp4';f.write_bytes(b'unit test')
            r.update(output=str(f),first=str(f),last=str(f),seconds=3)
        with patch.object(backends,'vrun',side_effect=fake):
            self.cli('run','--only','hit')
            self.review('hit')
            change=self.root/'shot.json'
            core.write(change,{'seed':42})
            self.cli('alternate','hit','other','--changes',str(change),'--pin-edges')
            self.assertEqual(self.cli('board','--show','other')['recipe']['assets'],
                             {'first':'@hit.first','last':'@hit.last'})
            self.cli('run','--only','other')
            self.review('other')
            pick=self.cli('choose','hit','other','--note','checked')
            self.assertEqual([e['after'] for e in pick['inspect']],['shared','shared'])
            self.assertEqual(self.cli('board')['edit'],['pre','other','post'])

    def test_alt_names_do_not_reset_group_budget(self):
        self.project(image())
        self.cli('run')
        self.review()
        self.cli('configure','--retries','0','--note','no retries')
        self.branch(seed=2)
        self.cli('run','--only','other')
        self.review('other','rejected')
        self.branch(new='other2',seed=3)
        with self.assertRaisesRegex(ValueError,'预算'):self.cli('run','--only','other2')

    def test_sheet_never_falls_through_to_deliver_or_executes_project_text(self):
        import sheet
        self.project(image())
        self.cli('run')
        self.review()
        with self.assertRaisesRegex(ValueError,'交付'):self.cli('sheet')
        self.assertFalse(core.state(self.p)['deliveries'])
        attack='</script><b>plan</b>'
        self.assertNotIn(attack,sheet.render({'title':attack}))
