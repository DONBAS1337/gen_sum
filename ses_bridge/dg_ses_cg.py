# -*- coding: utf-8 -*-
"""Optional CG presentation for the user's installed game. Python 2.7 shim."""
from __future__ import unicode_literals
import hashlib
import json
import os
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
STYLES={'neutral':u'Original hand-drawn anime visual novel illustration, natural colors, scenic framing.',
        'warm':u'Original hand-drawn anime illustration, warm summer palette, soft natural light, gentle expressive linework.',
        'cinematic':u'Original cinematic anime illustration, detailed environmental composition, expressive lighting, subtle saturated accents.'}
# Neutral insert shots of public places, never a reconstructed game asset or character.
INSERTS={'bg int_musclub':u'music stands, a closed instrument case and sunlight on a wooden rehearsal room floor',
         'bg ext_musclub':u'a sunlit path outside a modest wooden music clubhouse',
         'bg ext_square':u'a quiet summer camp gathering square with benches and trees',
         'bg int_library':u'books on a desk in a quiet sunlit camp library',
         'bg ext_library':u'an inviting shady path and library building',
         'bg ext_beach':u'sunlight on a calm lake, sand and ripples',
         'bg ext_stage_normal':u'a small outdoor stage with empty chairs and summer trees',
         'bg int_dining_hall_people':u'a dining table with cups and plates in a bright camp dining hall',
         'bg ext_playground':u'a grassy recreation area with trees and benches',
         'bg ext_boathouse':u'wooden dock, calm lake and soft afternoon light'}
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
    choices={'provider':('off','wayward','openai'),'frequency':tuple(LIMITS),'model':MODELS,'style':tuple(STYLES)}.get(name)
    if choices is not None:
        return value if isinstance(value,type(u'')) and value in choices else default
    return default if value is None else value

def provider():
    p=option('provider','off');return p if p in ('off','wayward','openai') else 'off'

def configure(name,value):
    if name=='provider' and value in ('off','wayward','openai'):
        reset(); S.persistent.dg_ses_cg_provider=value
    elif name=='frequency' and value in LIMITS:S.persistent.dg_ses_cg_frequency=value
    elif name=='model' and value in MODELS:S.persistent.dg_ses_cg_model=value
    elif name=='style' and value in STYLES:S.persistent.dg_ses_cg_style=value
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
    return (u'\n[CG: обязательное поле запланированного кадра] В этом ответе верни на верхнем уровне JSON поле "dg_cg": '
            u'{"prompt":"English concise visual description"}. Обычная беседа, игра, прогулка или репетиция уже достаточны; '
            u'не жди исключительного события. Опиши только реально происходящий безопасный неэротический момент, '
            u'естественные позы, текущую одежду, окружение, освещение и композицию. Оригинальная иллюстрация, не копия спрайта или CG. '
            u'Если кадр неуместен из-за интимного, сексуального, жестокого или иного небезопасного содержания, верни "dg_cg": null. '
            u'Не выдумывай событий ради изображения, не подменяй обычные messages/world_update. Не добавляй текст на картинку.')


def pairs(items):
    d={}
    for k,v in items:
        if k in d:raise ValueError('duplicate')
        d[k]=v
    return d

def split_response(content):
    # Only alter a completely valid, duplicate-free object; leave stock
    # integrity validation unchanged otherwise.
    try:
        d=json.loads(content,object_pairs_hook=pairs)
        if not isinstance(d,dict) or 'dg_cg' not in d:return content,None
        m=d.pop('dg_cg'); meta=False
        if isinstance(m,dict) and isinstance(m.get('prompt'),type(u'')):
            p=u' '.join(m['prompt'].split())
            if 15<=len(p)<=1400:meta=p
        return json.dumps(d,ensure_ascii=False),meta
    except Exception:return content,False

def base_job():
    return dict(provider=provider(),url=option('url',DEFAULT_URL),model=option('model',MODELS[0]))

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
        req=base_job();req['op']='health';r=invoke(req,20)
        if r.get('ok'):
            return u'Wayward и ComfyUI доступны.' if provider()=='wayward' else u'API-ключ найден (платный запрос не отправлялся).'
    except Exception:pass
    return u'Генератор недоступен или ключ не настроен.'

def event_key(focus,value):
    ws=world()
    # Stable for an identical accepted event within the same save timeline;
    # unique across different worlds, days and turns. Never uses model URLs.
    hist=getattr(S._ai_run_data(),'ai_full_history',{}) or {}
    seq=len(hist.get(focus,[]) or [])
    payload=[ws.get('world_seed'),getattr(S,'_ai_wm_id',None),S._ai_day_num(),S._ai_minute(),focus,seq,
             getattr(S,'_ai_scene_turns',0),getattr(S,'_ai_bg',''),value.get('messages',[])]
    return hashlib.sha256(json.dumps(payload,ensure_ascii=True,sort_keys=True).encode('ascii')).hexdigest()

def accept(meta,value,focus):
    if not meta or not eligible() or not isinstance(value,dict) or value.get('error'):return
    if not isinstance(value.get('messages'),list) or not value['messages']:return
    try:
        key=event_key(focus,value)
        # No raw player dialogue, history, account IDs or credentials sent to image server.
        req=base_job();req.update(key=key,prompt=STYLES[option('style','neutral')]+u' Fully appropriate nonsexual scene. '+meta)
        with LOCK:
            if STATE['job']:return
            entry=budget();entry=dict(day=entry['day'],count=int(entry.get('count',0))+1)
            world()['dg_cg_budget']=entry
            epoch=STATE['epoch'];STATE.update(job=key,status=u'Создаётся CG…',ready=None,picture=None,shown=False,force=False,since=0)
        note('queued')
        def work():
            try:r=invoke(req,185)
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
        STATE['status']=u'Модель не вернула описание CG.'
        note('missing-field')
        # Only a neutral object/landscape insert, no characters or private
        # scene details, when an eligible public location is known.
        if private or location not in INSERTS:return
        meta=u'Atmospheric still-life insert, no people, no faces: '+INSERTS[location]+u'. No text.'
        note('neutral-insert')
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
