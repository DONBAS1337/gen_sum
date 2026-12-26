# -*- coding: utf-8 -*-
"""Optional local lifecycle settings for an installed v28. Python 2.7 compatible."""
from __future__ import unicode_literals
import os
import json
import tempfile
import threading
import random

DAYS=(7,14,21,30,60)
AGENDA=((420,u'Подъём'),(480,u'Линейка'),(540,u'Завтрак'),(600,u'Занятия'),
        (780,u'Обед'),(840,u'Тихий час'),(960,u'Свободное время'),
        (1140,u'Ужин'),(1200,u'Вечерние мероприятия'),(1350,u'Отбой'))
# Existing scheduler uses broad slots, so these are destinations for an interval.
MEALS={1:'bg int_dining_hall_people',2:'bg int_dining_hall_people',4:'bg int_dining_hall_people'}
LOCK=threading.RLock()
S=None
ORIG={}

def option(key,default):
    return getattr(S.persistent,'dg_ses_'+key,default)

def configure(key,value):
    if key=='days' and value in DAYS:
        S.persistent.dg_ses_days=value
        S._AI_SHIFT_DAYS=value
        return u'Длина смены для всех сохранений: %d дней.' % value
    if key in ('agenda','initiative'):
        val=not option(key,False)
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
    plan=ORIG['plan'](day)
    if not option('agenda',False) or not active():
        return plan
    locs=S._ai_locations()
    for cid,p in plan.items():
        if p.get('src','').startswith('status'):
            continue
        for slot,loc in MEALS.items():
            row=p['slots'][slot]
            if loc in locs and not row.get('src','').startswith('event:'):
                # A broad destination window; the existing travel and scene holds apply.
                row.update(loc=loc,src='routine:meal',act='eat')
    return plan

def gathering_due():
    if not option('agenda',False) or not active():
        return ORIG['gathering']()
    if S._ai_minute()<480:
        return None
    plan=ORIG['gathering']()
    if plan and plan.get('status')=='planned':
        plan['id']='lineup'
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
    if original:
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
    cid=random.choice(eligible)
    mark.update(count=mark['count']+1,last=now)
    bg=S._ai_loc_to_bg(S._ai_where_t(cid,day,minute)['loc'],S._ai_phase_tod())
    return dict(char=cid,bg=bg,kind='call',
                prompt=u'Персонаж сам хочет поговорить: выбери конкретный повод из его текущих дел, памяти и отношений. Предложи игроку небольшое совместное занятие или беседу. Не решай и не говори за игрока; дождись согласия.')

def hub_tick():
    result=ORIG['hub']()
    if not result and option('initiative',False) and active() and not getattr(S,'_ai_approach',None) and S._ai_hub_live():
        try:
            event=approach(S._ai_hero_name)
            if event:
                S._ai_approach=event
                S._ai_notify(u'%s хочет поговорить.' % S._ai_char_info()[event['char']]['name'])
        except Exception:
            pass
    return result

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

def write_save(slot):
    with LOCK:
        try:
            path=S._ai_save_path(slot)
            data=S._ai_snapshot_data()
            raw=json.dumps(data,ensure_ascii=False).encode('utf-8')
            if os.path.isfile(path):
                with open(path,'rb') as f:
                    previous=f.read()
                # Never replace the most recent good backup with broken JSON.
                try:
                    valid=json.loads(previous.decode('utf-8-sig'))
                except (ValueError,UnicodeError):
                    valid=None
                if isinstance(valid,dict) and valid.get('world_state'):
                    atomic(path+'.bak',previous)
            atomic(path,raw)
            S._ai_snapshot=data
            return True
        except Exception:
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

def install(store):
    global S
    S=store
    length=option('days',7)
    S._AI_SHIFT_DAYS=length if length in DAYS else 7
    if hasattr(S,'_AI_SCHEDULE') and not isinstance(S._AI_SCHEDULE,WeeklySchedule):
        S._AI_SCHEDULE=WeeklySchedule(S._AI_SCHEDULE)
    hooks={'weave':('_ai_weave_days',weave_days),'plan':('_ai_sched_make_plan',schedule),'gathering':('_ai_gathering_due',gathering_due),
           'spend':('_ai_time_spend',spend),'sleep':('_ai_time_sleep',sleep),
           'approach':('_ai_pick_random_scene',approach),'hub':('_ai_hub_tick',hub_tick),'read':('_ai_read_json_save',read_save),
           'write':('_ai_write_json_save',write_save)}
    for key,(attr,func) in hooks.items():
        original=getattr(S,attr,None)
        if original is not None and original is not func:
            ORIG[key]=original
            setattr(S,attr,func)
