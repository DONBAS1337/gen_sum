# -*- coding: utf-8 -*-
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ses_bridge'))
import dg_ses_story as story
import dg_ses_world as world
import dg_ses_link as link


def speech(actor='a',text='Увидимся завтра',emotion='normal'):
    return [{'type':'speech','speaker':actor,'text':text,'emotion':emotion}]


class StoryTests(unittest.TestCase):
    def test_scaled_phases_and_old_save(self):
        for length in (7,14,21,30,60):
            phases=[story.phase(d,length)[0] for d in range(1,length+1)]
            self.assertEqual(list(dict.fromkeys(phases)),[p[0] for p in story.PHASES])
        ws={'day':20,'relationships':{'a':5}}
        self.assertIn('день 20 из 60',story.hint(ws,'a',20,60,'привет'))
        self.assertNotIn(story.KEY,ws)

    def test_long_shift_keeps_early_middle_recent_and_bounds(self):
        ws={}
        for d in range(1,61):
            for i in range(12):
                self.assertTrue(story.record(ws,'a',d,'вопрос %d'%i,speech(text='ответ %d %d'%(d,i)),{'event':'особый момент %d'%d} if i==3 else {}))
        rows=story.records(ws,'a')
        self.assertLessEqual(len(rows),story.MAX_ROWS)
        self.assertEqual(len(set(r['day'] for r in rows)),60)
        self.assertIn(1,[r['day'] for r in rows]);self.assertIn(30,[r['day'] for r in rows])
        self.assertEqual(rows[-1]['day'],60)
        self.assertEqual(story.records(json.loads(json.dumps(ws)),'a'),rows)
        self.assertFalse(story.record(ws,'a',60,'вопрос 11',speech(text='ответ 60 11'),{}))

    def test_private_actor_and_real_quests_only(self):
        ws={'quests':[{'char':'b','status':'open','text':'тайная записка'}, {'char':'a','status':'open','text':'вернуть книгу'}, {'char':'a','status':'done','text':'старое дело'}]}
        story.record(ws,'a',2,'обещание',speech(),{'memory_summary':'договорились обсудить репетицию'})
        story.record(ws,'b',2,'лично',speech('b','секрет другого персонажа'),{})
        hint=story.hint(ws,'a',3,21,'репетиция')
        self.assertNotIn('секрет другого',hint);self.assertNotIn('тайная записка',hint)
        self.assertIn('вернуть книгу',hint);self.assertNotIn('старое дело',hint)
        self.assertIn('не доказательство',hint)
        rules,data=story.final_context(ws,21,21,{'a':'A','b':'B'})
        self.assertIn('не установленный выбор игрока',rules);self.assertIn('секрет другого',data)

    def test_legacy_recovery_readonly_and_future_filter(self):
        ws={}; archive={'a':[dict(day=2,char='a',reply='прошлый разговор',player='вопрос',memory='ранняя встреча'),dict(day=12,char='a',reply='будущее')],'b':[dict(day=2,char='b',reply='чужие слова')]}
        hint=story.hint(ws,'a',8,60,'встреча',archive=archive)
        self.assertIn('ранняя встреча',hint);self.assertIn('архив сцены',hint)
        self.assertNotIn('будущее',hint);self.assertNotIn('чужие слова',hint);self.assertEqual(ws,{})
        story.record(ws,'a',9,'новое',speech(),{})
        self.assertIn('ранняя встреча',story.hint(ws,'a',10,60,'встреча',archive=archive))

    def test_corrupt_state_and_non_speech(self):
        ws={story.KEY:{'actors':{'a':[None,{'day':'invalid','id':'x'}]}}}
        self.assertEqual(story.records(ws,'a'),[])
        self.assertFalse(story.record(ws,'a',2,'x',speech('b'),{}))
        self.assertTrue(story.record(ws,'a',2,'x',speech(),{}))
        self.assertEqual(len(story.records(ws,'a')),1)

    def test_acceptance_hook_fallback_and_switch(self):
        data=SimpleNamespace(ai_world_state={},ai_full_history={})
        st=SimpleNamespace(persistent=SimpleNamespace(dg_ses_story=True),_ai_wm_custom=lambda:False,
                           _ai_run_data=lambda:data,_ai_day_num=lambda:3,_ai_scene_t0=1,
                           _ai_char_info=lambda:{'a':{'name':'A'}},_ai_affinity=lambda a:2,
                           _ai_archive_add=Mock(return_value='stock'),_ai_prepare_dialogue_response=lambda r,c:r,
                           _ai_log_note=Mock(),_ai_scene_outfits={})
        with patch.dict(world.SCENE,{},clear=True),patch.dict(world.ORIG,{},clear=True),patch.object(world,'S',st),patch.object(world.dg_ses_cg,'finish'):
            world.install(st)
            result={'messages':speech(),'world_update':{},'_dg_story':{'op':'set','goal':'встретиться завтра','evidence':'Увидимся завтра'}}
            st._ai_prepare_dialogue_response(result,'a')
            self.assertNotIn('_dg_story',result)
            self.assertEqual(data.ai_world_state,{})
            self.assertEqual(st._ai_archive_add('a','привет',result['messages'],{}),'stock')
            self.assertEqual(len(story.records(data.ai_world_state,'a')),1)
            self.assertEqual(story.intention(data.ai_world_state,'a')['goal'],'встретиться завтра')
            st._ai_archive_add('a','дубликат',result['messages'],{})
            self.assertEqual(len(story.records(data.ai_world_state,'a')),1)
            st._ai_prepare_dialogue_response({'messages':speech(text='запасной ответ'),'_fallback_reason':'timeout'},'a')
            st._ai_archive_add('a','привет',speech(text='запасной ответ'),{})
            self.assertEqual(len(story.records(data.ai_world_state,'a')),1)
            st._ai_prepare_dialogue_response({'messages':speech(text='несовпадающий ответ')},'a')
            st._ai_archive_add('a','привет',speech(text='другой ответ'),{})
            self.assertEqual(len(story.records(data.ai_world_state,'a')),1)
            world.configure('story',None)
            self.assertEqual(world.story_hint('a','x'),'')
            self.assertIsNone(world.story_finale())

    def test_intention_annotation_matches_accepted_speech(self):
        ws={}; msgs=speech(text='Я хочу завтра сходить в библиотеку.')
        raw=json.dumps({'messages':msgs,'dg_story':{'op':'set','goal':'сходить в библиотеку','evidence':'завтра сходить в библиотеку'}})
        clean,meta=story.split_response(raw)
        self.assertNotIn('dg_story',json.loads(clean))
        self.assertFalse(story.apply_intention(ws,'b',2,msgs,meta))
        self.assertTrue(story.apply_intention(ws,'a',2,msgs,meta))
        self.assertIn('сходить в библиотеку',story.hint(ws,'a',3,21,'x'))
        self.assertNotIn('сходить в библиотеку',story.hint(ws,'b',3,21,'x'))
        story.record(ws,'a',3,'привет',speech(),{})
        self.assertIsNotNone(story.intention(ws,'a'))
        self.assertFalse(story.apply_intention(ws,'a',3,speech(),{'op':'clear','evidence':'не пойду в библиотеку'}))
        self.assertTrue(story.apply_intention(ws,'a',3,speech(text='Я передумал, не пойду в библиотеку.'),{'op':'clear','evidence':'не пойду в библиотеку'}))
        self.assertIsNone(story.intention(ws,'a'))
        bad='{"messages":[],"dg_story":null,"dg_story":null}'
        self.assertEqual(story.split_response(bad),(bad,None))

    def test_intention_roundtrip_no_extra_request(self):
        msgs=speech(text='Я хочу завтра сходить в библиотеку.')
        body=json.dumps({'messages':[{'role':'system','content':'system'},{'role':'user','content':'игрок'}]})
        generated=json.dumps({'messages':msgs,'dg_story':{'op':'set','goal':'сходить в библиотеку','evidence':'завтра сходить в библиотеку'}})
        def request(*args,**kwargs):
            raw,err=link.portal(body)
            self.assertIsNone(err)
            payload=json.loads(json.loads(raw)['choices'][0]['message']['content'])
            self.assertNotIn('dg_story',payload)
            return payload
        st=SimpleNamespace(_ai_day_num=lambda:3)
        with patch.object(link,'_store',st),patch.object(link,'_request',request),patch.object(link,'run',return_value={'ok':True,'content':generated}) as run,patch.object(link,'actor_source',return_value='off'),patch.dict(link.state,{'auth':True,'paused':False,'preferred':'','economy':False}),patch.object(world,'prompt_hint',return_value=''),patch.object(world,'story_hint',return_value='STORY'),patch.object(world,'scene_enabled',return_value=False):
            result=link.request('a',[],'игрок')
            self.assertEqual(result['_dg_story']['op'],'set')
            run.assert_called_once()
            self.assertIn('dg_story',run.call_args.args[0]['payload']['messages'][0]['content'])
            self.assertIsNone(getattr(link.TLS,'story_meta',None))

    def test_finale_single_request_and_ordinary_unchanged(self):
        with patch.object(link,'_completion',Mock(return_value='ok')) as original,patch.object(world,'story_finale',return_value=('rules','evidence')):
            self.assertEqual(link.completion('SYSTEM','USER',prose_genre='finale'),'ok')
            original.assert_called_once_with('SYSTEMrules','USER\nАрхив смены: evidence',prose_genre='finale',max_tokens=2400)
            original.reset_mock()
            link.completion('SYSTEM','USER',prose_genre='prose')
            original.assert_called_once_with('SYSTEM','USER',prose_genre='prose')

if __name__=='__main__':unittest.main()
