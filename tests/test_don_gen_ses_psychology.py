# -*- coding: utf-8 -*-
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ses_bridge'))
import dg_ses_psychology as p
import dg_ses_world as w
import dg_ses_story as story


def speech(actor='a',emotion='normal',text='Привет'):
    return [{'type':'speech','speaker':actor,'emotion':emotion,'text':text}]


def turn(ws,score,day=1,minute=600,emotion='normal',actor='a'):
    before=p.snapshot(ws,actor,day,minute)
    ws.setdefault('affinity',{})[actor]=score
    return p.advance(ws,actor,day,minute,before,speech(actor,emotion))


class PsychologyTests(unittest.TestCase):
    def test_old_save_no_mutation_and_actor_isolation(self):
        ws={'affinity':{'a':10,'b':-4}}
        old=json.dumps(ws)
        self.assertGreater(p.project(ws,'a',5,600)['trust'],p.project(ws,'b',5,600)['trust'])
        self.assertEqual(json.dumps(ws),old)
        turn(ws,13,5,600,'smile')
        self.assertEqual(set(ws[p.KEY]),{'a'})
        self.assertEqual(p.project(ws,'b',5,600)['hurt'],0)
        self.assertEqual(ws,json.loads(json.dumps(ws)))

    def test_actual_affinity_not_emotion_and_daily_caps(self):
        ws={'affinity':{'a':0}}
        for i in range(25):turn(ws,0,1,600+i,'smile')
        r=p.project(ws,'a',1,625)
        self.assertEqual(r['trust'],35);self.assertEqual(r['attachment'],12)
        self.assertGreater(r['mood'],0)
        turn(ws,8,1,650)
        turn(ws,16,1,660)
        self.assertEqual(p.project(ws,'a',1,660)['gain'],8)
        self.assertEqual(p.project(ws,'a',1,660)['trust'],51)
        turn(ws,20,2,500)
        self.assertEqual(p.project(ws,'a',2,500)['gain'],4)

    def test_hurt_persists_but_recovers_without_forgetting(self):
        ws={'affinity':{'a':24}}
        turn(ws,19,1,600,'sad')
        r=p.project(ws,'a',1,600)
        self.assertGreater(r['attachment'],30);self.assertGreaterEqual(r['hurt'],12)
        self.assertIn('сосуществовать',p.hint(ws,'a',1,600))
        next_day=p.project(ws,'a',2,600)
        self.assertLess(next_day['hurt'],r['hurt']);self.assertGreater(next_day['hurt'],0)
        self.assertEqual(next_day['trust'],r['trust'])
        # repeated projection cannot accelerate recovery
        self.assertEqual(next_day,p.project(ws,'a',2,600))
        turn(ws,22,2,600,'smile')
        self.assertLess(p.project(ws,'a',2,600)['hurt'],next_day['hurt'])

    def test_fatigue_rest_and_fractional_decay(self):
        ws={}
        turn(ws,-5,1,600,'sad')
        start=p.project(ws,'a',1,600)
        for i in range(1,13):turn(ws,-5,1,600+i*5)
        now=p.project(ws,'a',1,660)
        self.assertLess(now['hurt'],start['hurt'])
        self.assertGreater(now['fatigue'],start['fatigue'])
        self.assertLess(p.project(ws,'a',2,420)['fatigue'],now['fatigue'])

    def test_quest_confirmed_only_and_no_double_count(self):
        ws={'quests':[{'id':'q','char':'a','status':'open','due':'вчера'}]}
        before=p.snapshot(ws,'a',2,600)
        ws['quest_log']=[dict(id='q',char='a',status='failed',closed_day=2),dict(id='b',char='b',status='failed',closed_day=2),dict(id='scripted',char='a',status='failed',closed_day=2,scripted=True)]
        self.assertTrue(p.advance(ws,'a',2,600,before,speech()))
        self.assertEqual(p.project(ws,'a',2,600)['hurt'],12)
        p.advance(ws,'a',2,600,before,speech())
        self.assertEqual(p.project(ws,'a',2,600)['hurt'],12)
        self.assertEqual(p.project(ws,'b',2,600)['hurt'],0)

    def test_malformed_and_future_state_safe(self):
        ws={p.KEY:{'a':{'at':999999,'trust':100,'hurt':99},'b':{'trust':'bad','mood':float('nan'),'seen':None}}}
        self.assertEqual(p.project(ws,'a',1,600)['hurt'],0)
        self.assertEqual(p.project(ws,'b',1,600)['mood'],0)
        before=p.snapshot(ws,'a',1,600)
        self.assertFalse(p.advance(ws,'b',1,600,before,speech('b')))
        self.assertFalse(p.advance(ws,'a',2,600,before,speech()))
        self.assertFalse(p.advance(ws,'a',1,600,before,speech('b')))

    def test_initiative_and_stock_npc_relations(self):
        ws={'affinity':{'a':10,'b':10},'relations':{'a|b':-8,'a|c':8}}
        turn(ws,5,1,600,'angry')
        self.assertLess(p.initiative_factor(ws,'a',1,600),p.initiative_factor(ws,'b',1,600))
        self.assertGreater(p.pair_factor(ws,'a','c'),p.pair_factor(ws,'a','b'))
        self.assertLess(p.initiative_factor(ws,'b',1,1300),p.initiative_factor(ws,'b',1,420))

    def test_live_hooks_commit_only_accepted_and_switch(self):
        data=SimpleNamespace(ai_world_state={'affinity':{'a':10}},ai_full_history={})
        st=SimpleNamespace(persistent=SimpleNamespace(dg_ses_story=True,dg_ses_psychology=True),_ai_wm_custom=lambda:False,
                           _ai_run_data=lambda:data,_ai_day_num=lambda:3,_ai_minute=lambda:600,_ai_scene_t0=1,
                           _ai_char_info=lambda:{'a':{'name':'A'}},_ai_affinity=lambda a:p.affinity(data.ai_world_state,a),
                           _ai_archive_add=Mock(return_value='stock'),_ai_prepare_dialogue_response=lambda r,c:r,
                           _ai_gen_start=Mock(),_ai_log_note=Mock(),_ai_scene_outfits={})
        with patch.dict(w.SCENE,{},clear=True),patch.dict(w.ORIG,{},clear=True),patch.object(w,'S',st),patch.object(w.dg_ses_cg,'finish'),patch.object(w,'build_plan',return_value={}):
            w.install(st)
            st._ai_gen_start('a',[],'привет','герой','day')
            result={'messages':speech(text='Согласен')}
            st._ai_prepare_dialogue_response(result,'a')
            self.assertNotIn(p.KEY,data.ai_world_state)
            data.ai_world_state['affinity']['a']=13
            st._ai_archive_add('a','привет',result['messages'],{})
            self.assertEqual(p.project(data.ai_world_state,'a',3,600)['gain'],3)
            self.assertEqual(len(w.psychology_rows()),1)
            self.assertIn('ЭМОЦИОНАЛЬНОЕ',w.story_hint('a','привет'))
            st._ai_gen_start('a',[],'другой ход','герой','day')
            st._ai_prepare_dialogue_response({'messages':speech(text='timeout'),'_fallback_reason':'timeout'},'a')
            st._ai_archive_add('a','другой ход',speech(text='timeout'),{})
            self.assertEqual(p.project(data.ai_world_state,'a',3,600)['turns'],1)
            w.configure('psychology',None)
            self.assertNotIn('ЭМОЦИОНАЛЬНОЕ',w.story_hint('a','привет'))
            self.assertEqual(w.psychology_rows(),[])

if __name__=='__main__':unittest.main()
