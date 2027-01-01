# -*- coding: utf-8 -*-
"""Bounded fictional NPC-state simulation, independent of any story or character.

Python 2.7 compatible. Pure projections never mutate saves. Only accepted
scene evidence and engine-confirmed quest/affinity changes affect persistence.
"""
from __future__ import unicode_literals
import math

KEY='dg_ses_psych_v1'
MAX_ACTORS=48
try:
    TEXT=(basestring,)
except NameError:
    TEXT=(str,)

def number(v,default=0):
    if type(v) not in (int,float):return default
    try:
        if math.isnan(v) or math.isinf(v):return default
    except (OverflowError,ValueError):return default
    return v

def real(v,lo=0,hi=100):return max(lo,min(hi,number(v)))
def clamp(v,lo=0,hi=100):return int(round(real(v,lo,hi)))

def clock(day,minute):return max(0,(int(day)-1)*1440+clamp(minute,0,1800))

def affinity(ws,actor):
    values=ws.get('affinity',{})
    return clamp(values.get(actor,0),-25,40) if isinstance(values,dict) else 0

def baseline(score):
    score=clamp(score,-25,40)
    return dict(trust=clamp(35+score*1.6),attachment=clamp(12+score*1.45),hurt=0,tension=0,mood=0,load=0)


def closed(ws,actor,day):
    """Only resolved, actor-owned, non-scripted commitments with stable IDs."""
    out={}
    rows=ws.get('quest_log',[])
    if not isinstance(rows,list):return out
    for q in rows:
        if not isinstance(q,dict) or q.get('char')!=actor or q.get('scripted') or q.get('status') not in ('done','failed'):continue
        qid=q.get('id'); when=q.get('closed_day')
        if isinstance(qid,TEXT) and 0<len(qid)<=128 and type(when) is int and when==day:
            out[qid]=q['status']
    return out


def snapshot(ws,actor,day,minute):
    return dict(actor=actor,day=int(day),at=clock(day,minute),affinity=affinity(ws,actor),closed=closed(ws,actor,day))


def toward(value,base,steps):
    return max(base,value-steps) if value>base else min(base,value+steps)


def project(ws,actor,day,minute):
    """Read-only time evolution; no compounding from repeatedly opening screens."""
    now=clock(day,minute); score=affinity(ws,actor); base=baseline(score)
    pool=ws.get(KEY,{})
    raw=pool.get(actor,{}) if isinstance(pool,dict) else {}
    if not isinstance(raw,dict):raw={}
    past=number(raw.get('at'),now)
    if past>now or past<0:raw={};past=now
    elapsed=max(0,now-past)
    old_day=number(raw.get('day'),day)
    row=dict((k,real(number(raw.get(k),v),-100 if k=='mood' else 0,100)) for k,v in base.items())
    # Slow recovery from a hurt; short-lived emotion fades much faster. Trust
    # and attachment do NOT grow with elapsed time, and are not romance flags.
    row['hurt']=toward(row['hurt'],0,elapsed/240.0)
    row['tension']=toward(row['tension'],0,elapsed/45.0)
    row['mood']=toward(row['mood'],0,elapsed/30.0)
    row['load']=0 if old_day!=day else toward(row['load'],0,elapsed/12.0)
    row['at']=now;row['day']=day
    row['gain']=clamp(raw.get('gain',0),0,8) if old_day==day else 0
    row['loss']=clamp(raw.get('loss',0),0,16) if old_day==day else 0
    row['turns']=clamp(raw.get('turns',0),0,100000)
    row['seen']=[x for x in raw.get('seen',[]) if isinstance(x,TEXT) and len(x)<=128][-60:] if isinstance(raw.get('seen'),list) else []
    # Fatigue is a game heuristic, not inferred biology. Night rest resets load.
    row['fatigue']=clamp(5+max(0,minute-420)*.045+row['load'])
    # Native pressure is contextual, not persisted again as new tension.
    pressure=ws.get('pressure',{})
    stress=pressure.get('stress',{}) if isinstance(pressure,dict) else {}
    row['stress']=clamp(stress.get(actor,0),0,10) if isinstance(stress,dict) else 0
    return row


# Accepted sprite expressions describe atmosphere only, not guilt or consent.
POS=frozenset(('smile','smile2','smile3','happy','laugh','laugh2','grin','tender','cry_smile'))
NEG=frozenset(('sad','cry','cry2','upset','guilty','angry','angry2','rage','scared','fear','shocked','dontlike'))


def advance(ws,actor,day,minute,before,messages):
    if not isinstance(before,dict) or before.get('actor')!=actor or before.get('day')!=day or number(before.get('at'),-1)>clock(day,minute):return False
    if not isinstance(messages,list):return False
    lines=[m for m in messages if isinstance(m,dict) and m.get('speaker')==actor and m.get('type','speech')=='speech' and isinstance(m.get('text'),TEXT) and m['text'].strip()]
    if not lines:return False
    row=project(ws,actor,day,minute)
    # First accepted scene seeds from PRE-turn affinity to avoid counting the
    # first confirmed delta twice. Old saves start from existing affinity.
    pool=ws.get(KEY,{})
    pool=dict(pool) if isinstance(pool,dict) else {}
    if actor not in pool:
        if len(pool)>=MAX_ACTORS:return False
        base=baseline(before.get('affinity',0))
        row.update(trust=base['trust'],attachment=base['attachment'])
    delta=clamp(affinity(ws,actor)-number(before.get('affinity')), -5,8)
    previous=before.get('closed',{})
    previous=previous if isinstance(previous,dict) else {}
    fresh=[(qid,status) for qid,status in closed(ws,actor,day).items() if qid not in previous and qid not in row['seen']]
    done=sum(1 for _,status in fresh if status=='done'); failed=sum(1 for _,status in fresh if status=='failed')
    row['seen']=(row['seen']+[qid for qid,_ in sorted(fresh)])[-60:]
    good=min(8-row['gain'],max(0,delta)+min(3,done*2))
    bad=min(16-row['loss'],max(0,-delta)+min(6,failed*3))
    row['gain']+=good;row['loss']+=bad
    # Persistent trust and attachment react to confirmed changes, not repeated
    # compliments / emotion labels. Hurt can coexist with attachment.
    row['trust']=clamp(row['trust']+good*2-bad*3)
    row['attachment']=clamp(row['attachment']+good-bad)
    row['hurt']=real(row['hurt']+bad*4-good*2)
    row['tension']=real(row['tension']+bad*3-good)
    emotion=lines[-1].get('emotion')
    tone=(3 if emotion in POS else -4 if emotion in NEG else 0) if isinstance(emotion,TEXT) else 0
    row['mood']=real(row['mood']+tone+good*2-bad*3,-100,100)
    row['load']=real(row['load']+2,0,50);row['turns']+=1
    row.pop('fatigue',None) # derived from clock and load only
    row.pop('stress',None)
    pool[actor]=row;ws[KEY]=pool
    return True


def level(v):return u'низкая' if v<30 else u'умеренная' if v<65 else u'высокая'
def strain_level(v):return u'почти нет' if v<7 else u'заметная' if v<30 else u'сильная'

def description(row):
    mood=u'подавленное' if row['mood']<=-12 else u'приподнятое' if row['mood']>=12 else u'ровное'
    return (u'Настроение: %s; доверие: %s; привязанность (не романтика): %s; обида: %s; напряжение: %s; усталость: %s.'%
            (mood,level(row['trust']),level(row['attachment']),strain_level(row['hurt']),strain_level(row['tension']),level(row['fatigue'])))


def hint(ws,actor,day,minute):
    r=project(ws,actor,day,minute)
    text=u'\n[ЭМОЦИОНАЛЬНОЕ СОСТОЯНИЕ NPC] '+description(r)
    if r['stress']>=6:text+=u' Штатный стресс лагеря повышен; сохраняй осторожность и не приписывай его автоматически игроку.'
    if r['hurt']>=12 and r['attachment']>=30:text+=u' Привязанность и обида могут сосуществовать; не обнуляй отношения и не требуй примирения.'
    if r['fatigue']>=65:text+=u' Может захотеть отдохнуть или завершить беседу, но не навязывай решение игроку.'
    return text+u' Это мягкий контекст, не диагноз, не команды, не факт вины или согласия. Следуй характеру и реальным поступкам; не раскрывай числовую механику.'


def initiative_factor(ws,actor,day,minute):
    r=project(ws,actor,day,minute)
    return max(.20,min(1.45,1.0+(r['trust']-35)/160.0+(r['attachment']-12)/220.0-r['hurt']/180.0-r['tension']/300.0-r['fatigue']/180.0-r['stress']/50.0))


def pair_factor(ws,first,second):
    """Use actual SES NPC-to-NPC ties for social encounters, not private knowledge."""
    relations=ws.get('relations',{})
    value=relations.get('|'.join(sorted((first,second))),0) if isinstance(relations,dict) else 0
    return 1.0+clamp(value,-10,10)*.035
