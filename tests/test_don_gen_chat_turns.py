# -*- coding: utf-8 -*-
import ast
import copy
import json
from pathlib import Path
import sys
import tempfile
import textwrap
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'don_gen'))
import dg_backend, dg_camp, dg_clock, dg_consistency, dg_hybrid, dg_next
import dg_rpg, dg_stage, dg_turn

SCRIPT = (ROOT / 'don_gen/dg_rpg.rpy').read_text(encoding='utf-8')
LINE = 'Можно начать с короткого плана. Я пока запишу, что нам нужно подготовить к вечеру. А потом уже решим, кому показать черновик.'
REPLY = '[el] ' + LINE


class ChatTurns(unittest.TestCase):
    def setUp(self):
        self.state = dg_rpg.new_game('Тест',21,10,camp_life=True)
        self.state.update(day=3,met=['el'])
        self.state['camp_life'].update(arrival=4,minute=615,tour_issued=True,
                                        club='clubs',stamps=[p for p,w in dg_camp.TOUR])
        self.state['place'] = dg_rpg.where_is(self.state,'el')
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        dg_rpg.save(self.root,self.state)

    def test_explicit_chat_turn_and_followup(self):
        plan = dg_hybrid.preview(self.state,'Что осталось сделать?','npc','el')
        self.assertTrue(dg_next.quick_reply(self.state,plan))
        plan['direct_reply'] = True
        rules,payload = dg_hybrid.build_request(self.state,plan)
        self.assertIn('35–95',rules)
        self.assertEqual(json.loads(payload)['direct_speaker'],'el')
        dg_hybrid.commit(self.state,plan,REPLY)
        self.assertTrue(dg_next.can_continue(self.state,'el'))
        self.assertIn('черновик',dg_next.last_line(self.state,'el'))
        self.assertFalse(dg_next.last_line(self.state,'sl'))
        self.assertEqual(dg_clock.minute(self.state),620)
        self.assertEqual(self.state['energy'],94)
        self.state['energy']=5
        self.assertFalse(dg_next.can_continue(self.state,'el'))
        self.state['place']='gate'
        self.assertFalse(dg_next.last_line(self.state,'el'))

    def test_direct_review_gates(self):
        plan=dg_hybrid.preview(self.state,'Как день?','npc','el')
        for change in (dict(status='unknown'),dict(mode='free'),dict(topic=0),
                       dict(interpretation={'status':'ready'}),dict(action='Сначала поговорим, потом поработаем'),
                       dict(result={'kind':'risk'}),dict(effects=['Договорённость: встреча'])):
            self.assertFalse(dg_next.quick_reply(self.state,dict(plan,**change)),change)
        self.assertFalse(dg_next.quick_reply(dict(self.state,met=[]),plan))
        self.assertFalse(dg_next.quick_reply(self.state,None))
        self.state['camp_life']['minute']=718
        self.assertFalse(dg_next.quick_reply(self.state,plan))

    def test_direct_speaker_validation_and_one_retry(self):
        client=Mock()
        client.generate.side_effect=['[narrator] '+LINE, REPLY, '{"valid":true,"issues":[],"claims":[]}']
        answer=dg_consistency.generate(client,'test','{"direct_speaker":"el"}',['el'])
        self.assertEqual(answer,REPLY)
        self.assertEqual(client.generate.call_count,3)
        client.generate.side_effect=[REPLY+'\n[hero] стоп']*2
        with self.assertRaises(ValueError):
            dg_consistency.generate(client,'test','{"direct_speaker":"el"}',['el'])

    def test_pending_activities_match_original_and_are_atomic(self):
        src=textwrap.dedent(SCRIPT.split('init 1001 python:\n',1)[1].split('\ndefault ',1)[0])
        node=next(n for n in ast.parse(src).body if getattr(n,'name',None)=='dg_next_change')
        for key in ('help','rest','practice','explore'):
            initial=copy.deepcopy(self.state)
            initial['energy']=70
            dg_rpg.save(self.root,initial)
            store=SimpleNamespace(dg_rpg_state=initial)
            env=dict(globals(),store=store,dg_rpg_state=initial,dg_rpg_root=lambda:self.root,renpy=Mock())
            exec(compile(ast.Module(body=[node],type_ignores=[]),'real_change','exec'),env)
            self.assertTrue(env['dg_next_change']('activity',key))
            expected=copy.deepcopy(initial)
            dg_rpg.activity(expected,key)
            self.assertEqual(store.dg_rpg_state,expected)
            self.assertEqual(dg_rpg.load(self.root,initial['id']),initial)
            with self.assertRaises(ValueError):
                dg_turn.finish(self.root,store.dg_rpg_pending_turn,'bad','')
            self.assertEqual(dg_rpg.load(self.root,initial['id']),initial)
            result=dg_turn.finish(self.root,store.dg_rpg_pending_turn,key,store.dg_next_result['text'],scripted=True)
            self.assertEqual(result['energy'],expected['energy'])
            self.assertEqual(dg_clock.minute(result),645)
            self.assertEqual(result['stats'],expected['stats'])

    def test_injury_and_energy(self):
        self.state['energy']=1
        self.assertFalse(dg_next.activity_available(self.state,'practice'))
        self.state['energy']=100
        self.state['health']={'until':dg_clock.absolute(self.state)+60}
        for key in ('explore','practice','help'):
            with self.assertRaises(ValueError):dg_next.activity_result(self.state,key)
        self.assertTrue(dg_next.activity_available(self.state,'rest'))

    def test_provider_and_ui_wiring(self):
        self.assertEqual(dg_backend.BACKEND,'https://chatgpt.com/backend-api/codex')
        self.assertEqual(dg_backend.ISSUER,'https://auth.openai.com')
        self.assertIn('dg_next_change("activity",dg_rpg_value)',SCRIPT)
        self.assertIn('jump dg_rpg_send_checked',SCRIPT)
        self.assertIn('dg_next.quick_reply(dg_rpg_state,dg_rpg_hybrid_plan)',SCRIPT)
        fallback=SCRIPT.split('"Только эту сцену показать локально":')[1].split('return source_text')[0]
        self.assertIn('remember_script',fallback)
        self.assertNotIn('persistent.dg_auto_narrate',fallback)
