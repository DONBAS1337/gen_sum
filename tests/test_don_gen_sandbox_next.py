# -*- coding: utf-8 -*-
from __future__ import unicode_literals
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'don_gen'))
import dg_rpg, dg_next, dg_clock, dg_turn, dg_map, dg_narrative, dg_hybrid
import dg_consistency, dg_camp, dg_cards, dg_schedule

class NextTests(unittest.TestCase):
    def setUp(self):
        self.root=tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree,self.root)
        self.s=dg_rpg.new_game('Тест',22,14,camp_life=True)
        self.s['id']='7'*32
        self.s.update(day=3,slot=0,place='square',met=['mi','el'])
        self.s['camp_life'].update(arrival=4,minute=615,tour_issued=True,
                                  club='music',stamps=[k for k,_ in dg_camp.TOUR])

    def save(self):
        dg_rpg.save(self.root,self.s)
        self.s=dg_rpg.load(self.root,self.s['id'])

    def act(self, kind, value=None):
        self.save()
        candidate=dg_turn.begin(self.s)
        r=dg_next.outcome(candidate['state'],(kind,value))
        candidate.update(who=r['who'],result=r['text'],intention=r['title'])
        key=dg_hybrid.fingerprint(candidate['state'])
        self.s=dg_turn.finish(self.root,candidate,key,r['text'],scripted=True)
        self.assertEqual(self.s,dg_rpg.load(self.root,self.s['id']))
        return r

    def test_existing_shift_no_upgrade_required(self):
        self.save()
        self.assertFalse(dg_next.enabled(self.s))
        self.assertNotIn('sandbox_next',self.s)
        legacy=dg_rpg.new_game('Тест',19,10)
        self.assertFalse(dg_next.open_day(legacy))
        self.assertFalse(dg_next.calendar(legacy))
        with self.assertRaises(ValueError):dg_next.wait(legacy,5)

    def test_no_browsing_side_effects(self):
        before=copy.deepcopy(self.s)
        for _ in range(3):
            dg_next.calendar(self.s)
            dg_next.routines(self.s)
            dg_next.offer(self.s)
            dg_map.live_positions(self.s)
            dg_next.evidence(self.s)
            dg_next.profile(self.s,'mi')
        self.assertEqual(self.s,before)

    def test_profile_privacy_and_scene_cache(self):
        orig=dg_narrative.event_fingerprint(self.s,'result','mi','test')
        dg_next.configure(self.s,'profile',('mi','voice','Сначала думает, потом отвечает.'))
        dg_next.edit(self.s,'el','conflict','PRIVATE_MARKER')
        self.save()
        ctx={}
        self.assertFalse(dg_next.enrich(ctx,self.s,['el','mi'],'mi'))
        self.assertFalse(ctx)
        self.assertEqual(orig,dg_narrative.event_fingerprint(self.s,'result','mi','test'))
        dg_next.configure(self.s,'toggle',None)
        self.assertNotEqual(orig,dg_narrative.event_fingerprint(self.s,'result','mi','test'))
        self.assertTrue(dg_next.enrich(ctx,self.s,['el','mi'],'mi'))
        self.assertEqual(list(ctx['player_direction']),['mi'])
        self.assertNotIn('PRIVATE_MARKER',json.dumps(dg_consistency.narrator_context(ctx)))
        self.assertFalse(dg_next.enrich({},self.s,['el'],'mi'))
        dg_next.configure(self.s,'reset','mi')
        self.assertFalse(dg_next.profile(self.s,'mi'))
        self.assertTrue(dg_next.profile(self.s,'el'))

    def test_profile_no_raw_card_in_normal_prompt(self):
        dg_next.edit(self.s,'mi','nature','MARKER_ONLY')
        dg_next.configure(self.s,'toggle',None)
        for who in ('mi',None):
            text=json.dumps(dg_narrative.context(self.s,'result',who,'id'))
            self.assertNotIn('MARKER_ONLY',text)
        self.s['place']=dg_rpg.where_is(self.s,'mi')
        self.assertNotIn('MARKER_ONLY',json.dumps(dg_rpg.summary_for_ai(self.s,'mi','test')))

    def test_reject_tags_and_corruption(self):
        for v in ('[jump]', '{b}raw','е'*221,24):
            self.assertFalse(dg_next.allowed(v,220))
        with self.assertRaises(ValueError): dg_next.edit(self.s,'missing','voice','нет')
        with self.assertRaises(ValueError): dg_next.edit(self.s,'mi','unknown','нет')
        for bad in ({'evidence':[0,0]},{'signal':True},{'closed':True},{'story':{}},
                    {'apply_portraits':1},{'last_roll':{}},{'portraits':{'mi':{'voice':'[a]'}}}):
            with self.assertRaises(ValueError):dg_rpg.validate(dict(self.s,sandbox_next=bad))

    def test_clock_calendar_and_card_table(self):
        self.s.update(day=2,slot=1,place='canteen')
        self.s['camp_life']['minute']=955
        self.assertEqual(dg_next.calendar(self.s)[0]['status'],'later')
        dg_next.wait(self.s,5)
        self.assertEqual(dg_next.calendar(self.s)[0]['status'],'here')
        dg_camp.act(self.s,'cards:start')
        self.assertTrue(dg_cards.public(self.s))
        self.assertEqual(dg_next.calendar(self.s)[0]['status'],'locked')
        with self.assertRaises(ValueError): dg_next.wait(self.s,60)
        self.s['slot']=3
        self.s['camp_life']['minute']=1435
        with self.assertRaises(ValueError):dg_next.wait(self.s,5)

    def test_every_day_matches_calendar(self):
        for day in range(1,15):
            self.s['day']=day
            for row in dg_schedule.events(self.s):
                self.s['slot']=2 if row['start']>=1080 else 1
                self.s['camp_life']['minute']=row['start']
                self.s['place']=row['place']
                projected=next(i for i in dg_next.calendar(self.s) if i['key']==row['key'])
                self.assertEqual(projected['status'],'here')
                self.assertEqual(projected['place'],row['place'])

    def test_case_reload_wrong_guess_and_reward_once(self):
        for idx in (2,1,0):
            self.assertIsNone(dg_next.evidence(self.s)[idx][2])
            dg_rpg.move(self.s,dg_next.LEADS[idx][0])
            self.act('lead',idx)
            self.assertTrue(dg_next.evidence(self.s)[idx][2])
            with self.assertRaises(ValueError):dg_next.outcome(self.s,('lead',idx))
        dg_rpg.move(self.s,'radio')
        target=dg_next.digits(self.s)
        self.act('tune',dg_next.step_dial(target,0,-1))
        self.assertFalse(dg_next.data(self.s).get('signal'))
        with self.assertRaises(ValueError):dg_next.outcome(self.s,('solve','timer'))
        self.act('tune',target)
        self.act('solve','sender')
        self.assertFalse(dg_next.data(self.s).get('closed'))
        prior=self.s['stats']['curiosity']
        self.act('solve','timer')
        self.assertEqual(prior+2,self.s['stats']['curiosity'])
        with self.assertRaises(ValueError):dg_next.outcome(self.s,('solve','timer'))

    def test_rollback_no_consumption(self):
        self.s['place']='library'
        self.save()
        plan=dg_turn.begin(self.s)
        dg_next.outcome(plan['state'],('lead',0))
        with self.assertRaises(ValueError):dg_turn.finish(self.root,plan,'test','')
        self.assertEqual(self.s,dg_rpg.load(self.root,self.s['id']))
        self.assertFalse(dg_next.data(self.s))

    def test_d10_failure_recovery_and_success(self):
        seen=set()
        for i in range(25):
            test=copy.deepcopy(self.s)
            test['id']='%032x'%i
            test['energy']=100
            test['place']='square'
            old=self.s
            self.s=test
            dg_next.create(test,'Стенд','Подготовить выставку','square',None,'skill')
            self.act('begin')
            self.act('try')
            won=dg_next.data(self.s)['last_roll']['ok']
            seen.add(won)
            if not won:
                self.assertEqual(dg_next.data(self.s)['story']['stage'],'setback')
                self.act('retry')
            self.assertEqual(dg_next.data(self.s)['story']['stage'],'done')
            with self.assertRaises(ValueError):dg_next.outcome(self.s,('try',None))
            dg_next.archive(self.s)
            self.assertEqual(dg_next.data(self.s)['stories'][0]['stage'],'done')
            self.s=old
            if len(seen)==2: break
        self.assertEqual(seen,{False,True})

    def test_offer_rechecks_presence_and_persists(self):
        invitation=dg_next.offer(self.s)
        self.assertTrue(invitation)
        who=invitation['who']
        self.s['place']='radio'
        with self.assertRaises(ValueError):dg_next.outcome(self.s,('help',(who,'skill')))
        self.s['place']=invitation['place']
        self.act('help',(who,'skill'))
        self.assertFalse(dg_next.offer(self.s))
        self.assertTrue(self.s['personality']['people'][who]['memories'])
        with self.assertRaises(ValueError):dg_next.outcome(self.s,('help',(who,'skill')))

    def test_partner_required_and_relocation(self):
        self.s['place']='radio'
        dg_next.create(self.s,'План','Собрать команду','radio','mi','kindness')
        with self.assertRaises(ValueError):dg_next.outcome(self.s,('begin',None))
        self.s['place']=dg_rpg.where_is(self.s,'mi')
        self.assertIn(self.s['place'],dg_next.PLACES)
        dg_next.configure(self.s,'relocate',None)
        self.act('begin')
        self.assertEqual(dg_next.data(self.s)['story']['stage'],'open')

    def test_map_animation_is_derived_from_positions(self):
        p=dg_map.marker_positions({'square':[('mi','M')]})
        self.assertEqual(dg_map.displacement(p,'mi',*p['mi']),(0,0))
        self.assertEqual(dg_map.displacement(p,'un',0,0),(0,0))
        self.assertEqual(dg_map.displacement(p,'mi',0,0),p['mi'])

    def test_screen_wiring(self):
        s=(ROOT/'don_gen'/'dg_rpg.rpy').read_text(encoding='utf-8')
        self.assertEqual(s.count('instructions += dg_next.enrich('),3)
        self.assertIn('dg_next.outcome(pending["state"], arg)',s)
        self.assertIn('from dg_return_next_episode',s)
        self.assertIn('dg_next_change("wait",5)',s)
        self.assertNotIn('Function(dg_next_change',s)

    def test_schematic_no_overlap_and_real_routes(self):
        import dg_visits
        points=dg_map.schematic_points()
        self.assertEqual(len(points),len(dg_map.SCHEMATIC))
        self.assertTrue(set(points).issubset(dg_rpg.PLACE_NAMES))
        for a,(x,y) in points.items():
            self.assertTrue(135<x<1785 and 80<y<1030)
            for b,(u,v) in points.items():
                if a!=b:self.assertTrue(abs(x-u)>266 or abs(y-v)>110)
        for path in dg_map.SCHEMATIC_LINES:
            for a,b in zip(path,path[1:]):
                self.assertEqual(dg_visits.route(a,b),[a,b])
        self.assertIn('mi',dg_map.schematic_markers({'music':[('mi','M')]}))

    def test_local_frequency_independent_from_ai(self):
        dg_next.configure(self.s,'frequency',('el',0))
        dg_next.configure(self.s,'frequency',('mi',3))
        self.save()
        self.assertFalse(dg_next.enabled(self.s))
        self.assertEqual(dg_next.offer(self.s)['who'],'mi')
        dg_next.configure(self.s,'frequency',('mi',0))
        self.assertFalse(dg_next.offer(self.s))
        dg_next.configure(self.s,'reset','mi')
        self.assertEqual(dg_next.frequency(self.s,'mi'),1)

    def test_actual_narrator_entry_and_model_audit(self):
        import ast, textwrap, dg_stage, dg_backend, dg_adult
        from types import SimpleNamespace
        from unittest.mock import Mock
        source=(ROOT/'don_gen'/'dg_rpg.rpy').read_text(encoding='utf-8')
        tree=ast.parse(textwrap.dedent(source.split('init 1001 python:\n',1)[1].split('\ndefault ',1)[0]))
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in
               ('dg_next_change','dg_rpg_auto_generate','dg_rpg_hybrid_generate','dg_rpg_scene_generate')]
        self.s['place']=dg_rpg.where_is(self.s,'mi')
        dg_next.edit(self.s,'mi','initiative','MARKER_INCLUDE')
        dg_next.edit(self.s,'el','voice','MARKER_EXCLUDE')
        dg_next.configure(self.s,'toggle',None)
        self.save()
        store=SimpleNamespace(dg_rpg_state=self.s,dg_rpg_pending_turn=None)
        client=Mock()
        app=SimpleNamespace(client=client,models=[{'slug':'mock'}],set_status=Mock())
        env=dict(globals(),store=store,dg_rpg_state=self.s,dg_stage=dg_stage,dg_backend=dg_backend,
                 dg_adult=dg_adult,dg_rpg_scene_context=dg_stage.freeze(self.s),dg_rpg_root=lambda:self.root,
                 dg_runtime=SimpleNamespace(app=app),persistent=SimpleNamespace(dg_model='mock',dg_fast_mode=True),
                 dg_rpg_voice_reference=lambda *a:{},dg_rpg_visual_brief=lambda *a:{},unicode=str,basestring=str,
                 renpy=Mock(),logging=__import__('logging'))
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'real_entry','exec'),env)
        prose='[narrator] На дорожке прошелестели сухие листья. Собеседник задумался и на секунду отвернулся, прежде чем ответить на вопрос о планах на вечер.'
        client.generate.side_effect=[prose,'{"valid":true,"issues":[],"claims":[]}']*3
        env['dg_rpg_auto_generate']('result','mi','test','Обычная встреча.')
        plan=dg_hybrid.preview(self.s,'Как проходит день?','npc','mi')
        self.assertEqual(plan['status'],'ready')
        env['dg_rpg_hybrid_generate'](plan)
        env['dg_rpg_scene_generate']('mi','Спросить про сегодняшний день.')
        self.assertEqual(client.generate.call_count,6)
        for call in client.generate.call_args_list[::2]:
            payload=json.loads(call.args[1])
            self.assertIn('MARKER_INCLUDE',json.dumps(payload['player_direction']))
            self.assertNotIn('MARKER_EXCLUDE',call.args[1])
        self.s['place']='library'
        self.save()
        self.assertTrue(env['dg_next_change']('episode',('lead',0)))
        self.assertNotIn('evidence',dg_next.data(dg_rpg.load(self.root,self.s['id'])))
        self.assertIn('evidence',dg_next.data(store.dg_rpg_pending_turn['state']))

    def test_arrival_to_radio_and_story_with_save_reload(self):
        self.s = dg_rpg.new_game('Тест',23,10,camp_life=True)
        for stage in range(4):
            task=next(row for row in dg_next.routines(self.s) if row['key']=='arrival')
            dg_rpg.move(self.s,task['place'])
            self.assertTrue(next(row for row in dg_next.routines(self.s) if row['key']=='arrival')['ready'])
            dg_camp.act(self.s,'arrival')
            self.save()
        self.assertTrue(dg_next.open_day(self.s))
        for idx,(place,title,note) in enumerate(dg_next.LEADS):
            dg_rpg.move(self.s,place)
            self.act('lead',idx)
        dg_rpg.move(self.s,'radio')
        self.act('tune',dg_next.digits(self.s))
        self.act('solve','timer')
        dg_next.create(self.s,'Собрать записи','Сделать дневник наблюдений','radio',None,'curiosity')
        self.act('begin')
        self.act('try')
        if dg_next.data(self.s)['story']['stage']=='setback':
            self.act('retry')
        self.assertTrue(dg_next.data(self.s)['closed'])
        self.assertEqual(dg_next.data(self.s)['story']['stage'],'done')
        self.assertEqual(self.s['day'],1)
        self.assertTrue(self.s['energy']>0)

    def test_every_outcome_needs_correct_location_time_energy(self):
        self.s['place']='library'
        self.s['energy']=0
        with self.assertRaises(ValueError):dg_next.outcome(self.s,('lead',0))
        self.s['energy']=100
        self.s['slot']=3
        self.s['camp_life']['minute']=1431
        with self.assertRaises(ValueError):dg_next.outcome(self.s,('lead',0))
        self.s['finished']=True
        with self.assertRaises(ValueError):dg_next.outcome(self.s,('lead',0))

    def test_abandoned_and_stale_turn_do_not_override_character_edit(self):
        self.s['place']='library'
        self.save()
        turn=dg_turn.begin(self.s)
        r=dg_next.outcome(turn['state'],('lead',0))
        dg_next.edit(self.s,'mi','nature','Тест')
        self.save()
        with self.assertRaises(ValueError):
            dg_turn.finish(self.root,turn,'old',r['text'],scripted=True)
        restored=dg_rpg.load(self.root,self.s['id'])
        self.assertEqual(dg_next.profile(restored,'mi')['nature'],'Тест')
        self.assertFalse(dg_next.data(restored).get('evidence'))
