# -*- coding: utf-8 -*-
import ast
import concurrent.futures
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
BRIDGE=ROOT/'ses_bridge'
sys.path.insert(0,str(ROOT/'don_gen'))
sys.path.insert(0,str(BRIDGE))

def module(name):
    spec=importlib.util.spec_from_file_location('test_dgsc_'+name,BRIDGE/(name+'.py'))
    loaded=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded

worker=module('worker')
link=module('dg_ses_link')
installer=module('install')

def payload():
    return dict(model='old-provider',temperature=.92,thinking={'type':'disabled'},
                response_format={'type':'json_object'},max_tokens=3000,
                messages=[dict(role='system',content='Соблюдай схему сцены'),
                          dict(role='user',content='Первая реплика'),
                          dict(role='assistant',content='Прошлый ответ'),
                          dict(role='user',content='Продолжим работу?')])

SCENE=json.dumps(dict(messages=[dict(type='event',text='Дело сдвинулось.')],
                      world_update=dict(relation_delta=0)),ensure_ascii=False)

class BridgeTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp=Path(folder.name)
        self.game=self.tmp/'steamapps/common/Test/game'
        self.game.mkdir(parents=True)
        self.client=Mock(effective_model='test-model')
        self.client.authenticated.return_value=True
        self.client.generate.return_value=SCENE
        self.store=SimpleNamespace(_ai_day_num=lambda:3,persistent=SimpleNamespace(),
                                   mods={},_ai_set_bg=Mock(),_AI_MOD_VERSION='v28',_ai_request=Mock())
        self.store._AI_CHAR_INFO={'mi':{'name':'A'},'el':{'name':'B'}}
        self.store._AI_CONVERSATION_IDENTITIES=dict(mi='short biography',el='other')
        self.store._AI_CONVERSATION_VOICES=dict(mi='standard voice',el='other')
        self.store._ai_char_info=lambda:self.store._AI_CHAR_INFO
        self.store._ai_character_enabled=lambda c:c in self.store._AI_CHAR_INFO
        self.store._ai_personality=lambda c,default='':'original'
        link._store=self.store
        link.state.update(profiles={},paused=False,preferred='',models=[],usage={},economy=False,background_model='')
        link.state.update(auth=True,source='off',last='',count=0,failed=0)
        self.job=dict(op='generate',source='off',payload=payload(),actor='el',day=3)

    def test_profile_draft_activation_reload_and_reset(self):
        config=SimpleNamespace(gamedir=str(self.game),label_overrides={})
        def install():
            with patch.object(link,'_read',side_effect=[{},{'python':sys.executable}]),patch.object(link,'_invoke',return_value=dict(ok=True,auth=True)):
                link.install(self.store,config)
        install()
        link.choose('bkrr')
        link.save_field('mi','nature','  Тестовый  [профиль]{b}\n')
        link.save_field('mi','voice','я'*300)
        link.save_field('mi','source','mi_dj')
        self.assertEqual(self.store._ai_personality('mi'),'original')
        self.assertEqual(link.actor_source('mi'),'bkrr')
        link.save_field('mi','mode','extend')
        self.assertTrue(self.store._ai_personality('mi').startswith('Характер: Тестовый профильb'))
        self.assertTrue(self.store._ai_personality('mi').endswith('original'))
        self.assertEqual(len(link.profile('mi')['voice']),220)
        self.assertEqual(link.actor_source('mi'),'mi_dj')
        self.assertEqual(self.store._ai_personality('el'),'original')
        self.assertEqual(link.actor_source('el'),'bkrr')
        link.save_field('mi','mode','replace')
        link.state['profiles']={}
        install()
        self.assertNotIn('original',self.store._ai_personality('mi'))
        self.assertIn('профиль',self.store._ai_personality('mi'))
        self.store._ai_character_enabled=lambda c:False
        self.assertEqual(self.store._ai_personality('mi'),'original')
        self.assertEqual(link.actor_source('mi'),'bkrr')
        link.save_field('mi','reset',None)
        self.assertNotIn('mi',self.store.persistent.dg_ses_profiles)

    def test_group_scene_biography_and_voice(self):
        config=SimpleNamespace(gamedir=str(self.game),label_overrides={})
        with patch.object(link,'_read',side_effect=[{},{'python':sys.executable}]),patch.object(link,'_invoke',return_value=dict(ok=True,auth=True)):
            link.install(self.store,config)
        identities=self.store._AI_CONVERSATION_IDENTITIES
        voices=self.store._AI_CONVERSATION_VOICES
        link.save_field('mi','nature','custom')
        link.save_field('mi','voice','short phrases')
        self.assertEqual(identities.get('mi'),'short biography')
        self.assertEqual(voices.get('mi'),'standard voice')
        link.save_field('mi','mode','extend')
        self.assertIn('short biography',identities.get('mi'))
        self.assertIn('custom',identities.get('mi'))
        self.assertEqual(voices.get('mi'),'short phrases. standard voice')
        link.save_field('mi','mode','replace')
        self.assertNotIn('short biography',identities.get('mi'))
        self.assertEqual(voices.get('mi'),'short phrases')
        self.assertEqual(voices.get('el'),'other')
        link.save_field('mi','mode','off')
        self.assertEqual(identities.get('mi'),'short biography')
        self.assertEqual(voices.get('mi'),'standard voice')

    def test_profile_source_no_world_or_draft_leaks(self):
        link.save_field('mi','drive','секрет черновика')
        link.save_field('mi','source','off')
        link.choose('bkrr')
        link._request=lambda char:link.portal(json.dumps(payload()))
        with patch.object(link,'_invoke',return_value=dict(ok=True,content=SCENE)) as invoke:
            link.request('mi')
            self.assertEqual(invoke.call_args.args[0]['source'],'bkrr')
            link.save_field('mi','mode','replace')
            link.request('mi')
            self.assertEqual(invoke.call_args.args[0]['source'],'off')
            link.request('el')
            self.assertEqual(invoke.call_args.args[0]['source'],'bkrr')
            link.portal(json.dumps(payload()))
            self.assertEqual(invoke.call_args.args[0]['source'],'off')
            for call in invoke.call_args_list:
                self.assertNotIn('секрет',json.dumps(call.args[0],ensure_ascii=False))

    def test_pause_no_queued_calls(self):
        with patch.object(link,'_invoke',return_value=dict(ok=True,content=SCENE)) as invoke:
            link.pause()
            self.assertFalse(link.ready())
            self.assertEqual(link.probe(),link.ERRORS['paused'])
            self.assertIn('error',json.loads(link.portal(json.dumps(payload()))[0]))
            self.assertEqual(link.run(self.job,1)['error'],'paused')
            invoke.assert_not_called()
            self.assertTrue(self.store.persistent.dg_ses_paused)
            link.pause()
            self.assertTrue(link.ready())
            link.portal(json.dumps(payload()))
            invoke.assert_called_once()

    def test_account_model_and_unavailable_choice(self):
        self.client.list_models.return_value=[dict(slug='gpt-4'),dict(slug='gpt-5')]
        with patch.object(link,'_invoke',side_effect=lambda j,t:worker.run(j,self.game,self.tmp,self.client)):
            link.control('check')
            self.assertEqual(link.state['models'],['gpt-4','gpt-5'])
            self.assertEqual(link.select_model('bogus'),link.ERRORS['model'])
            link.select_model('gpt-4')
            link.portal(json.dumps(payload()))
            self.assertEqual(self.client.generate.call_args.kwargs['model'],'gpt-4')
            self.client.list_models.return_value=[dict(slug='gpt-5')]
            self.assertIn('error',json.loads(link.portal(json.dumps(payload()))[0]))
            self.client.generate.assert_called_once()
            link.select_model('')
            link.portal(json.dumps(payload()))
            self.assertIsNone(self.client.generate.call_args.kwargs['model'])
            link.control('logout')
            self.assertFalse(link.ready())
            self.assertFalse(link.state['models'])

    def test_errors_are_redacted(self):
        for code,kind in [(401,'login'),(403,'denied'),(429,'limit'),(502,'service'),(400,'provider')]:
            error=worker.provider_error(Exception('sensitive HTTP %d'%code))
            self.assertNotIn('sensitive',str(error))
            self.assertEqual(error['error'],kind)

    def test_real_client_with_fake_sse(self):
        from io import BytesIO
        client=worker.dg_backend.Client(str(self.tmp))
        models=BytesIO(b'{"models":[{"slug":"gpt-5"},{"slug":"gpt-4"}]}')
        events=[dict(type='response.output_text.delta',delta=SCENE),
                dict(type='response.completed',response=dict(status='completed'))]
        stream=BytesIO(b''.join(b'data: '+json.dumps(event).encode()+b'\n\n' for event in events))
        self.job['model']='gpt-4'
        with patch.object(client,'authenticated',return_value=True),patch.object(client,'_authorized',side_effect=[models,stream]) as post:
            out=worker.run(self.job,self.game,self.tmp,client)
        self.assertEqual(out['content'],SCENE)
        self.assertEqual(post.call_count,2)
        route,body=post.call_args.args
        self.assertEqual(route,'/responses')
        sent=json.loads(body)
        self.assertFalse(sent['store'])
        self.assertEqual(sent['model'],'gpt-4')
        self.assertFalse(sent['tools'])
        self.assertNotIn('old-provider',str(body))

    def test_economy_routing_and_usage(self):
        link.state.update(background_model='gpt-small',preferred='gpt-large',economy=True)
        def invoke(job,t):
            return dict(ok=True,content=SCENE,usage=dict(input_tokens=800,output_tokens=200,total_tokens=1000,cached_tokens=500))
        with patch.object(link,'_invoke',side_effect=invoke) as inv:
            link.portal(json.dumps(payload()))
            self.assertEqual(inv.call_args.args[0]['model'],'gpt-small')
            link._request=lambda c:link.portal(json.dumps(payload()))
            link.request('mi')
            self.assertEqual(inv.call_args.args[0]['model'],'gpt-large')
            self.assertTrue(inv.call_args.args[0]['economy'])
            self.assertEqual(link.state['usage']['Диалоги']['cached_tokens'],500)
            self.assertEqual(link.state['usage']['Фон и прочее']['total_tokens'],1000)
        self.job['economy']=True
        def generate(*args,**kwargs):
            kwargs['trace']['response']={'usage':{'input_tokens':42,'output_tokens':10,'total_tokens':52,'input_tokens_details':{'cached_tokens':16}}}
            return SCENE
        self.client.generate.side_effect=generate
        result=worker.run(self.job,self.game,self.tmp,self.client)
        self.assertEqual(result['usage']['total_tokens'],52)
        self.assertEqual(result['usage']['cached_tokens'],16)
        self.assertIn('экономно',self.client.generate.call_args.args[0])

    def test_study_preserves_manual_fields(self):
        link.save_field('mi','nature','manual')
        link.save_field('mi','source','bkrr')
        self.client.generate.return_value=json.dumps(dict(nature='new',voice='brief',drive='curious'))
        def invoke(job,t):
            with patch.object(worker,'references',return_value=['abstract test utterance one','abstract test utterance two']):
                return worker.run(job,self.game,self.tmp,self.client)
        with patch.object(link,'_invoke',side_effect=invoke):
            link.study_source('mi')
        self.assertEqual(link.profile('mi')['nature'],'manual')
        self.assertEqual(link.profile('mi')['voice'],'brief')
        self.assertEqual(link.profile('mi')['mode'],'off')
        self.client.generate.assert_called_once()

    def test_shift_agenda_and_backup(self):
        world=link.dg_ses_world
        snap={'world_state':{'day':3},'daily_memory':{}}
        save=self.tmp/'ailive-1.json'
        self.store._ai_wm_custom=lambda:False
        self.store._ai_weave_days=lambda plan:(1,3,7)
        self.store._AI_SCHEDULE={(2,2):'camp_activity'}
        self.store._ai_locations=lambda:{'bg int_dining_hall_people':{}}
        self.store._ai_sched_make_plan=lambda day:{'mi':{'src':'default','slots':[{'loc':'test','act':'rest'} for i in range(8)]},'el':{'src':'status:injured','slots':[{} for i in range(8)]}}
        self.store._ai_snapshot_data=lambda:snap
        self.store._ai_save_path=lambda slot:str(save)
        self.store._ai_write_json_save=lambda slot:False
        self.store._ai_read_json_save=lambda slot:None
        self.store._ai_jsonclean=lambda data:data
        world.install(self.store)
        world.configure('days',21)
        self.assertEqual(self.store._AI_SHIFT_DAYS,21)
        self.assertEqual(self.store._AI_SCHEDULE.get((9,2)),'camp_activity')
        self.assertIsNone(self.store._AI_SCHEDULE.get((23,2)))
        self.assertEqual(self.store._ai_weave_days({}),(1,8,21))
        self.assertEqual(self.store._ai_sched_make_plan(3)['mi']['slots'][1]['loc'],'test')
        world.configure('agenda',None)
        plan=self.store._ai_sched_make_plan(4)
        self.assertEqual(plan['mi']['slots'][1]['loc'],'test')
        self.assertEqual(plan['el']['slots'][1],{})
        self.assertEqual(world.agenda_delta(3,539,541),[(540,'Завтрак')])
        self.assertTrue(self.store._ai_write_json_save('slot'))
        snap['world_state']['day']=4
        self.assertTrue(self.store._ai_write_json_save('slot'))
        self.assertEqual(json.loads(save.read_text())['world_state']['day'],4)
        bak=Path(str(save)+'.bak')
        self.assertEqual(json.loads(bak.read_text())['world_state']['day'],3)
        with patch.object(world,'replace_file',side_effect=OSError('simulated replacement failure')):
            self.assertFalse(self.store._ai_write_json_save('slot'))
        self.assertEqual(json.loads(save.read_text())['world_state']['day'],4)
        save.write_text('{bad')
        self.assertEqual(self.store._ai_read_json_save('slot')['world_state']['day'],3)
        save.unlink()
        self.assertIsNone(self.store._ai_read_json_save('slot'))

    def test_local_initiative_cooldown(self):
        world=link.dg_ses_world
        self.store._ai_wm_custom=lambda:False
        self.store._ai_pick_random_scene=lambda hero:None
        self.store._ai_day_num=lambda:2
        self.store._ai_minute=lambda:600
        data=SimpleNamespace(ai_world_state={})
        self.store._ai_run_data=lambda:data
        self.store._ai_hero_loc=lambda:'near'
        self.store._ai_gs_free=lambda c,d,t,n:c=='mi'
        self.store._ai_where_t=lambda c,d,t:{'loc':'near'}
        self.store._ai_affinity=lambda c:0
        self.store._ai_travel_min=lambda a,b:0
        self.store._ai_phase_tod=lambda:'day'
        self.store._ai_loc_to_bg=lambda loc,tod:loc+'_'+tod
        world.install(self.store)
        world.configure('initiative',None)
        with patch.object(world.random,'random',return_value=0):
            self.assertEqual(world.approach('test')['char'],'mi')
            self.assertIsNone(world.approach('test'))
        self.assertEqual(data.ai_world_state['dg_ses_initiative']['count'],1)

    def test_p4_scene_privacy_search_outfit_and_meals(self):
        w=link.dg_ses_world
        st=self.store
        st.persistent.dg_ses_agenda=True
        st.persistent.dg_ses_initiative=True
        st._ai_wm_custom=lambda:False
        st._ai_day_num=lambda:2
        st._ai_minute=lambda:800
        st._ai_scene_t0=780
        st._ai_scene_turns=5
        st._ai_scene_extra=0
        st._ai_scene_act=None
        st._ai_bg='bg int_musclub'
        st._ai_order=['mi']
        st._ai_char_info=lambda:{'mi':{'name':'Мику','outfits':['pioneer','swim']},'dv':{'name':'Алиса','outfits':['pioneer']}}
        st._ai_char_status=lambda c:'alive'
        st._ai_gs_free=lambda c,d,t,n:True
        st._ai_where_t=lambda c,d,t:{'state':'idle','loc':'bg ext_square' if c=='dv' else st._ai_bg}
        st._ai_bg_base=lambda bg:bg
        st._ai_travel_min=lambda a,b:0 if a==b else 4
        st._ai_locations=lambda:{x:{} for x in ('bg int_musclub','bg ext_square','bg int_dining_hall_people','bg ext_beach','bg ext_path')}
        st._ai_phase_tod=lambda:'day'
        st._ai_loc_to_bg=lambda loc,tod:loc
        st._ai_default_outfit=lambda c:'pioneer'
        st._ai_scene_outfits={}
        st._ai_run_data=lambda:SimpleNamespace(ai_world_state={},ai_full_history={})
        st._ai_log_note=Mock()
        st._ai_prepare_dialogue_response=lambda value,focus:value
        st._ai_scene_cost=lambda turns,extra=0,activity=None:min(120,10+6*turns)+extra
        st._ai_day_line=lambda c,d:[(420,1500,'idle','bg ext_square','bg ext_square')]
        w.install(st)
        with patch.dict(w.SCENE,{},clear=True),patch.object(w.random,'random',return_value=0):
            plan=w.build_plan('mi','Привет')
            self.assertEqual(plan['guest'],'dv')
            w.SCENE['plan']=plan
            result=w.prepare({'messages':[{'type':'speech','speaker':'mi','text':'Привет'}]},'mi')
            self.assertIn('dv',[m.get('speaker') for m in result['messages'] if m['type']=='enter'])
            st._ai_bg='bg ext_path'
            w.SCENE['plan']=w.build_plan('mi','Поговорим наедине')
            self.assertTrue(w.SCENE['plan']['privacy'])
            result=w.prepare({'messages':[{'type':'enter','speaker':'dv'},{'type':'speech','speaker':'dv','text':'Привет'}]},'mi')
            self.assertFalse(result['messages'])
            w.SCENE.clear();st._ai_bg='bg int_musclub'
            plan=w.build_plan('mi','Давай пойдём искать Алису')
            self.assertEqual(plan['search'],('dv','bg ext_square'))
            w.SCENE['plan']=plan
            result=w.prepare({'messages':[{'type':'speech','speaker':'mi','text':'Давай, пошли.'}]},'mi')
            self.assertTrue(any(m['type']=='scene' for m in result['messages']))
            self.assertTrue(any(m['type']=='enter' and m['speaker']=='dv' for m in result['messages']))
            w.SCENE['plan']=plan
            result=w.prepare({'messages':[{'type':'speech','speaker':'mi','text':'Нет, не хочу.'}]},'mi')
            self.assertFalse(any(m['type']=='scene' for m in result['messages']))
            self.assertNotIn('search',w.build_plan('mi','Не будем искать Алису'))
            st._ai_bg='bg ext_beach'
            self.assertEqual(st._ai_scene_outfits.setdefault('mi','pioneer'),'pioneer')
            self.assertEqual(st._ai_scene_outfits.setdefault('mi','swim'),'swim')
            self.assertEqual(st._ai_scene_outfits.setdefault('mi','invalid'),'swim')
            self.assertEqual(st._ai_scene_cost(50),310)
            st._ai_scene_t0=None
            rows=st._ai_day_line('dv',2)
            self.assertIn((840,870,'idle',w.DINING,w.DINING),rows)
            self.assertIn((836,840,'walk','bg ext_square',w.DINING),rows)
            self.assertTrue(all(a[1]==b[0] for a,b in zip(rows,rows[1:])))

    def test_external_save_unicode_and_invalid_snapshot(self):
        world=link.dg_ses_world
        path=self.tmp/'сейв №1.json'
        first=json.dumps({'world_state':{'day':1},'note':'АБВ'},ensure_ascii=False).encode('utf-8')
        second=json.dumps({'world_state':{'day':2}},ensure_ascii=False).encode('utf-8')
        self.assertTrue(world.external_save(str(path),first,sys.executable)['ok'])
        self.assertTrue(world.external_save(str(path),second,sys.executable)['ok'])
        backup=Path(str(path)+'.bak')
        self.assertEqual(path.read_bytes(),second)
        self.assertEqual(backup.read_bytes(),first)
        result=world.external_save(str(path),b'{broken',sys.executable)
        self.assertFalse(result['ok'])
        self.assertEqual(result['phase'],'snapshot-format')
        self.assertEqual(path.read_bytes(),second)
        self.assertEqual(backup.read_bytes(),first)

    def test_roundtrip(self):
        def simulate(job,_timeout):
            self.assertEqual(set(job['payload']),{'max_tokens','response_format','messages'})
            self.assertNotIn('private-candidate',json.dumps(job))
            self.assertNotIn('old-provider',json.dumps(job))
            return worker.run(job,self.game,self.tmp,self.client)
        with patch.object(link,'_invoke',side_effect=simulate):
            raw,err=link.portal(json.dumps(payload()).encode('utf-8'),candidate='private-candidate')
        self.assertIsNone(err)
        choice=json.loads(raw)['choices'][0]
        self.assertEqual(choice['message']['content'],SCENE)
        self.assertEqual(choice['finish_reason'],'stop')
        rules,prompt=self.client.generate.call_args.args
        self.assertIn('Соблюдай схему',rules)
        self.assertEqual(json.loads(prompt)['messages'],payload()['messages'][1:])

    def test_text_background(self):
        self.job['payload'].pop('response_format')
        self.job['actor']=None
        self.job['source']='bkrr'
        self.client.generate.return_value='Текст без JSON'
        self.assertEqual(worker.run(self.job,self.game,self.tmp,self.client)['content'],'Текст без JSON')
        self.assertNotIn('voice_samples',self.client.generate.call_args.args[1])

    def test_synthetic_live_check_uses_no_world_data(self):
        self.store._ai_decode_dialogue_response=Mock(return_value=dict(ok=True))
        self.store._ai_day_num=Mock(side_effect=AssertionError())
        link.state['source']='bkrr'
        with patch.object(link,'_invoke',return_value=dict(ok=True,content=SCENE)) as invoke:
            self.assertIn('пройдена',link.control('probe'))
            job=invoke.call_args.args[0]
            self.assertIsNone(job['actor'])
            self.assertEqual(job['source'],'off')
            self.assertEqual(len(job['payload']['messages']),1)
            self.store._ai_decode_dialogue_response.assert_called_once_with(SCENE,'stop',require_complete=True)
            self.store._ai_decode_dialogue_response.return_value=dict(ok=False)
            self.assertEqual(link.control('probe'),link.ERRORS['format'])

    def test_bad_json_rejected_and_fences_trimmed(self):
        for text in ['','{','[1]','false']:
            self.client.generate.return_value=text
            with self.assertRaises(ValueError):
                worker.run(self.job,self.game,self.tmp,self.client)
        self.client.generate.return_value='```json\n'+SCENE+'\n```'
        self.assertEqual(worker.run(self.job,self.game,self.tmp,self.client)['content'],SCENE)
        for msg in [[{'role':'tool','content':'go'}],[],[{'role':'user','content':[]}]]:
            with self.assertRaises(ValueError):
                worker.request_parts(dict(messages=msg))

    def test_real_bkrr_source_filter(self):
        root=self.tmp/'bkrr-root'
        days=root/'bkrr/days'
        days.mkdir(parents=True)
        (root/'bkrr/bkrr.rpy').touch()
        (days/'bkrr_day1.rpy').write_text('label example:\n    el "Вчера у нас на столе лежал чертёж."\n    dv "Это совсем другой участник."\n',encoding='utf-8')
        (days/'bkrr_day9.rpy').write_text('label example:\n    el "Эти дни ещё не наступили."\n',encoding='utf-8')
        with patch.dict(os.environ,DON_GEN_BKRR_ROOT=str(root)):
            self.job['source']='bkrr'
            out=worker.run(self.job,self.game,self.tmp,self.client)
            data=json.loads(self.client.generate.call_args.args[1])
            self.assertEqual(out['samples'],1)
            self.assertEqual(data['voice_samples']['examples'],['Вчера у нас на столе лежал чертёж.'])
            self.assertNotIn(str(root),str(data))
            self.job['source']='off'
            self.assertEqual(worker.run(self.job,self.game,self.tmp,self.client)['samples'],0)

    def test_real_7dl_route_and_day(self):
        root=self.tmp/'seven'
        (root/'scenario_alt/Pics').mkdir(parents=True)
        for route in ['mi_7dl','mi_dj','mi_cl']:
            (root/('text_'+route+'.rpy')).write_text(
                'label sdl_day1_'+route+'_start:\n    el "Сегодня у нас новая задача '+route+'."\n'
                '    dv "Никому не видимый пример."\n'
                'label sdl_day6_'+route+'_start:\n    el "Далёкое будущее смены."\n',encoding='utf-8')
        with patch.dict(os.environ,DON_GEN_7DL_ROOT=str(root)):
            for route in ['mi_7dl','mi_dj','mi_cl']:
                self.job['source']=route
                result=worker.run(self.job,self.game,self.tmp,self.client)
                self.assertEqual(result['samples'],1)
                data=json.loads(self.client.generate.call_args.args[1])
                self.assertEqual(data['voice_samples']['examples'],['Сегодня у нас новая задача '+route+'.'])

    def test_local_backgrounds_and_fallback(self):
        seven=self.tmp/'seven'
        bkrr=self.tmp/'bk'
        for rel in ['bg/bg_ext_square_day.jpg','CE/bg/ext_square_day.png','bg/ext_square_day.rpy']:
            path=seven/'scenario_alt/Pics'/rel
            path.parent.mkdir(parents=True,exist_ok=True)
            path.touch()
        music=bkrr/'bkrr/images/bg/ext_music_club_verandah_day.jpg'
        music.parent.mkdir(parents=True)
        music.touch()
        art=worker.backgrounds(str(seven),str(bkrr))
        self.assertEqual(len(art['seven']),1)
        self.assertTrue(art['seven']['bg ext_square_day'].endswith('/CE/bg/ext_square_day.png'))
        self.assertEqual(art['bkrr']['bg ext_musclub_day'],music.as_posix())
        self.store.renpy=Mock()
        self.store.im=Mock()
        self.store._ai_locations=lambda:[]
        link._scene=Mock()
        link.state['art']=art
        link.choose_visual('bkrr')
        link.set_scene('bg ext_musclub_day')
        self.store.renpy.show.assert_called_once()
        self.assertFalse(link._scene.called)
        music.unlink()
        link.set_scene('bg ext_musclub_day')
        link._scene.assert_called_once_with('bg ext_musclub_day')
        link.choose_visual('off')
        self.assertEqual(self.store.persistent.dg_ses_visual,'off')

    def test_hooks_and_offline(self):
        config=SimpleNamespace(gamedir=str(self.game),label_overrides={})
        original=Mock()
        self.store._ai_portal_post=original
        self.store._ai_request=lambda char:link.portal(json.dumps(payload()))
        with patch.object(link,'_read',side_effect=[{},{'python':sys.executable}]),patch.object(link,'_invoke',return_value=dict(ok=True,auth=False)) as invoke:
            link.install(self.store,config)
            self.assertEqual(config.label_overrides['ai_key_settings'],'dgsc_account')
            self.assertEqual(json.loads(self.store._ai_request('el')[0])['error']['code'],'upstream_unavailable')
            self.assertEqual(invoke.call_count,1)
            for attr in ('_chat_request','_ChatStream','_AiPlayerChat','_ai_save_api_key','_ai_paste_key'):
                with self.assertRaises(RuntimeError):
                    getattr(self.store,attr)()
            self.assertFalse(original.called)
            link.state['auth']=True
            invoke.side_effect=RuntimeError('sensitive-exception')
            raw,err=self.store._ai_request('el')
            self.assertEqual(json.loads(raw)['error']['code'],'upstream_unavailable')
            self.assertNotIn('sensitive-exception',raw)
            self.assertFalse(original.called)

    def test_background_and_speakers_isolated(self):
        link.state['source']='bkrr'
        def original(actor):
            self.assertEqual(link.TLS.actor,actor)
            if actor=='bad':
                raise ValueError()
            return link.portal(json.dumps(payload()))
        link._request=original
        def invoke(job,timeout):
            return dict(ok=True,content=job['actor'] or 'background')
        with patch.object(link,'_invoke',side_effect=invoke):
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                results=list(pool.map(link.request,['el','dv','sl','sh']*3))
            self.assertEqual([json.loads(r[0])['choices'][0]['message']['content'] for r in results],['el','dv','sl','sh']*3)
            with self.assertRaises(ValueError):
                link.request('bad')
            self.assertIsNone(link.TLS.actor)
            self.assertIn('background',link.portal(json.dumps(payload()))[0])

    def test_install_reinstall_remove_and_worker(self):
        manifest=json.loads((BRIDGE/'v28.json').read_text(encoding='utf-8'))
        with self.assertRaises(ValueError):
            installer.apply(self.game)
        data=b'fixture'
        with (self.game/'ses-assets.rpa').open('wb') as f:
            f.truncate(226000493)
        for path in manifest:
            script=self.game/path
            script.parent.mkdir(parents=True,exist_ok=True)
            script.write_bytes(data)
        with self.assertRaises(ValueError):
            installer.apply(self.game)
        dest=self.game/'mods'/installer.NAME
        self.assertFalse(dest.exists())
        with patch.object(installer.hashlib,'sha256',side_effect=[Mock(hexdigest=lambda d=d:d) for d in manifest.values()]*4):
            installer.apply(self.game.parent)
            installer.apply(self.game)
            self.assertIn('P6.0-alpha2 OK',installer.apply(self.game,'doctor'))
            with patch.object(installer,'health',side_effect=ValueError('bad Python')):
                with self.assertRaises(ValueError):
                    installer.apply(self.game)
        self.assertTrue((dest/'connector.rpy').exists())
        self.assertTrue(all((self.game/k).read_bytes()==data for k in manifest))
        self.assertFalse((self.game/'ai_api_key.txt').exists())
        with patch.object(link,'_python',sys.executable),patch.object(link,'ROOT',str(dest)),patch.dict(os.environ,LOCALAPPDATA=str(self.tmp)):
            self.assertFalse(link._invoke({'op':'status'},15)['auth'])
            self.assertEqual(link._invoke(self.job,15)['error'],'login')
        (dest/'worker/worker.py').write_text('pass')
        with self.assertRaises(ValueError):
            installer.health(dest)
        installer.apply(self.game,'remove')
        self.assertFalse(dest.exists())
        self.assertTrue((self.game/'ses-assets.rpa').is_file())

    def test_talk_overlay_mouse_key_dispatch_and_cleanup(self):
        self.store._ai_log_note=Mock()
        screen=SimpleNamespace(scope={'_ask_close':False,'pending':None})
        engine=SimpleNamespace(show_screen=Mock(),hide_screen=Mock(),
                               get_screen=lambda name:screen if name=='ai_player_input_screen' else None)
        mapping=(('nav','mouse'),('look','key'),('silent','mouse'))
        def original(name,*args,**kwargs):
            self.assertTrue(link.talk_controls_active())
            command,source=next(commands)
            self.assertIsNone(link.talk_command('send','mouse'))
            return link.talk_command(command,source)
        commands=iter(mapping)
        engine.call_screen=original
        with patch.object(link,'_talk_engine',None),patch.object(link,'_talk_original',None),patch.object(link,'_talk_open',False):
            link.install_talk_controls(engine)
            link.install_talk_controls(engine) # idempotent
            for command,source in mapping:
                self.assertEqual(engine.call_screen('ai_player_input_screen','private text'),command)
                self.assertFalse(link.talk_controls_active())
            self.assertEqual(engine.show_screen.call_count,3)
            self.assertEqual(engine.hide_screen.call_count,3)
            logs=' '.join(c.args[0] for c in self.store._ai_log_note.call_args_list)
            self.assertIn('action nav mouse',logs)
            self.assertIn('action look key',logs)
            self.assertIn('action silent mouse',logs)
            self.assertIn('result look',logs)
            self.assertNotIn('private text',logs)

    def test_talk_overlay_guards_and_other_screens(self):
        self.store._ai_log_note=Mock()
        screen=SimpleNamespace(scope={'_ask_close':False,'pending':None})
        screens={'ai_player_input_screen':screen}
        engine=SimpleNamespace(show_screen=Mock(),hide_screen=Mock(),
                               get_screen=screens.get)
        def original(name,*args,**kwargs):
            if name!='ai_player_input_screen' or kwargs.get('pending') or len(args)>1:
                self.assertFalse(link.talk_controls_active())
                return 'untouched'
            screen.scope['_ask_close']=True
            self.assertIsNone(link.talk_command('nav','key'))
            screen.scope['_ask_close']=False
            screen.scope['pending']='item'
            self.assertIsNone(link.talk_command('look','mouse'))
            screen.scope['pending']=None
            for other in ('ai_mod_game_menu','ai_loading_screen','dgsc_settings'):
                screens[other]=object()
                self.assertIsNone(link.talk_command('silent','key'))
                del screens[other]
            self.assertTrue(link.talk_controls_active())
            raise RuntimeError('interaction interrupted')
        engine.call_screen=original
        with patch.object(link,'_talk_engine',None),patch.object(link,'_talk_original',None),patch.object(link,'_talk_open',False):
            link.install_talk_controls(engine)
            self.assertEqual(engine.call_screen('ai_actions','mi'),'untouched')
            self.assertEqual(engine.call_screen('ai_player_input_screen','hero',pending='item'),'untouched')
            self.assertEqual(engine.call_screen('ai_player_input_screen','hero','item'),'untouched')
            engine.show_screen.assert_not_called()
            with self.assertRaises(RuntimeError):
                engine.call_screen('ai_player_input_screen','hero')
            engine.hide_screen.assert_called_once_with('dgsc_talk_controls')
            self.assertFalse(link.talk_controls_active())

    def test_talk_overlay_original_on_show_failure(self):
        self.store._ai_log_note=Mock()
        original=Mock(return_value='send')
        engine=SimpleNamespace(call_screen=original,show_screen=Mock(side_effect=RuntimeError()),hide_screen=Mock())
        with patch.object(link,'_talk_engine',None),patch.object(link,'_talk_original',None),patch.object(link,'_talk_open',False):
            link.install_talk_controls(engine)
            self.assertEqual(engine.call_screen('ai_player_input_screen','hero'),'send')
            original.assert_called_once_with('ai_player_input_screen','hero')
            self.assertFalse(link.talk_controls_active())
            engine.hide_screen.assert_not_called()

    def test_renpy_script_init(self):
        src=(BRIDGE/'connector.rpy.in').read_text(encoding='utf-8')
        init=textwrap.dedent(src.split('init 1500 python:\n')[1].split('\nscreen ')[0])
        ast.parse(init)
        self.assertIn('label dgsc_account:',src)
        self.assertNotIn('ai_api_key.txt',src)

if __name__=='__main__':
    unittest.main()
