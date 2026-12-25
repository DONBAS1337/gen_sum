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

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'don_gen'))
import dg_backend,dg_camp,dg_clock,dg_commitments,dg_consistency,dg_adult
import dg_memory,dg_narrative,dg_next,dg_reunion,dg_rpg,dg_stage,dg_turn
import dg_visits,dg_hybrid
SCRIPT=(ROOT/'don_gen/dg_rpg.rpy').read_text(encoding='utf-8')
LINE='[el] Помнишь, ты говорил про чертёж? Я нашёл толстую бумагу и подумал, что можно начать с наброска. Ты всё ещё хочешь попробовать?'

class Reunions(unittest.TestCase):
    def setUp(self):
        self.s=s=dg_rpg.new_game('Тест',21,10,camp_life=True)
        s.update(id='0'*32,day=4,met=['el'])
        s['camp_life'].update(arrival=4,minute=615,tour_issued=True,
                              club='clubs',stamps=[p for p,w in dg_camp.TOUR])
        s['camp_life']['contacts']['el']={'days':[2,3],'count':2}
        s['affinity']['el']=35
        s['place']=dg_rpg.where_is(s,'el')
        self.record('one','Обсудим чертёж?')
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=folder.name
        dg_rpg.save(self.root,s)

    def record(self,key,text,who='el'):
        dg_memory.record(self.s,key,text,'Только разговор',LINE,who,
                         origin=dict(self.s,day=3),private=True,spawn_thread=False)
        return dg_reunion.history(self.s,who)[0]['uid'] if who else None

    def event(self):
        offer=dg_reunion.offer(self.s)
        self.assertIsNotNone(offer)
        return offer

    def test_old_saves_pin_limit_relevance_and_unpin(self):
        self.assertNotIn('sandbox_next',self.s)
        for i in range(4):
            self.record(str(i),['Астрономия','Радиоприёмник','Краски','Столовая'][i])
        rows=dg_reunion.history(self.s,'el')
        orig=dg_narrative.event_fingerprint(self.s,'result','el','x')
        for r in rows[1:]:
            dg_next.configure(self.s,'pin',('el',r['uid'],True))
        self.assertNotEqual(dg_narrative.event_fingerprint(self.s,'result','el','x'),orig)
        with self.assertRaises(ValueError):
            dg_reunion.pin(self.s,'el',rows[0]['uid'],True)
        with self.assertRaises(ValueError):
            dg_reunion.pin(self.s,'sl',rows[-1]['uid'],True)
        for i in range(102):
            self.record('filler'+str(i),'Что ещё?',None)
        dg_rpg.save(self.root,self.s)
        s=dg_rpg.load(self.root,self.s['id'])
        self.assertEqual(len(dg_reunion.history(s,'el')),4)
        context={'player_action_untrusted_text':'Чем интересна астрономия?'}
        dg_next.enrich(context,s,['el','sl'],'el')
        saved=context['personal_recall']['extracts']
        self.assertEqual(len(saved),2)
        self.assertEqual(saved[0]['intention'],'Астрономия')
        for focus in ['sl',None]:
            context={}
            dg_next.enrich(context,s,['el','sl'],focus)
            self.assertNotIn('personal_recall',context)
        dg_next.configure(s,'pin',('el',rows[-1]['uid'],False))
        self.assertEqual(len(dg_reunion.history(s,'el')),3)

    def test_decline_delay_and_stale_action(self):
        before=copy.deepcopy(self.s)
        key=self.event()['key']
        self.assertEqual(self.s,before)
        dg_next.configure(self.s,'dismiss',(key,'later',None))
        self.assertIsNone(dg_reunion.offer(self.s))
        self.assertEqual(self.s['energy'],before['energy'])
        dg_clock.advance(self.s,60)
        self.s['place']=dg_rpg.where_is(self.s,'el')
        new=self.event()
        with self.assertRaises(ValueError):
            dg_next.outcome(self.s,('reunion',(key,'listen',None)))
        dg_next.configure(self.s,'dismiss',(new['key'],'decline',None))
        self.assertIsNone(dg_reunion.offer(self.s))
        self.s['day']+=1
        self.assertIsNone(dg_reunion.subject(self.s,'el'))

    def test_eligibility(self):
        self.event()
        s=self.s
        for changes in (dict(met=[]),dict(finished=True),dict(place='showers'),dict(day=3),
                        dict(dialogue_clock={'who':'el','rounds':1}),
                        dict(relationships={'people':{'el':{'invitations':False}}}),
                        dict(personality={'people':{'el':{'stress':8}}})):
            self.assertIsNone(dg_reunion.offer(dict(s,**changes)),changes)
        dg_next.configure(s,'frequency',('el',0))
        self.assertIsNone(dg_reunion.offer(s))

    def test_real_worker_and_private_commit(self):
        src=textwrap.dedent(SCRIPT.split('init 1001 python:\n',1)[1].split('\ndefault ',1)[0])
        nodes=[n for n in ast.parse(src).body if getattr(n,'name',None) in ('dg_next_change','dg_rpg_auto_generate')]
        store=SimpleNamespace(dg_rpg_state=self.s,dg_rpg_pending_turn=None)
        client=Mock()
        app=SimpleNamespace(client=client,models=[{'slug':'mock'}],set_status=Mock())
        env=dict(globals(),store=store,dg_rpg_state=self.s,dg_rpg_root=lambda:self.root,renpy=Mock(),
                 dg_runtime=SimpleNamespace(app=app),persistent=SimpleNamespace(dg_model='mock',dg_fast_mode=True),
                 dg_rpg_voice_reference=lambda *a:{},dg_rpg_visual_brief=lambda *a:{},unicode=str,basestring=str)
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'real_entry','exec'),env)
        self.assertTrue(env['dg_next_change']('episode',('reunion',(self.event()['key'],'listen',None))))
        pending=store.dg_rpg_pending_turn
        env['dg_rpg_scene_context']=store.dg_rpg_scene_context
        self.assertEqual(store.dg_rpg_scene_context['present'],['el'])
        client.generate.side_effect=[LINE,'{"valid":true,"issues":[],"claims":[]}']
        story=env['dg_rpg_auto_generate']('result','el','test',pending['result'])
        payload=json.loads(client.generate.call_args_list[0].args[1])
        self.assertEqual(payload['direct_speaker'],'el')
        self.assertEqual(payload['personal_recall']['return_to']['intention'],'Обсудим чертёж?')
        self.assertEqual(self.s,dg_rpg.load(self.root,self.s['id']))
        after=dg_turn.finish(self.root,pending,'a'*64,story)
        self.assertEqual(dg_clock.minute(after),620)
        self.assertEqual(after['energy'],97)
        self.assertEqual(after['story_memory']['episodes'][-1]['witnesses'],['el'])
        self.assertIsNone(dg_reunion.offer(after))
        self.assertIn('попробовать',dg_next.last_line(after,'el'))
        reply=dg_hybrid.preview(after,'Конечно! А какой формат взять?', 'npc','el')
        self.assertTrue(reply['result']['private'])
        self.assertEqual(dg_hybrid.scene_context(after,reply)['present'],['el'])
        dg_hybrid.commit(after,reply,LINE)
        self.assertEqual(after['story_memory']['episodes'][-1]['witnesses'],['el'])
        self.assertTrue(after['dialogue_clock']['private'])
        __import__('dg_conversation').end(after)
        self.assertNotIn('dialogue_clock',after)
        with self.assertRaises(ValueError):
            dg_turn.finish(self.root,pending,'a'*64,story)

    def test_scheduling_cancel_and_reload(self):
        key=self.event()['key']
        slot=dg_reunion.appointment(self.s,'el')
        self.assertIsNotNone(slot)
        turn=dg_turn.begin(self.s)
        with self.assertRaises(ValueError):
            dg_next.outcome(turn['state'],('reunion',(key,'meet',(20,620,'music'))))
        result=dg_next.outcome(turn['state'],('reunion',(key,'meet',slot)))
        turn.update(private=True,result=result['text'],intention=result['title'],who='el')
        with self.assertRaises(ValueError):
            dg_turn.finish(self.root,turn,'no-text','')
        self.assertEqual(dg_rpg.load(self.root,self.s['id']),self.s)
        dg_turn.finish(self.root,turn,'meeting',result['text'],scripted=True)
        s=dg_rpg.load(self.root,self.s['id'])
        date=dg_reunion.meetings(s)[0]
        self.assertEqual((date['day'],date['minute'],date['place']),slot)
        self.assertIsNone(dg_reunion.reminder(s))
        self.assertEqual(date['status'],'open')
        self.assertEqual(s['energy'],97)
        self.assertEqual(dg_clock.minute(s),620)
        self.assertIsNone(dg_reunion.appointment(s,'el'))

    def test_meeting_outcomes_and_reminder(self):
        for status in ('fulfilled','missed','excused'):
            state=copy.deepcopy(self.s)
            slot=dg_reunion.appointment(state,'el')
            dg_commitments.schedule(state,'el',*slot)
            state.update(day=slot[0],slot=2 if slot[1]>=1080 else 1 if slot[1]>=720 else 0)
            state['camp_life']['minute']=slot[1]
            state['place']=slot[2] if status=='fulfilled' else 'gate'
            self.assertIsNotNone(dg_reunion.reminder(state))
            self.assertIsNone(dg_reunion.offer(state))
            with unittest.mock.patch.object(dg_rpg,'where_is',return_value='showers' if status=='excused' else slot[2]):
                for i in range(0,31,5):
                    state['camp_life']['minute']=slot[1]+i
                    dg_commitments.tick(state)
            self.assertEqual(dg_reunion.meetings(state)[0]['status'],status)
            self.assertIsNone(dg_reunion.reminder(state))
            self.assertEqual(dg_reunion.subject(state,'el')['kind'],status)

    def test_next_day_travel_and_original_subject(self):
        state=self.s
        slot=dg_reunion.appointment(state,'el')
        dg_next.outcome(state,('reunion',(self.event()['key'],'meet',slot)))
        dg_clock.advance(state,1440-dg_clock.minute(state))
        dg_clock.advance(state,slot[1]-dg_clock.minute(state)-20)
        dg_rpg.save(self.root,state)
        state=dg_rpg.load(self.root,state['id'])
        reminder=dg_reunion.reminder(state)
        self.assertEqual(reminder['day'],5)
        with self.assertRaises(ValueError):
            dg_reunion.attend(state,reminder['id'])
        dg_rpg.move(state,reminder['place'])
        dg_clock.advance(state,reminder['minute']-dg_clock.minute(state))
        self.assertTrue(dg_reunion.ready(state,reminder))
        result=dg_next.outcome(state,('attend',reminder['id']))
        self.assertEqual(result['return_to']['intention'],'Обсудим чертёж?')
        self.assertEqual(dg_reunion.meetings(state)[0]['status'],'fulfilled')
        self.assertIsNone(dg_reunion.reminder(state))
        self.assertEqual(dg_reunion.subject(state,'el')['original_subject'],'Обсудим чертёж?')
        with self.assertRaises(ValueError):
            dg_reunion.attend(state,reminder['id'])
        dg_rpg.save(self.root,state)
        self.assertEqual(dg_rpg.load(self.root,state['id']),state)

    def test_bad_save_is_rejected(self):
        uid=self.event()['subject']['uid']
        dg_reunion.pin(self.s,'el',uid,True)
        for field,value in [('who','sl'),('uid','x'),('day',100),('intention','x'*301)]:
            s=copy.deepcopy(self.s)
            dg_reunion.pins(s,'el')[0][field]=value
            with self.assertRaises(ValueError):
                dg_rpg.validate(s)

if __name__=='__main__':
    unittest.main()
