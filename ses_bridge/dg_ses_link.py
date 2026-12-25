# -*- coding: utf-8 -*-
"""Ren'Py 7 shim. No HTTP client, portal credentials or session tokens here."""
from __future__ import unicode_literals
import hashlib
import json
import os
import subprocess
import sys
import threading

ROOT=os.path.dirname(os.path.abspath(__file__))
LOCK=threading.RLock()
TLS=threading.local()
SOURCE_NAMES={'off':u'Только SES','bkrr':u'БКРР','mi_7dl':u'7ДЛ','mi_dj':u'7ДЛ · DJ','mi_cl':u'7ДЛ · Классика'}
ERRORS={'login':u'Войди через браузер.', 'worker':u'Проверь Python 3 и установку адаптера.',
        'timeout':u'Время ожидания истекло.', 'provider':u'Не удалось выполнить запрос ChatGPT. Проверь вход, доступ к моделям и сеть.',
        'format':u'Ошибка формата запроса или ответа.', 'busy':u'Идёт другой запрос. Повтори позже.'}
ERRORS.update(paused=u'Новые генерации приостановлены. Уже отправленный запрос может завершиться.',
              model=u'Модель недоступна. Обнови список или выбери «Авто».',
              denied=u'Нет доступа к модели. Проверь доступ аккаунта.',
              limit=u'Лимит ChatGPT исчерпан. Повтори позже.',
              service=u'Сервис временно недоступен. Повтори позже.')
state=dict(profiles={},paused=False,preferred='',models=[],art={},visual='off',auth=False,model='',seven=False,bkrr=False,source='off',last=u'',count=0,failed=0)
_store=None
_request=None
_scene=None
_python=None

FIELDS=(('nature',u'Характер'),('voice',u'Речь'),('drive',u'Инициатива'),
        ('conflict',u'В споре'),('avoid',u'Избегает'))
FIELD_NAMES=dict(FIELDS)
MODES=('off','extend','replace')
MODE_NAMES={'off':u'Выкл.','extend':u'Дополнить','replace':u'Заменить'}
_personality=None

def clean(value):
    if not isinstance(value,type(u'')):
        return u''
    return u' '.join(u''.join(c for c in value if c not in u'[]{}' and
                             (c>=u' ' or c.isspace())).split())[:220]

def normalize(raw):
    if not isinstance(raw,dict):
        raw={}
    p=dict((k,clean(raw.get(k))) for k,label in FIELDS)
    p['mode']=raw.get('mode') if raw.get('mode') in MODES else 'off'
    source=raw.get('source')
    p['source']=source if isinstance(source,type(u'')) and source in SOURCE_NAMES else 'global'
    return p

def actors():
    return sorted(((key,item['name']) for key,item in _store._ai_char_info().items()),
                  key=lambda row:row[1])

def profile(actor):
    return normalize(state['profiles'].get(actor))

def save_field(actor,key,value):
    if actor not in _store._ai_char_info():
        return u'Персонаж недоступен.'
    profiles=dict(state['profiles'])
    p=profile(actor)
    if key=='reset':
        profiles.pop(actor,None)
    else:
        if key in FIELD_NAMES:
            if not isinstance(value,type(u'')):
                return u'Поле не изменено.'
            p[key]=clean(value)
        elif key=='source' and (value=='global' or value in SOURCE_NAMES):
            p[key]=value
        elif key=='mode' and value in MODES:
            p[key]=value
        else:
            return u'Поле не изменено.'
        profiles[actor]=p
    _store.persistent.dg_ses_profiles=profiles
    state['profiles']=profiles
    return u'Сохранено для всех смен SES.'

def actor_source(actor):
    if not actor:
        return 'off'
    p=state['profiles'].get(actor)
    if p and p['mode']!='off' and p['source']!='global' and _store._ai_character_enabled(actor):
        return p['source']
    return state['source']

def personality(char,default=u''):
    return describe(char,_personality(char,default))

def describe(char,base):
    p=state['profiles'].get(char)
    if not p or p['mode']=='off' or not _store._ai_character_enabled(char):
        return base
    parts=[label+u': '+p[key] for key,label in FIELDS if p[key]]
    if not parts:
        return base
    # Some SES prompts only keep the first 160 characters.
    result=u'. '.join(parts)
    if p['mode']=='extend' and base:
        result+=u'. Остальные черты: '+base
    return result

class Identities(dict):
    # Guests and the story director use a separate, shorter biography.
    # Resolve on read so a disabled profile never leaves a modified table.
    def get(self,char,default=None):
        return describe(char,dict.get(self,char,default))

class Voices(dict):
    def get(self,char,default=None):
        base=dict.get(self,char,default)
        p=state['profiles'].get(char)
        if not p or p['mode']=='off' or not _store._ai_character_enabled(char):
            return base
        if p['mode']=='replace' and any(p[k] for k,label in FIELDS):
            return p['voice'] or describe(char,u'')
        if not p['voice']:
            return base
        return p['voice']+(u'. '+base if base else u'')

def pause():
    state['paused']=not state['paused']
    _store.persistent.dg_ses_paused=state['paused']
    return ERRORS['paused'] if state['paused'] else u'Генерация разрешена.'

def select_model(slug):
    if slug and slug not in state['models']:
        return ERRORS['model']
    state['preferred']=slug
    _store.persistent.dg_ses_model=slug
    state['model']=''
    return u'Выбор модели сохранён.'


def _read(filename):
    with open(os.path.join(ROOT,filename),'rb') as stream:
        return json.loads(stream.read().decode('utf-8'))

def _stop(process):
    try:
        if process.poll() is None:
            process.kill()
    except OSError:
        pass

def _invoke(job,timeout):
    wire=json.dumps(job,ensure_ascii=True).encode('ascii')
    if len(wire)>2097152:
        return dict(ok=False,error='format')
    kwargs={}
    if os.name=='nt':
        kwargs['creationflags']=0x08000000
    args=[_python,'-I','-B',os.path.join(ROOT,'worker','worker.py')]
    if sys.version_info[0]<3 and os.name=='nt':
        args=[a.encode('mbcs') if isinstance(a,type(u'')) else a for a in args]
    with open(os.devnull,'wb') as null:
        proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=null,**kwargs)
        expired=threading.Event()
        def stop_late():
            expired.set()
            _stop(proc)
        timer=threading.Timer(timeout,stop_late)
        timer.daemon=True
        timer.start()
        try:
            raw=proc.communicate(wire)[0]
        finally:
            timer.cancel()
            _stop(proc)
    if proc.returncode or not raw:
        return dict(ok=False,error='timeout' if expired.is_set() else 'worker')
    return json.loads(raw.decode('ascii'))

def run(job,timeout):
    with LOCK:
        try:
            if job['op']=='generate' and not ready():
                result=dict(ok=False,error='paused' if state['paused'] else 'login')
            else:
                result=_invoke(job,timeout)
            if not isinstance(result,dict):
                raise ValueError()
        except Exception:
            result=dict(ok=False,error='worker')
        for k in ('auth','seven','bkrr'):
            if type(result.get(k)) is bool:
                state[k]=result[k]
        if job['op']=='status' and isinstance(result.get('art'),dict):
            state['art']=result['art']
        if job['op']=='check' and result.get('ok'):
            state['models']=result['models']
        if not state['auth'] or job['op']=='login':
            state['models']=[]
        if result.get('model'):
            state['model']=result['model']
        if not state['auth']:
            state['model']=''
        if not result.get('ok'):
            state['last']=ERRORS.get(result.get('error'),ERRORS['worker'])
            state['failed']+=1
        return result

def probe():
    if not ready():
        return ERRORS['paused' if state['paused'] else 'login']
    # Explicit, paid/limited model call with a fixed input only. No saved game data.
    example={'messages':[{'type':'event','text':u'Проба связи.'}],'world_update':{'relation_delta':0}}
    payload={'messages':[{'role':'user','content':u'Верни ровно этот JSON без разметки: '+json.dumps(example,ensure_ascii=False)}],
             'response_format':{'type':'json_object'},'max_tokens':150}
    raw,err=portal(json.dumps(payload),timeout=45)
    if err or not raw:
        return state['last'] or ERRORS['worker']
    try:
        result=json.loads(raw)
        if 'error' in result:
            return state['last'] or ERRORS['provider']
        choice=result['choices'][0]
        decoded=_store._ai_decode_dialogue_response(choice['message']['content'],choice['finish_reason'],require_complete=True)
        if decoded['ok']:
            return u'ChatGPT ответил. Проверка формата сцены SES пройдена.'
    except Exception:
        pass
    return ERRORS['format']

def control(op):
    if op=='probe':
        return probe()
    if op not in ('status','check','login','logout'):
        return u'Неизвестная команда.'
    result=run(dict(op=op),330 if op=='login' else 60)
    if not result.get('ok'):
        return state['last']
    if op=='check':
        return u'Список доступных моделей получен. Генерация не запускалась.'
    if op=='logout':
        return u'Локальный вход удалён.'
    if op=='login':
        return u'Вход завершён.' if state['auth'] else ERRORS['login']
    return u''

def choose(source):
    if source not in SOURCE_NAMES:
        raise ValueError('Unknown voice source')
    state['source']=source
    _store.persistent.dg_ses_voice=source
    return u'Источник речи — '+SOURCE_NAMES[source]

def choose_visual(source):
    if source not in ('off','seven','bkrr'):
        raise ValueError('Unknown image source')
    state['visual']=source
    _store.persistent.dg_ses_visual=source
    return u'Фон обновится при следующей смене сцены.'

def set_scene(bg_name):
    images=state['art'].get(state['visual'],{})
    if images:
        try:
            key=bg_name
            if key in _store._ai_locations():
                key=_store._ai_bg_for_tod(key,_store._ai_phase_tod())
            path=images.get(key)
            if path and os.path.isfile(path):
                picture=_store.im.Scale(path,1920,1080)
                _store.renpy.scene(layer='master')
                _store.renpy.show(tuple(key.split()),what=picture)
                return
        except Exception:
            pass
    return _scene(bg_name)

def ready():
    return state['auth'] and not state['paused']

def request(char,*args,**kwargs):
    previous=getattr(TLS,'actor',None)
    TLS.actor=char
    try:
        return _request(char,*args,**kwargs)
    finally:
        TLS.actor=previous

def portal(body,timeout=75,candidate=''):
    # Candidate is deliberately never read, saved, tested or forwarded.
    if not ready():
        return json.dumps({'error':{'code':'upstream_unavailable','message':ERRORS['paused' if state['paused'] else 'login']}}),None
    try:
        if isinstance(body,bytes):
            body=body.decode('utf-8')
        data=json.loads(body)
        payload=dict((k,data[k]) for k in ('messages','response_format','max_tokens') if k in data)
        actor=getattr(TLS,'actor',None)
        day=_store._ai_day_num() if actor else 1
        job=dict(op='generate',payload=payload,actor=actor,day=day,source=actor_source(actor),model=state['preferred'])
        response=run(job,max(90,min(240,int(timeout)*3)))
        if not response.get('ok'):
            return json.dumps({'error':{'code':'upstream_unavailable','message':state['last']}}),None
        content=response['content']
        if not content:
            raise ValueError()
        output={'model':response.get('model',''),'choices':[{'index':0,'finish_reason':'stop',
                'message':{'role':'assistant','content':content}}]}
        state['count']+=1
        if actor:
            state['last']=(u'Источник речи не прочитан. Использован стиль SES.' if response.get('ref_error')
                           else u'Последний диалог · образцов речи %d' % response.get('samples',0))
        return json.dumps(output,ensure_ascii=False),None
    except Exception:
        state['last']=ERRORS['format']
        state['failed']+=1
        return None,'connector-format'

def masked():
    return u'ChatGPT' if ready() else u''

def disabled(*args,**kwargs):
    raise RuntimeError('Player network unavailable in SES Connect')

def notice():
    _store.renpy.notify(u'Сетевой чат игроков отключён в SES Connect.')

def install(store,config):
    global _store,_request,_python,_scene,_personality
    # Block the old transport even if initialization is interrupted.
    store._ai_portal_post=portal
    store._ai_api_key=ready
    store._ai_open_player_chat=notice
    store._chat_request=disabled
    store._ChatStream=disabled
    store._AiPlayerChat=disabled
    store._ai_key_masked=masked
    store._ai_save_api_key=disabled
    store._ai_check_api_key=disabled
    store._ai_paste_key=disabled
    store._AI_KEY_PORTAL_URL=''
    store._AI_CHAT_ORIGIN=''
    store._AI_MODEL='ChatGPT'
    if getattr(store,'_AI_MOD_VERSION',None)!='v28':
        raise RuntimeError('SES Connect requires v28')
    for name,digest in _read('v28.json').items():
        with open(os.path.join(config.gamedir,name),'rb') as f:
            if hashlib.sha256(f.read()).hexdigest()!=digest:
                raise RuntimeError('SES Connect version mismatch: '+name)
    _store=store
    if store._ai_request is not request:
        _request=store._ai_request
    store._ai_request=request
    if store._ai_set_bg is not set_scene:
        _scene=store._ai_set_bg
    store._ai_set_bg=set_scene
    if store._ai_personality is not personality:
        _personality=store._ai_personality
    store._ai_personality=personality
    store._AI_CONVERSATION_IDENTITIES=Identities(store._AI_CONVERSATION_IDENTITIES)
    store._AI_CONVERSATION_VOICES=Voices(store._AI_CONVERSATION_VOICES)
    saved=getattr(store.persistent,'dg_ses_profiles',None)
    state['profiles']=dict((k,normalize(v)) for k,v in saved.items()
                           if k in store._AI_CHAR_INFO) if isinstance(saved,dict) else {}
    state['paused']=getattr(store.persistent,'dg_ses_paused',None) is True
    preferred=getattr(store.persistent,'dg_ses_model',None)
    state['preferred']=preferred if isinstance(preferred,type(u'')) and clean(preferred)==preferred else ''
    state.update(auth=False,model='',models=[])
    visual=getattr(store.persistent,'dg_ses_visual',None)
    state['visual']=visual if visual in ('seven','bkrr') else 'off'
    _python=_read('bridge.json')['python']
    if not os.path.isabs(_python) or not os.path.isfile(_python):
        raise RuntimeError('Python 3 missing. Run SES Connect installer again.')
    source=getattr(store.persistent,'dg_ses_voice',None)
    state['source']=source if source in SOURCE_NAMES else 'off'
    config.label_overrides['ai_key_settings']='dgsc_account'
    config.label_overrides['ai_ask_api_key']='dgsc_account'
    store.mods['ai_live']=u'Still Everlasting Summer · ChatGPT'
    control('status')
