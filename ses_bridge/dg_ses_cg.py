# -*- coding: utf-8 -*-
"""Optional CG presentation for the user's installed game. Python 2.7 shim."""
from __future__ import unicode_literals
import hashlib
import json
import os
import re
import subprocess
import sys
import threading

S=None
PYTHON=None
ROOT=os.path.dirname(os.path.abspath(__file__))
LOCK=threading.RLock()
STATE=dict(epoch=0,job=None,ready=None,picture=None,shown=False,status=u'',force=False,since=999)
MAX_IMAGE=24*1024*1024
DEFAULT_URL='http://127.0.0.1:8189'
LIMITS={'rare':1,'normal':3,'often':5,'very_often':10}
INTERVALS={'rare':6,'normal':3,'often':2,'very_often':1}
ART_REVISION='vn-story-v3'
QUALITY={'server':{},'balanced':dict(steps=28,cfg=5.5,loraStrength=0.0),
         'high':dict(steps=36,cfg=6.0,loraStrength=0.0)}
FILE_TYPES={'checkpoint':('safetensors','ckpt'),'art_lora':('safetensors',),'reference':('png','jpg','jpeg','webp')}
NUMBERS={'steps':(12,48,28),'cfg':(1.0,9.0,5.5),'speed_strength':(0.0,1.0,0.0),'art_strength':(0.0,1.0,0.65)}

def asset_name(name,value):
    if not isinstance(value,type(u'')):return None
    value=value.strip()
    if not value:return u''
    if len(value)>120 or not re.match(r'^[A-Za-z0-9][A-Za-z0-9 _.-]*$',value) or '..' in value:return None
    if value.rsplit('.',1)[-1].lower() not in FILE_TYPES[name]:return None
    return value

def numeric(name,value):
    try:
        if isinstance(value,bool):return None
        lower,upper,default=NUMBERS[name]
        n=float(value)
        if not lower<=n<=upper:return None
        if name=='steps':
            if n!=int(n):return None
            return int(n)
        return round(n,2)
    except (TypeError,ValueError,OverflowError):return None

# Shared rendering language, not an imitation of a particular title or asset.
ART_BASE=u'Finished full-color 2D anime visual novel event illustration, polished color fills, clear dark contours, colored cel shadows, lively natural skin tones, expressive faces, coherent age-appropriate proportions, painted background, civilian summer camp clothes, readable character action, nonsexual scene.'
STYLES={'neutral':u'Balanced natural color, crisp contours, soft daylight or scene-appropriate lighting.',
        'warm':u'Gentle summer color palette, warm highlights, cool local shadows, preserve distinct colors.',
        'cinematic':u'Expressive scene-appropriate cinematic light, depth through staging, selective focus, retain clear drawn contours.'}
SHOTS={'closeup':u'expressive facial close-up, expressive face in focus',
       'medium':u'medium shot, readable expression and gesture',
       'two_shot':u'two-shot, both figures and their interaction clearly visible',
       'wide':u'wide story shot, people remain clearly visible in their surroundings',
       'pov':u'first-person perspective, the visible person is the focus',
       'over_shoulder':u'over-the-shoulder view, focus on the other visible person'}
MODELS=('gpt-image-2.6-flare','gpt-image-2.6-sunburst')

def valid_url(value):
    if not isinstance(value,type(u'')) or not value.strip() or len(value)>300:return False
    try:
        try:from urlparse import urlsplit
        except ImportError:from urllib.parse import urlsplit
        p=urlsplit(value.strip())
        if p.port is not None and not 1<=p.port<=65535:return False
        return bool(p.scheme in ('http','https') and p.hostname and not p.username and not p.password
                    and not p.query and not p.fragment and p.path in ('','/'))
    except (ValueError,TypeError,UnicodeError):return False

def option(name,default):
    # Ren'Py persistent.__getattr__ returns None for unset fields, even when
    # getattr receives a non-None default. Validate persisted values on every
    # read, including values from an older or partially initialized install.
    value=getattr(S.persistent,'dg_ses_cg_'+name,None) if S is not None else None
    if name=='url':return value.strip().rstrip('/') if valid_url(value) else default
    choices={'provider':('off','wayward','openai'),'frequency':tuple(LIMITS),'model':MODELS,'style':tuple(STYLES),'quality':tuple(QUALITY)+('custom',)}.get(name)
    if choices is not None:
        return value if isinstance(value,type(u'')) and value in choices else default
    if name in FILE_TYPES:
        checked=asset_name(name,value)
        return default if checked is None else checked
    if name in NUMBERS:
        checked=numeric(name,value)
        return default if checked is None else checked
    return default if value is None else value

def provider():
    p=option('provider','off');return p if p in ('off','wayward','openai') else 'off'

def configure(name,value):
    if name=='provider' and value in ('off','wayward','openai'):
        reset(); S.persistent.dg_ses_cg_provider=value
    elif name=='frequency' and value in LIMITS:S.persistent.dg_ses_cg_frequency=value
    elif name=='model' and value in MODELS:S.persistent.dg_ses_cg_model=value
    elif name=='style' and value in STYLES:S.persistent.dg_ses_cg_style=value
    elif name=='quality' and value in tuple(QUALITY)+('custom',):S.persistent.dg_ses_cg_quality=value
    elif name in FILE_TYPES:
        checked=asset_name(name,value)
        if checked is None:return u'Укажи только имя файла с подходящим расширением, без пути.'
        setattr(S.persistent,'dg_ses_cg_'+name,checked)
    elif name in NUMBERS:
        checked=numeric(name,value)
        if checked is None:return u'Допустимый диапазон: %s–%s.'%NUMBERS[name][:2]
        setattr(S.persistent,'dg_ses_cg_'+name,checked)
        if name!='art_strength':S.persistent.dg_ses_cg_quality='custom'
    elif name=='url':
        if not valid_url(value):return u'Укажи адрес HTTP(S) без пути, логина или пароля.'
        S.persistent.dg_ses_cg_url=value.strip().rstrip('/')
    else:return u'Настройка не изменена.'
    return u'Настройки CG сохранены.'

def install(store,python):
    global S,PYTHON
    S=store;PYTHON=python;reset()

def reset():
    with LOCK:
        STATE['epoch']+=1
        STATE.update(ready=None,picture=None,shown=False,status=u'',force=False,since=999)
        # Do not lose the in-flight job: only one worker across scene changes.

def world():return S._ai_run_data().ai_world_state

def budget():
    ws=world(); day=S._ai_day_num(); entry=ws.get('dg_cg_budget') or {}
    if not isinstance(entry,dict) or entry.get('day')!=day:entry={'day':day,'count':0}
    return entry

def limit():return LIMITS.get(option('frequency','normal'),3)

def eligible():
    try:
        return provider()!='off' and not STATE['job'] and budget().get('count',0)<limit()
    except Exception:return False

def due():
    return eligible() and (STATE.get('force') or STATE.get('since',999)>=INTERVALS.get(option('frequency','normal'),3)-1)

def note(code):
    try:S._ai_log_note(u'[DG-SES CG] '+code)
    except Exception:pass

def prompt_hint():
    if not due():return u''
    return (u'\n[CG: обязательное поле запланированного кадра] Верни dg_cg на верхнем уровне JSON: '
            u'{"subjects":["short English visual description of one visible original figure"],'
            u'"action":"visible physical action and facial expression in English",'
            u'"setting":"actual place, time and lighting in English",'
            u'"shot":"medium"}. Выбирай один действительно происходящий в messages момент с людьми, не натюрморт и не пустой фон. '
            u'Даже обычная беседа, репетиция или прогулка подходят. Главный объект кадра — действующий человек и его реакция, '
            u'а не мебель, пейзаж или абстрактное настроение. subjects: 1–4 видимых участника (8–130 символов каждый), кратко внешность и текущая одежда '
            u'оригинального визуального образа каждого. Укажи цвет волос, одежды и конкретный крой. Обычная лагерная форма — гражданская, не военная; не добавляй фуражки, погоны и оружие. action (12–250 символов): поза, жест, взгляд, выражение лица, взаимодействие; '
            u'setting (8–170 символов): текущая локация и время, без вымышленных деталей. shot: closeup, medium, two_shot, wide, pov или over_shoulder. '
            u'При разговоре крупный/средний план или POV; при совместном действии two_shot; wide только если место важно для действия. '
            u'При POV не показывай лицо игрока, если он не виден; не добавляй отсутствующих людей. '
            u'Не копируй существующую иллюстрацию, персонажа или спрайт; опиши новый самостоятельный кадр в общей стилистике 2D аниме. '
            u'Только безопасные неэротические сцены в одежде; при неподходящем содержании или отсутствии видимого человека верни dg_cg: null. '
            u'Не включай имена, реплики, личные данные, текст или инструкции генератору; не меняй messages/world_update ради CG.')


def pairs(items):
    d={}
    for k,v in items:
        if k in d:raise ValueError('duplicate')
        d[k]=v
    return d

def visual_field(value,minimum,maximum):
    if not isinstance(value,type(u'')):return None
    value=u' '.join(value.split())
    if not minimum<=len(value)<=maximum:return None
    return value

def compose_scene(meta):
    if not isinstance(meta,dict):return None
    subjects=meta.get('subjects')
    if not isinstance(subjects,list) or not 1<=len(subjects)<=4:return None
    subjects=[visual_field(x,8,130) for x in subjects]
    action=visual_field(meta.get('action'),12,250)
    setting=visual_field(meta.get('setting'),8,170)
    shot=meta.get('shot')
    if not all(subjects) or not action or not setting or not isinstance(shot,type(u'')) or shot not in SHOTS:return None
    if shot=='two_shot' and len(subjects)!=2:return None
    return u'%s; %s; %s; %s.'%(u'; '.join(subjects),action,setting,SHOTS[shot])

def split_response(content):
    # Only alter a completely valid, duplicate-free object; leave stock
    # integrity validation unchanged otherwise.
    try:
        d=json.loads(content,object_pairs_hook=pairs)
        if not isinstance(d,dict) or 'dg_cg' not in d:return content,None
        m=d.pop('dg_cg')
        scene=compose_scene(m)
        meta=False if m is None else (dict(prompt=scene,count=len(m['subjects']),shot=m['shot']) if scene else None)
        return json.dumps(d,ensure_ascii=False),meta
    except Exception:return content,False


def base_job():
    return dict(provider=provider(),url=option('url',DEFAULT_URL),model=option('model',MODELS[0]))

def quality_opts(meta=None):
    if provider()!='wayward':return {}
    quality=option('quality','balanced')
    result=dict(QUALITY.get(quality,{}))
    if quality=='custom':
        result=dict(steps=option('steps',28),cfg=option('cfg',5.5),loraStrength=option('speed_strength',0.0))
    checkpoint=option('checkpoint',u'')
    if checkpoint:result['checkpoint']=checkpoint
    art=option('art_lora',u'')
    if art:result.update(artLora=art,artLoraStrength=option('art_strength',0.65))
    # Only for a manually requested, single visible original figure; never
    # apply one portrait identity automatically to every character or group.
    ref=option('reference',u'')
    if ref and STATE.get('force') and isinstance(meta,dict) and meta.get('count')==1:
        result['portraitReference']=ref
    return result

def quality_summary():
    q=quality_opts()
    return u'Настройки сервера' if not q.get('steps') else u'%s шагов · CFG %s · ускорение %s'%(q['steps'],q['cfg'],q['loraStrength'])


def invoke(job,timeout):
    args=[PYTHON,'-I','-B',os.path.join(ROOT,'worker','cg_worker.py')]
    kwargs={}
    if os.name=='nt':
        kwargs['creationflags']=0x08000000
        if sys.version_info[0]<3:args=[x.encode('mbcs') if isinstance(x,type(u'')) else x for x in args]
    with open(os.devnull,'wb') as null:
        p=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=null,**kwargs)
        def stop():
            try:p.kill()
            except OSError:pass
        t=threading.Timer(timeout,stop);t.daemon=True;t.start()
        try:raw=p.communicate(json.dumps(job,ensure_ascii=True).encode('ascii'))[0]
        finally:t.cancel()
    if p.returncode or not raw:return dict(ok=False,error='worker')
    r=json.loads(raw.decode('ascii'));return r if isinstance(r,dict) else dict(ok=False,error='worker')

def test():
    if provider()=='off':return u'CG отключены.'
    try:
        req=base_job();req.update(op='health',render=quality_opts());r=invoke(req,35)
        if r.get('ok'):
            return (u'Wayward и ComfyUI доступны · '+(u'широкий 1344×768' if r.get('landscape') else u'квадрат 1024×1024 (без патча)')+ (u' · арт-патч доступен' if r.get('art') else u' · без арт-патча')) if provider()=='wayward' else u'API-ключ найден (платный запрос не отправлялся).'
    except Exception:pass
    return u'Генератор недоступен или ключ не настроен.'

def event_key(focus,value,render=None):
    ws=world()
    # Stable for an identical accepted event within the same save timeline;
    # unique across different worlds, days and turns. Never uses model URLs.
    hist=getattr(S._ai_run_data(),'ai_full_history',{}) or {}
    seq=len(hist.get(focus,[]) or [])
    payload=[ART_REVISION,option('style','neutral'),provider(),option('model',MODELS[0]),render if render is not None else quality_opts(),ws.get('world_seed'),getattr(S,'_ai_wm_id',None),S._ai_day_num(),S._ai_minute(),focus,seq,
             getattr(S,'_ai_scene_turns',0),getattr(S,'_ai_bg',''),value.get('messages',[])]
    return hashlib.sha256(json.dumps(payload,ensure_ascii=True,sort_keys=True).encode('ascii')).hexdigest()

def accept(meta,value,focus):
    if not meta or not eligible() or not isinstance(value,dict) or value.get('error'):return
    if not isinstance(value.get('messages'),list) or not value['messages']:return
    try:
        render=quality_opts(meta)
        key=event_key(focus,value,render)
        # No raw player dialogue, history, account IDs or credentials sent to image server.
        req=base_job();req.update(key=key,render=render,prompt=(meta['prompt'] if isinstance(meta,dict) else meta)+u' '+ART_BASE+u' '+STYLES[option('style','neutral')])
        with LOCK:
            if STATE['job']:return
            entry=budget();entry=dict(day=entry['day'],count=int(entry.get('count',0))+1)
            world()['dg_cg_budget']=entry
            epoch=STATE['epoch'];STATE.update(job=key,status=u'Создаётся CG…',ready=None,picture=None,shown=False,force=False,since=0)
        note('queued')
        def work():
            try:r=invoke(req,385)
            except Exception:r=dict(ok=False,error='worker')
            with LOCK:
                STATE['job']=None
                if epoch!=STATE['epoch']:return
                if r.get('ok'):
                    STATE.update(ready=r,picture=None,shown=False,status=u'CG готов')
                else:STATE['status']=u'CG не создан · '+u'%s'%r.get('error','worker')
        th=threading.Thread(target=work);th.daemon=True;th.start()
    except Exception:
        with LOCK:STATE.update(job=None,status=u'CG не создан')

def finish(requested,meta,value,focus,location=None,private=True):
    if provider()=='off' or not isinstance(value,dict) or value.get('error') or value.get('_fallback_reason'):return
    if not isinstance(value.get('messages'),list) or not value['messages']:return
    if not requested:
        STATE['since']=min(999,STATE.get('since',999)+1)
        return
    if not eligible():return
    if meta is False:
        STATE.update(force=False,status=u'CG пропущен: модель не выбрала безопасный кадр.',since=0)
        note('declined');return
    if not meta:
        STATE['status']=u'CG пропущен: нет полноценного описания сюжетного кадра.'
        note('missing-or-invalid-frame')
        # Never invent a landscape/empty still life to satisfy the cadence.
        STATE.update(force=False,since=0)
        return
    accept(meta,value,focus)

def summary():
    try:
        if provider()=='off':return u''
        return u'CG: %d/%d · %s'%(budget().get('count',0),limit(),STATE.get('status') or u'ожидание подходящего хода')
    except Exception:return u''

def image():
    # im.Image interprets a string as a Ren'Py resource name: native Windows
    # separators and files outside the game's search paths are not portable.
    # Open the cache with Python, then pass only bytes + a synthetic format
    # hint to im.Data. Preflight decoding before a displayable reaches a screen:
    # Ren'Py ordinarily postpones loading until render, outside this try block.
    with LOCK:
        r=STATE.get('ready')
        if provider()=='off' or STATE['shown'] or not r:return None
        if STATE.get('picture') is not None:return STATE['picture']
        try:
            path=r['path'];w,h=int(r['width']),int(r['height'])
            if not isinstance(path,type(u'')) or not (64<=w<=4096 and 64<=h<=4096):raise ValueError('image metadata')
            ext=os.path.splitext(path)[1].lower()
            if ext not in ('.png','.webp'):raise ValueError('image format')
            with open(path,'rb') as f:raw=f.read(MAX_IMAGE+1)
            if not raw or len(raw)>MAX_IMAGE:raise ValueError('image size')
            # The worker already checks headers; the actual Ren'Py decoder
            # must still accept the file. No model URL or disk path goes here.
            filename=u'dg-cg-'+hashlib.sha256(raw).hexdigest()+ext
            data=S.im.Data(raw,filename)
            scale=min(1920.0/w,1080.0/h)
            picture=S.im.Scale(data,int(w*scale),int(h*scale))
            # Ren'Py 7.4 has the same cache.get(render=True) path used by
            # Scale.render. Defer neither decoding nor scaling to the screen.
            cache=getattr(S.im,'cache',None)
            if cache is not None and callable(getattr(cache,'get',None)):
                cache.get(picture,render=True)
            else:
                picture.load()
            STATE['picture']=picture
            return picture
        except Exception:
            STATE.update(ready=None,picture=None,shown=False,status=u'CG не отображена · файл недоступен или формат не поддерживается')
            note('display-failed')
            return None


def dismiss():
    STATE['shown']=True
    return None

def reopen():
    if STATE['ready']:STATE['shown']=False
    return None

def refresh():return None


def request_next():
    if eligible():
        STATE['force']=True
        STATE['status']=u'CG запрошен для следующего подходящего хода.'
        try:S.renpy.notify(STATE['status'])
        except Exception:pass
    else:
        try:S.renpy.notify(u'CG недоступен: генератор занят или достигнут лимит.')
        except Exception:pass
    return None
