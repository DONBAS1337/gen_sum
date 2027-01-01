# -*- coding: utf-8 -*-
"""Optional local lifecycle settings for an installed v28. Python 2.7 compatible."""
from __future__ import unicode_literals
import os
import json
import tempfile
import threading
import random
import re
import subprocess
import sys
if __name__!='__main__':
    import dg_ses_cg
    import dg_ses_story
    import dg_ses_psychology

DAYS=(7,14,21,30,60)
AGENDA=((420,u'Подъём'),(450,u'Зарядка'),(480,u'Линейка'),(540,u'Завтрак'),(600,u'Занятия'),
        (840,u'Обед'),(900,u'Тихий час'),(960,u'Свободное время'),
        (1080,u'Ужин'),(1140,u'Вечерние мероприятия'),(1350,u'Отбой'))
LOCK=threading.RLock()
S=None
ORIG={}
SAVE_PYTHON=None
LAST_SAVE_ERROR=u""

def option(key,default):
    value=getattr(S.persistent,'dg_ses_'+key,default)
    return default if value is None else value

def configure(key,value):
    if key=='days' and value in DAYS:
        S.persistent.dg_ses_days=value
        S._AI_SHIFT_DAYS=value
        return u'Длина смены для всех сохранений: %d дней.' % value
    if key in ('agenda','initiative','story','psychology'):
        val=not option(key,key in ('story','psychology'))
        setattr(S.persistent,'dg_ses_'+key,val)
        return u'Включено.' if val else u'Выключено.'
    return u'Нет изменений.'

def active():
    return not S._ai_wm_custom()

def weave_days(plan):
    days=ORIG['weave'](plan)
    if not active() or not days:
        return days
    length=option('days',7)
    if length==7:
        return days
    # Keep the story order; spread the seven-day cadence across longer shifts.
    return tuple(1+((int(d)-1)*(length-1)+3)//6 for d in days)

class WeeklySchedule(dict):
    def get(self,key,default=None):
        value=dict.get(self,key,default)
        if isinstance(key,tuple) and len(key)==2 and type(key[0]) is int and key[0]>7 and key[0]<=option('days',7) and active():
            return dict.get(self,((key[0]-1)%7+1,key[1]),default)
        return value

def schedule(day):
    # Keep the original plans; meal windows are resolved by day_line.
    return ORIG['plan'](day)

def gathering_due():
    if not option('agenda',False) or not active():return ORIG['gathering']()
    day,minute=S._ai_day_num(),S._ai_minute()
    if day==1 and 480<=minute<1200 and not getattr(S.persistent,'ai_skip_gatherings',False) and not S._ai_time_must_sleep():
        ws=S._ai_run_data().ai_world_state
        plan=ws.get('camp_gathering') or {}
        if plan.get('day')!=day:
            plan=dict(day=1,id='lineup',status='planned',welcome=True);ws['camp_gathering']=plan
        return plan if plan.get('status') in ('planned','called') else None
    if minute<480:return None
    plan=ORIG['gathering']()
    if plan and plan.get('status')=='planned':plan['id']='lineup'
    return plan

def agenda_delta(day,before,after):
    return [(minute,name) for minute,name in AGENDA if before<minute<=after]

def spend(minutes,*args,**kwargs):
    day=S._ai_day_num()
    before=S._ai_minute()
    result=ORIG['spend'](minutes,*args,**kwargs)
    if option('agenda',False) and active() and S._ai_day_num()==day:
        due=agenda_delta(day,before,S._ai_minute())
        if due:
            try:
                ws=S._ai_run_data().ai_world_state
                seen=ws.setdefault('dg_ses_agenda',{})
                if seen.get('day')!=day:
                    seen.clear()
                    seen['day']=day
                    seen['minutes']=[]
                for minute,name in due:
                    if minute not in seen['minutes']:
                        seen['minutes'].append(minute)
                        S._ai_notify(u'%02d:%02d · %s' % (minute//60,minute%60,name))
                        if minute in (540,840,1080):horn()
            except Exception:
                pass # Notification unavailable during screen teardown.
    return result

def sleep(*args,**kwargs):
    result=ORIG['sleep'](*args,**kwargs)
    if option('agenda',False) and active():
        try:
            S._ai_notify(u'07:00 · Подъём')
        except Exception:
            pass
    return result

def approach(hero):
    if not option('initiative',False) or not active():
        return ORIG['approach'](hero)
    ws=S._ai_run_data().ai_world_state
    day,minute=S._ai_day_num(),S._ai_minute()
    now=(day-1)*1440+minute
    mark=ws.setdefault('dg_ses_initiative',{})
    if mark.get('day')!=day:
        mark.clear()
        mark.update(day=day,count=0,last=-9999)
    if mark['count']>=3 or now-mark['last']<75:
        return None
    if now-mark.get('check',-9999)<10:
        return None
    mark['check']=now
    original=ORIG['approach'](hero)
    if original and original.get('char') in S._ai_char_info() and nearby(original['char'],S._ai_hero_loc(),day,minute,5):
        mark.update(count=mark['count']+1,last=now)
        return original
    if minute<8*60 or minute>=22*60 or random.random()>=.45:
        return None
    loc=S._ai_hero_loc()
    eligible=[]
    for cid,item in S._ai_char_info().items():
        if S._ai_affinity(cid)<-2 or not S._ai_gs_free(cid,day,minute,15):
            continue
        where=S._ai_where_t(cid,day,minute).get('loc')
        if not where or S._ai_travel_min(where,loc)>5:
            continue
        eligible.append(cid)
    if not eligible:
        return None
    cid=weighted(eligible)
    mark.update(count=mark['count']+1,last=now)
    bg=S._ai_loc_to_bg(S._ai_where_t(cid,day,minute)['loc'],S._ai_phase_tod())
    return dict(char=cid,bg=bg,kind='call',
                prompt=u'Персонаж сам хочет поговорить: выбери конкретный повод из его текущих дел, памяти и отношений. Предложи игроку небольшое совместное занятие или беседу. Не решай и не говори за игрока; дождись согласия. '+(INTRO_REASON.get(cid,u'') if not known_history(cid) else u''))

def hub_tick():
    result=ORIG['hub']()
    if not result and option('initiative',False) and active() and S._ai_hub_live():
        try:
            event=getattr(S,'_ai_approach',None)
            if event and not nearby(event.get('char'),S._ai_hero_loc(),S._ai_day_num(),S._ai_minute(),5):
                S._ai_approach={};event=None
            if not event:
                event=approach(S._ai_hero_name)
                if event:S._ai_approach=event
            if event:
                # Stock map returns a selected character; its approach menu offers accept/later.
                return event['char']
        except Exception:
            note('hub-initiative-failed')
    return result

# P4: local rules for ordinary camp scenes. No extra inference calls.
PUBLIC=frozenset(('bg ext_square','bg int_musclub','bg ext_musclub','bg ext_clubs',
                  'bg ext_library','bg int_library','bg ext_playground','bg ext_beach',
                  'bg int_dining_hall_people','bg ext_stage_normal','bg ext_veranda',
                  'bg ext_camp_entrance','bg ext_boathouse'))
MEAL_WINDOWS=((540,570),(840,870),(1080,1110))
DINING='bg int_dining_hall_people'
INTRO_REASON={'us':u'Хочет познакомиться с новичком через безобидную шутку или игру.',
              'dv':u'Любопытно, как новичок отреагирует на подколку; не заставляй его отвечать.',
              'un':u'Тихое знакомство с новичком, без навязчивости.',
              'sl':u'Хочет узнать новичка и помочь освоиться.',
              'mi':u'Хочет познакомиться и поговорить о музыке.',
              'el':u'Хочет познакомиться и рассказать о занятиях кружка.',
              'sh':u'Хочет познакомиться по конкретному делу.',
              'mt':u'Хочет познакомиться и уточнить дела отряда.',
              'mz':u'Знакомство по поводу её текущих дел.',
              'cs':u'Знакомство по поводу её текущих дел.'}
SCENE={}

def note(message):
    try: S._ai_log_note(u'[DG-SES WORLD] '+message)
    except Exception: pass

def scene_enabled():
    return (active() and getattr(S,'_ai_scene_t0',None) is not None
            and not getattr(S,'_ai_secret_origin',None))

def normal_scene():
    return scene_enabled() and not getattr(S,'_ai_scene_act',None) and not getattr(S,'_ai_gs_talk_room',None)

def present(focus):
    return set(getattr(S,'_ai_order',[]) or []) | set([focus])

def base(bg):
    return S._ai_bg_base(bg or '')

def is_public(bg):
    return base(bg) in PUBLIC

def known_history(cid):
    return bool((getattr(S._ai_run_data(),'ai_full_history',{}) or {}).get(cid))

def available(cid,day,minute,need=10):
    try:
        return S._ai_char_status(cid)=='alive' and S._ai_gs_free(cid,day,minute,need)
    except Exception:
        return False

def weight(cid):
    social=float(getattr(S,'_AI_PREFS',{}).get(cid,{}).get('sociality',.5))
    base_weight=max(.05,social)*(1.8 if not known_history(cid) else 1.)
    try:
        if story_active():
            ws=S._ai_run_data().ai_world_state
            if dg_ses_story.open_threads(ws,cid) or dg_ses_story.intention(ws,cid):base_weight*=1.35
            if psychology_active():base_weight*=dg_ses_psychology.initiative_factor(ws,cid,S._ai_day_num(),S._ai_minute())
    except Exception:pass
    return base_weight

def weighted(candidates,focus=None):
    rows=sorted(candidates)
    weights=dict((c,weight(c)) for c in rows)
    try:
        if focus and psychology_active():
            ws=S._ai_run_data().ai_world_state
            for c in rows:weights[c]*=dg_ses_psychology.pair_factor(ws,focus,c)
    except Exception:pass
    total=sum(weights.values()); value=random.random()*total
    for cid in rows:
        value-=weights[cid]
        if value<=0:return cid
    return rows[-1] if rows else None

def nearby(cid,loc,day,minute,radius=5):
    if not available(cid,day,minute):return False
    p=S._ai_where_t(cid,day,minute) or {}
    return p.get('state','idle')=='idle' and p.get('loc') and S._ai_travel_min(p['loc'],loc)<=radius

def scene_begin(*args,**kwargs):
    dg_ses_cg.reset()
    SCENE.clear()
    result=ORIG['scene_begin'](*args,**kwargs)
    SCENE.update(day=S._ai_day_num(),last=-999,checks=-1,count=0,private=False,segment_start=S._ai_minute())
    return result

def scene_cost(turns,extra=0,activity=None):
    old=ORIG['scene_cost'](turns,extra,activity)
    if not option('agenda',False) or not active():return old
    return max(old,int(5*round((10+6*max(0,int(turns))+int(extra))/5.0)))

def checkpoint():
    # Called only from the main thread at the stable input boundary. The stock
    # scene_end already subtracts time spent from its final bill.
    if not scene_enabled() or not option('agenda',False):return
    now=S._ai_minute(); t0=S._ai_scene_t0
    cost=S._ai_scene_cost(S._ai_scene_turns,S._ai_scene_extra,S._ai_scene_act)
    target=min(t0+cost,S._AI_NIGHT_END)
    if target<=now:return now>=S._AI_NIGHT_END
    here=base(S._ai_bg)
    if here in S._ai_locations():
        S._ai_hero_set_loc(here)
    res=S._ai_time_spend(target-now,u'scene:live')
    SCENE.setdefault('crossed',[]).extend(res.get('crossed',[]))
    if res.get('sleep'):SCENE['sleep']=True
    return bool(res.get('sleep'))

def scene_end(*args,**kwargs):
    crossed=list(SCENE.get('crossed',[]))
    try:
        SCENE['ending']=True
        result=ORIG['scene_end'](*args,**kwargs)
        if isinstance(result,dict) and crossed:
            result['crossed']=sorted(set(crossed+result.get('crossed',[])))
        return result
    finally:
        dg_ses_cg.reset()
        SCENE.clear()

def travel(before,after):
    a,b=base(before),base(after)
    if scene_enabled() and a!=b and a in S._ai_locations() and b in S._ai_locations():
        now=S._ai_minute()
        start=min(now,SCENE.get('segment_start',now))
        for cid in present(getattr(S,'_ai_cur_char','')):
            if cid in S._ai_char_info() and now>start:
                try:ORIG['hold'](cid,a,start,now,reason=u'scene:travel')
                except Exception:note('travel-hold-failed')
        SCENE['segment_start']=now+S._ai_travel_min(a,b)
    return ORIG['travel'](before,after)

def scene_hold(cid,loc,t0,t1,*args,**kwargs):
    if SCENE.get('ending') and SCENE.get('segment_start') is not None:
        t0=min(t1,max(t0,SCENE['segment_start']))
    return ORIG['hold'](cid,loc,t0,t1,*args,**kwargs)

def toggle_privacy():
    if not normal_scene():return None
    SCENE['private']=not SCENE.get('private',False)
    S._ai_notify(u'Личный разговор: без случайных гостей' if SCENE['private'] else u'Обычный разговор: возможны гости')
    return None

def privacy():
    return bool(SCENE.get('private')) or not is_public(getattr(S,'_ai_bg',''))

# Explicit Russian search intents. Questions, guesses and references to prior
# searches are not movement orders. IDs are always drawn from the actual roster.
NAME_STEMS={'mi':u'мику','dv':u'алис','us':u'ульян','un':u'лен','sl':u'слав','el':u'электроник',
            'sh':u'шурик','mz':u'жен','mt':u'ольг','cs':u'виол'}

def mentions(text):
    low=text.lower(); found=[]
    for cid,info in S._ai_char_info().items():
        stem=NAME_STEMS.get(cid,info.get('name','').lower())
        if stem and re.search(u'(?<![а-яё])'+re.escape(stem)+u'[а-яё]*(?![а-яё])',low):found.append(cid)
    return found

def build_plan(focus,player):
    if not normal_scene():return {}
    low=player.lower(); here=base(S._ai_bg); day,minute=S._ai_day_num(),S._ai_minute()
    roster=present(focus)
    if re.search(u'наедине|разговор\\s+личный|личный\\s+разговор|без\\s+посторонних|не\\s+меша[йю]|между\\s+нами|никому\\s+не\\s+рассказывай',low):SCENE['private']=True
    if re.search(u'позови|позов[её]м|пригласи|пригласим|пусть\\s+прид[её]т',low):
        invite=[c for c in mentions(low) if c not in roster]
    else:invite=[]
    plan={'focus':focus,'here':here,'privacy':privacy(),'invite':invite,'player':player}
    search=re.search(u'\\b(?:искать|поищ(?:ем|ём|и|ите)|найти|отыскать|поискать|ид[её]м искать|пошли искать)\\b',low)
    # Do not interpret a negative, a recollection, or a question as travel.
    if search and not re.search(u'\\b(?:не\\s+(?:надо|будем|хочу|пойд[её]м|ищи|искать)|вчера|раньше)\\b',low):
        targets=[c for c in mentions(low) if c not in roster]
        if len(targets)==1:
            cid=targets[0]; p=S._ai_where_t(cid,day,minute) or {}; dest=p.get('to') if p.get('state')=='walk' else p.get('loc')
            # Never reveal or send the player into a private/unavailable location.
            if dest not in PUBLIC or not available(cid,day,minute):
                prefs=getattr(S,'_AI_PREFS',{}).get(cid,{}).get('favorite_places',[])
                dest=next((x for x in prefs if x in PUBLIC and x in S._ai_locations()),'bg ext_square')
            if dest in S._ai_locations():
                plan['search']=(cid,dest)
                return plan
    if not option('initiative',False) or plan['privacy'] or invite or minute<480 or minute>=1320:return plan
    turns=getattr(S,'_ai_scene_turns',0)
    if turns<3 or SCENE.get('count',0)>=2 or turns-SCENE.get('last',-999)<6 or turns==SCENE.get('checks'):
        return plan
    SCENE['checks']=turns
    if random.random()>=.45:return plan
    candidates=[c for c in S._ai_char_info() if c not in roster and nearby(c,here,day,minute,5)]
    if candidates:plan['guest']=weighted(candidates,focus)
    return plan

def gen_start(char,hist,player_text,hero_name,tod,*args,**kwargs):
    SCENE.pop('story_pending',None)
    SCENE.pop('psych_before',None)
    SCENE['plan']={}
    try:
        if psychology_active() and normal_scene():SCENE['psych_before']=psych_snapshot(char)
    except Exception:note('psych-snapshot-failed')
    try:
        SCENE['plan']=build_plan(char,player_text)
        if SCENE['plan']:SCENE['plan']['check']=bool(kwargs.get('check') or (args and args[0]))
    except Exception:note('plan-failed')
    return ORIG['gen'](char,hist,player_text,hero_name,tod,*args,**kwargs)

def prompt_hint(char,text):
    p=SCENE.get('plan',{})
    if p.get('focus')!=char or (p.get('player')!=text and not p.get('check')):return u''
    notes=[]
    gather=S._ai_run_data().ai_world_state.get('camp_gathering') or {}
    if gather.get('welcome') and gather.get('day')==S._ai_day_num() and base(getattr(S,'_ai_bg',''))=='bg ext_square' and getattr(S,'_ai_scene_turns',0)<2:
        notes.append(u'Первая линейка: вожатая представляет новичка отряду, не заставляй всех говорить одновременно.')
    if p.get('privacy'):notes.append(u'Личная беседа: не вводи незваных посторонних; только уже присутствующие и явно приглашённые могут участвовать.')
    if p.get('guest'):
        cid=p['guest'];notes.append(u'Локальный план лагеря: %s (%s) находится поблизости и подходит по собственному делу. Покажи enter, затем естественную короткую реплику или реакцию; не заставляй героя отвечать. %s' % (S._ai_char_info()[cid]['name'],cid,INTRO_REASON.get(cid,u'') if not known_history(cid) else u''))
    if p.get('search'):
        cid,dest=p['search'];notes.append(u'Игрок хочет искать %s. Если собеседник согласен идти, используй команду scene с точным background %s — это вероятное публичное место поиска, не гарантия присутствия. Не придумывай, что персонаж найден; движок проверит присутствие. Если собеседник отказывается, не перемещай группу.'%(S._ai_char_info()[cid]['name'],S._ai_loc_to_bg(dest,S._ai_phase_tod())))
    if option('agenda',False):
        now=S._ai_minute(); meal=next((a for a,b in MEAL_WINDOWS if a<=now<b),None)
        if meal is not None and p.get('here')!=DINING:notes.append(u'Сейчас по лагерному распорядку приём пищи. Если уместно, собеседник может предложить сходить в столовую; решение оставь игроку.')
    return (u'\n[ЛОКАЛЬНЫЕ ПРАВИЛА СЦЕНЫ — не реплика игрока]\n'+u'\n'.join(notes)) if notes else u''

def prepare(result,focus):
    SCENE.pop('story_pending',None)
    genuine=isinstance(result,dict) and not result.get('error') and not result.get('_fallback_reason')
    requested=isinstance(result,dict) and '_dg_cg' in result
    meta=result.pop('_dg_cg',None) if isinstance(result,dict) else None
    story_meta=result.pop('_dg_story',None) if isinstance(result,dict) else None
    try:
        before=SCENE.get('psych_before') or {}
        if not genuine:SCENE.pop('psych_before',None)
        elif psychology_active() and normal_scene() and (before.get('actor')!=focus or before.get('day')!=S._ai_day_num()):
            SCENE['psych_before']=psych_snapshot(focus)
    except Exception:note('psych-snapshot-failed')
    value=ORIG['prepare'](result,focus)
    if active():enable_outfits()
    p=SCENE.pop('plan',{})
    if not isinstance(value,dict) or not isinstance(value.get('messages'),list) or value.get('error'):return value
    if p.get('focus')!=focus:
        if genuine:story_arm(value,focus,story_meta)
        if scene_enabled():dg_ses_cg.finish(requested,meta,value,focus)
        return value
    msgs=value['messages']; roster=present(focus); day,minute=S._ai_day_num(),S._ai_minute(); here=p['here']; accepted=set(roster); kept=[]; rejected=set(); guest=p.get('guest'); search=p.get('search'); arrived=False
    if search and not any(m.get('type') in ('scene','end_scene') for m in msgs if isinstance(m,dict)) and not (value.get('world_update') or {}).get('end_scene'):
        # An affirmative reply from the current companion can implement the
        # agreed search even when the model forgot the scene cue. Never infer
        # agreement from a question or a refusal.
        replies=[m.get('text','').strip().lower() for m in msgs if isinstance(m,dict) and m.get('type')=='speech' and m.get('speaker')==focus]
        yes=any(re.match(u'^[—– -]*(?:давай|пойд[её]м|пошли|хорошо|ладно|соглас[её]н[а]?)(?:[,.! ]|$)',t) and not re.search(u'не\\s+(?:пойд|хочу|мож|надо)|но\\s+не|[?]',t) for t in replies)
        if yes:
            msgs=list(msgs)+[dict(type='scene',background=S._ai_loc_to_bg(search[1],S._ai_phase_tod()))]
    for m in msgs:
        if not isinstance(m,dict):continue
        kind=m.get('type','speech'); cid=m.get('speaker')
        if kind=='scene':
            destination=base(m.get('background',''))
            if destination in S._ai_locations():
                minute+=S._ai_travel_min(here,destination);here=destination
                if search and here==search[1]:arrived=True
        if kind in ('enter','speech') and cid in S._ai_char_info() and cid not in accepted:
            allow=((cid in p.get('invite',[]) or (not p.get('privacy') and is_public(here))) and nearby(cid,here,day,minute,5))
            if search and cid==search[0]:allow=arrived and nearby(cid,here,day,minute,0)
            if not allow:rejected.add(cid);continue
            if kind=='speech':kept.append(dict(type='enter',speaker=cid,emotion='normal',outfit=S._ai_default_outfit(cid)))
            accepted.add(cid)
        if kind in ('event','nvl') and rejected:
            try:
                if set(S._ai_ce_scene_entries(m)) & rejected:continue
            except Exception:pass
        if kind=='leave':
            if cid not in accepted:continue
            accepted.discard(cid)
        kept.append(m)
    if guest and guest not in accepted and guest not in rejected and is_public(here) and not p.get('privacy') and focus in accepted and not any(m.get('type') in ('scene','end_scene') for m in kept) and not (value.get('world_update') or {}).get('end_scene') and nearby(guest,here,day,minute,5):
        kept.append(dict(type='enter',speaker=guest,emotion='normal',outfit=S._ai_default_outfit(guest)))
        kept.append(dict(type='event',text=u'%s подходит к вам, на секунду задержавшись рядом.'%S._ai_char_info()[guest]['name']))
        accepted.add(guest)
    if guest and guest in accepted and guest not in roster:
        SCENE['count']=SCENE.get('count',0)+1;SCENE['last']=getattr(S,'_ai_scene_turns',0)
        note('guest-arrived '+guest)
    if search and arrived and not any(m.get('type')=='end_scene' for m in kept) and not (value.get('world_update') or {}).get('end_scene'):
        cid=search[0]
        if cid not in accepted and nearby(cid,here,day,minute,0):
            kept.append(dict(type='enter',speaker=cid,emotion='normal',outfit=S._ai_default_outfit(cid)))
            kept.append(dict(type='event',text=u'Здесь оказался тот, кого вы искали: %s.'%S._ai_char_info()[cid]['name']))
        elif cid not in accepted:
            kept.append(dict(type='event',text=u'Того, кого вы ищете, здесь сейчас не видно.'))
    value['messages']=kept
    if genuine:story_arm(value,focus,story_meta)
    if scene_enabled():dg_ses_cg.finish(requested,meta,value,focus,here,p.get('privacy',True))
    return value

def story_active():
    return active() and option('story',True)


def story_hint(char,text,economy=False):
    if not story_active() or not normal_scene() or char not in S._ai_char_info():return u''
    data=S._ai_run_data()
    hint=dg_ses_story.hint(data.ai_world_state,char,S._ai_day_num(),S._AI_SHIFT_DAYS,text,economy=economy,archive=getattr(data,'ai_full_history',{}))
    if psychology_active():
        try:hint+=dg_ses_psychology.hint(data.ai_world_state,char,S._ai_day_num(),S._ai_minute())
        except Exception:note('psych-hint-failed')
    return hint


def psychology_active():
    return story_active() and option('psychology',True)

def psych_snapshot(char):
    return dg_ses_psychology.snapshot(S._ai_run_data().ai_world_state,char,S._ai_day_num(),S._ai_minute())

def psychology_rows():
    try:
        if not psychology_active():return []
        ws=S._ai_run_data().ai_world_state;day=S._ai_day_num();minute=S._ai_minute()
        rows=[]
        for cid,info in sorted(S._ai_char_info().items()):
            row=dg_ses_psychology.project(ws,cid,day,minute)
            if row['turns']:rows.append((info.get('name',cid),dg_ses_psychology.description(row)))
        return rows
    except Exception:return []

def story_arm(value,focus,meta=None):
    try:
        if story_active() and normal_scene():
            lines=dg_ses_story.signal(value['messages'],focus)
            if lines:SCENE['story_pending']=(focus,S._ai_day_num(),lines,meta,SCENE.pop('psych_before',None))
    except Exception:note('story-arm-failed')


def story_archive(char,player_text,messages,world_update=None):
    result=ORIG['archive'](char,player_text,messages,world_update)
    pending=SCENE.pop('story_pending',None)
    try:
        if pending and story_active() and pending[:2]==(char,S._ai_day_num()) and set(pending[2]) & set(dg_ses_story.signal(messages,char)):
            ws=S._ai_run_data().ai_world_state
            if dg_ses_story.record(ws,char,S._ai_day_num(),player_text,messages,world_update,S._ai_affinity(char)):
                dg_ses_story.apply_intention(ws,char,S._ai_day_num(),messages,pending[3])
                if psychology_active() and len(pending)>4 and pending[4]:
                    dg_ses_psychology.advance(ws,char,S._ai_day_num(),S._ai_minute(),pending[4],messages)
    except Exception:note('story-archive-failed')
    return result


def story_finale():
    if not story_active():return None
    data=S._ai_run_data()
    rule,evidence=dg_ses_story.final_context(data.ai_world_state,S._ai_day_num(),S._AI_SHIFT_DAYS,
                                      dict((c,v.get('name',c)) for c,v in S._ai_char_info().items()),getattr(data,'ai_full_history',{}))
    rows=psychology_rows()[:12]
    if rows:
        rule+=u' Учитывай эмоциональные состояния только как фон, не как доказательство событий или романтического выбора.'
        evidence+=u'\nЭмоциональный фон к отъезду: '+json.dumps(rows,ensure_ascii=False)
    return rule,evidence


class SceneOutfits(dict):
    def setdefault(self,cid,outfit=None):
        allowed=S._ai_char_info().get(cid,{}).get('outfits',())
        if outfit in allowed:
            # A swimsuit is only appropriate at the beach, waterfront or in an
            # explicitly changed outfit context. Other known outfits are allowed.
            waterside=base(getattr(S,'_ai_bg','')) in ('bg ext_beach','bg ext_boathouse','bg ext_island')
            if outfit!='swim' or waterside:
                self[cid]=outfit
        if cid not in self:self[cid]=S._ai_default_outfit(cid) if cid in S._ai_char_info() else outfit
        return self[cid]

def enable_outfits():
    old=getattr(S,'_ai_scene_outfits',None)
    if isinstance(old,dict) and not isinstance(old,SceneOutfits):S._ai_scene_outfits=SceneOutfits(old)

# Exact meal windows layered over the stock time-line: preserve explicit holds,
# absent/medical states and original scheduled activities.
def meal_window(t):
    return next(((a,b) for a,b in MEAL_WINDOWS if a<=t<b),None)

def day_line(cid,day):
    rows=ORIG['day_line'](cid,day)
    if not option('agenda',False) or not active() or not rows or DINING not in S._ai_locations():return rows
    ws=S._ai_run_data().ai_world_state
    try:
        if S._ai_char_status(cid)!='alive':return rows
        holds=[(d.get('t0',0),d.get('t1',0)) for d in (ws.get('dev',{}).get(str(day),[]) or []) if d.get('who')==cid and d.get('kind')=='hero']
        if getattr(S,'_ai_scene_t0',None) is not None and day==S._ai_day_num() and cid in present(getattr(S,'_ai_cur_char','')):
            # Current conversation has priority over the routine, an NPC may leave naturally.
            return rows
        out=list(rows)
        for start,end in MEAL_WINDOWS:
            if any(a<end and b>start for a,b in holds):continue
            inside=[r for r in out if r[0]<end and r[1]>start]
            if not inside or any(r[2]=='absent' for r in inside):continue
            if not any(r[0]<=start<r[1] for r in inside):continue
            before=next((r for r in out if r[0]<=start<r[1]),None)
            after=next((r for r in out if r[0]<=end<r[1]),None)
            if not before or not after or before[2]!='idle' or after[2]!='idle':continue
            origin,dest=before[3],after[3]
            depart=max(before[0],start-S._ai_travel_min(origin,DINING))
            returned=min(after[1],end+S._ai_travel_min(DINING,dest))
            if any(a<returned and b>depart for a,b in holds):continue
            replaced=[]
            for a,b,st,fr,to in out:
                if b<=depart or a>=returned:replaced.append((a,b,st,fr,to));continue
                if a<depart:replaced.append((a,depart,st,fr,to))
                if b>returned:replaced.append((returned,b,st,fr,to))
            if depart<start:replaced.append((depart,start,'walk',origin,DINING))
            replaced.append((start,end,'idle',DINING,DINING))
            if returned>end:replaced.append((end,returned,'walk',DINING,dest))
            out=sorted(replaced)
        return out
    except Exception:return rows

def npc_act(cid,day=None,t=None):
    value=ORIG['npc_act'](cid,day,t)
    now=S._ai_minute() if t is None else t
    d=S._ai_day_num() if day is None else day
    window=meal_window(now)
    if option('agenda',False) and active() and window and isinstance(value,dict) and S._ai_where_t(cid,d,now).get('loc')==DINING and value.get('src') not in ('status','health'):
        value=dict(value,act='eat',loc=DINING,t0=window[0],t1=window[1],src='routine:meal')
    return value

def gathering_call(plan):
    result=ORIG['gathering_call'](plan)
    if option('agenda',False) and active() and plan.get('day')==1 and plan.get('groups'):
        all_members=[c for g in plan['groups'] for c in g]
        plan['groups']=[sorted(set(all_members),key=lambda c:(c!='mt',c))]
    return result

def horn():
    # Reuse an available local signal (no new audio/provider request).
    try:
        engine=S.renpy
        for path in (getattr(S,'sfx_dinner_horn_processed',None),'sound/sfx/dinner_horn_processed.ogg','sound/sfx/dinner_horn.ogg'):
            if isinstance(path,(type(u''),type(''))) and engine.loadable(path):engine.sound.play(path);return
    except Exception:pass

def replace_file(src,dst):
    if hasattr(os,'replace'):
        os.replace(src,dst)
    elif os.name=='nt':
        import ctypes
        def wide(p):
            return p if isinstance(p,type(u'')) else p.decode('mbcs')
        move=ctypes.windll.kernel32.MoveFileExW
        move.argtypes=[ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_uint]
        move.restype=ctypes.c_int
        if not move(wide(src),wide(dst),0x1|0x8):
            raise ctypes.WinError()
    else:
        os.rename(src,dst)

def atomic(path,raw):
    fd,tmp=tempfile.mkstemp(prefix='.dgsc-',suffix='.tmp',dir=os.path.dirname(path))
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        replace_file(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def save_failure(phase,error):
    # Numeric operating system codes and exception class only. No dialogue or token data.
    return dict(ok=False,phase=phase,kind=type(error).__name__,
                errno=getattr(error,'errno',None),winerror=getattr(error,'winerror',None))

def save_bytes(path,raw):
    phase='snapshot-format'
    try:
        # Validate what is being written before replacing any existing file.
        data=json.loads(raw.decode('utf-8'))
        if not isinstance(data,dict) or not isinstance(data.get('world_state'),dict):
            raise ValueError('snapshot format')
        phase='backup-read'
        if os.path.isfile(path):
            with open(path,'rb') as f:
                previous=f.read()
            try:
                valid=json.loads(previous.decode('utf-8-sig'))
            except (ValueError,UnicodeError):
                valid=None
            if isinstance(valid,dict) and valid.get('world_state'):
                phase='backup-write'
                atomic(path+'.bak',previous)
        phase='save-replace'
        atomic(path,raw)
        return dict(ok=True)
    except Exception as exc:
        return save_failure(phase,exc)

def external_save(path,raw,python):
    # Ren'Py 7 Windows uses Python 2; let the installed Python 3 perform
    # filesystem IO and os.replace. No network or provider module is involved.
    if not isinstance(path,type(u'')):
        path=path.decode(sys.getfilesystemencoding() or 'utf-8')
    args=[python,'-I','-B',os.path.abspath(__file__),'--save-local']
    kwargs={}
    if os.name=='nt':
        kwargs['creationflags']=0x08000000
        if sys.version_info[0]<3:
            args=[a.encode('mbcs') if isinstance(a,type(u'')) else a for a in args]
    proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,**kwargs)
    expired=threading.Event()
    def stop():
        expired.set()
        try:
            proc.kill()
        except OSError:
            pass
    timer=threading.Timer(30,stop)
    timer.daemon=True
    timer.start()
    try:
        result,unused=proc.communicate(json.dumps(path,ensure_ascii=True).encode('ascii')+b'\n'+raw)
    finally:
        timer.cancel()
    if expired.is_set():
        return dict(ok=False,phase='save-worker',kind='Timeout',errno=None,winerror=None)
    if proc.returncode:
        return dict(ok=False,phase='save-worker',kind='ExitCode%d'%proc.returncode,errno=None,winerror=None)
    try:
        result=json.loads(result.decode('ascii'))
    except (ValueError,UnicodeError):
        return dict(ok=False,phase='save-worker',kind='InvalidReply',errno=None,winerror=None)
    return result if isinstance(result,dict) else dict(ok=False,phase='save-worker',kind='InvalidReply',errno=None,winerror=None)

def report_save_error(result):
    global LAST_SAVE_ERROR
    LAST_SAVE_ERROR=u'%s: %s · errno=%s · winerror=%s' % (result.get('phase'),result.get('kind'),result.get('errno'),result.get('winerror'))
    try:
        S._ai_log_note(u'[DG-SES SAVE] '+LAST_SAVE_ERROR)
    except Exception:
        pass

def write_save(slot):
    global LAST_SAVE_ERROR
    with LOCK:
        phase='snapshot'
        try:
            path=S._ai_save_path(slot)
            data=S._ai_snapshot_data()
            raw=json.dumps(data,ensure_ascii=True).encode('ascii')
            phase='save-worker'
            if os.name=='nt' and sys.version_info[0]<3:
                result=external_save(path,raw,SAVE_PYTHON)
            else:
                result=save_bytes(path,raw)
            if not result.get('ok'):
                report_save_error(result)
                return False
            LAST_SAVE_ERROR=u''
            try:
                S._ai_snapshot=data
            except Exception:
                pass # The disk operation succeeded even when the in-memory cache cannot be set.
            return True
        except Exception as exc:
            report_save_error(save_failure(phase,exc))
            return False

def read_save(slot):
    obj=ORIG['read'](slot)
    if isinstance(obj,dict) and obj.get('world_state'):
        return obj
    try:
        path=S._ai_save_path(slot)
        if os.path.isfile(path): # a deliberately deleted slot stays deleted
            with open(path+'.bak','rb') as f:
                saved=json.loads(f.read().decode('utf-8-sig'))
            if isinstance(saved,dict) and saved.get('world_state'):
                return S._ai_jsonclean(saved)
    except (IOError,ValueError,UnicodeError):
        pass
    return obj

def install(store,python=None):
    global S,SAVE_PYTHON
    S=store
    SAVE_PYTHON=python
    length=option('days',7)
    S._AI_SHIFT_DAYS=length if length in DAYS else 7
    if hasattr(S,'_AI_SCHEDULE') and not isinstance(S._AI_SCHEDULE,WeeklySchedule):
        S._AI_SCHEDULE=WeeklySchedule(S._AI_SCHEDULE)
    hooks={'weave':('_ai_weave_days',weave_days),'plan':('_ai_sched_make_plan',schedule),'gathering':('_ai_gathering_due',gathering_due),
           'spend':('_ai_time_spend',spend),'sleep':('_ai_time_sleep',sleep),
           'approach':('_ai_pick_random_scene',approach),'hub':('_ai_hub_tick',hub_tick),'read':('_ai_read_json_save',read_save),
           'write':('_ai_write_json_save',write_save),
           'scene_begin':('_ai_scene_begin',scene_begin),'scene_end':('_ai_scene_end',scene_end),
           'scene_cost':('_ai_scene_cost',scene_cost),'gen':('_ai_gen_start',gen_start),
           'prepare':('_ai_prepare_dialogue_response',prepare),'archive':('_ai_archive_add',story_archive),'day_line':('_ai_day_line',day_line),
           'npc_act':('_ai_npc_act',npc_act),'gathering_call':('_ai_gathering_call',gathering_call),
           'travel':('_ai_weave_travel',travel),'hold':('_ai_sched_scene_hold',scene_hold)}
    for key,(attr,func) in hooks.items():
        original=getattr(S,attr,None)
        if original is not None and original is not func:
            ORIG[key]=original
            setattr(S,attr,func)


if __name__=='__main__' and sys.argv[1:]==['--save-local']:
    # Local-only child process. The path travels over stdin as ASCII JSON, so
    # arbitrary Unicode save directories do not depend on Windows argv encoding.
    try:
        path=json.loads(sys.stdin.buffer.readline().decode('ascii'))
        result=save_bytes(path,sys.stdin.buffer.read())
    except Exception as exc:
        result=save_failure('save-worker',exc)
    sys.stdout.buffer.write(json.dumps(result,ensure_ascii=True).encode('ascii'))
