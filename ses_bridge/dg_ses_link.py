# -*- coding: utf-8 -*-
"""Ren'Py 7 shim. No HTTP client, portal credentials or session tokens here."""
from __future__ import unicode_literals
import hashlib
import json
import os
import subprocess
import sys
import threading
import dg_ses_world
import dg_ses_cg
import dg_ses_story

ROOT=os.path.dirname(os.path.abspath(__file__))
LOCK=threading.RLock()
TLS=threading.local()
SOURCE_NAMES={'off':u'Только SES','bkrr':u'БКРР','mi_7dl':u'7ДЛ','mi_dj':u'7ДЛ · DJ','mi_cl':u'7ДЛ · Классика'}
ERRORS={'login':u'Войди через браузер.', 'worker':u'Проверь Python 3 и установку адаптера.',
        'timeout':u'Время ожидания истекло.', 'provider':u'Не удалось выполнить запрос ChatGPT. Проверь вход, доступ к моделям и сеть.',
        'format':u'Ошибка формата запроса или ответа.', 'busy':u'Идёт другой запрос. Повтори позже.'}
ERRORS.update(source=u'Подходящие локальные примеры не найдены.',paused=u'Новые генерации приостановлены. Уже отправленный запрос может завершиться.',
              model=u'Модель недоступна. Обнови список или выбери «Авто».',
              denied=u'Нет доступа к модели. Проверь доступ аккаунта.',
              limit=u'Лимит ChatGPT исчерпан. Повтори позже.',
              service=u'Сервис временно недоступен. Повтори позже.')
state=dict(usage={},economy=False,background_model='',profiles={},paused=False,preferred='',models=[],art={},visual='off',auth=False,model='',seven=False,bkrr=False,source='off',last=u'',count=0,failed=0)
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
_completion=None

# Local-only compatibility shim for the v28 dialogue input screen. The stock
# screen and its script labels remain responsible for gameplay and saves.
_talk_engine=None
_talk_original=None
_talk_open=False
_TALK_SCREEN='ai_player_input_screen'
_TALK_OVERLAY='dgsc_talk_controls'
_TALK_COMMANDS=('nav','look','silent')
_TALK_RESULTS=_TALK_COMMANDS+('send','do','leave','manual_enter','cancel_action','case','topic')

def talk_log(event,command=None,source=None):
    # Never log a player's text, model output, or anything else from the scene.
    try:
        msg='[DG-SES UI] '+event
        if command in _TALK_RESULTS:
            msg+=' '+command
        if source in ('mouse','key'):
            msg+=' '+source
        _store._ai_log_note(msg)
    except Exception:
        pass

def talk_controls_active():
    if not _talk_open or _talk_engine is None:
        return False
    try:
        sc=_talk_engine.get_screen(_TALK_SCREEN)
        if sc is None or sc.scope.get('_ask_close') or sc.scope.get('pending'):
            return False
        for name in ('ai_mod_game_menu','ai_loading_screen','dgsc_settings'):
            if _talk_engine.get_screen(name) is not None:
                return False
        return True
    except Exception:
        return False

def talk_command(command,source):
    # Ren'Py Function returns the non-None value to the current call_screen.
    # Never jump labels from a screen callback or bypass the stock dispatcher.
    if command not in _TALK_COMMANDS or not talk_controls_active():
        return None
    talk_log('action',command,source)
    return command

def talk_call_screen(name,*args,**kwargs):
    global _talk_open
    if name!=_TALK_SCREEN or _talk_open:
        return _talk_original(name,*args,**kwargs)
    # Secondary prompts (such as gifting an item) keep their own semantics.
    if kwargs.get('pending') or (len(args)>1 and args[1]):
        return _talk_original(name,*args,**kwargs)
    try:
        if dg_ses_world.checkpoint():return 'leave'
    except Exception:dg_ses_world.note('clock-checkpoint-failed')
    _talk_open=True
    shown=False
    try:
        try:
            _talk_engine.show_screen(_TALK_OVERLAY)
            shown=True
            talk_log('overlay-open')
        except Exception:
            talk_log('overlay-unavailable')
        result=_talk_original(name,*args,**kwargs)
        talk_log('result',result if result in _TALK_RESULTS else None)
        return result
    finally:
        _talk_open=False
        if shown:
            try:
                _talk_engine.hide_screen(_TALK_OVERLAY)
            except Exception:
                talk_log('overlay-cleanup-failed')

def install_talk_controls(engine):
    global _talk_engine,_talk_original
    if engine is None or not callable(getattr(engine,'call_screen',None)):
        return
    if engine.call_screen is not talk_call_screen:
        _talk_original=engine.call_screen
        _talk_engine=engine
        engine.call_screen=talk_call_screen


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


def toggle_economy():
    state['economy']=not state['economy']
    _store.persistent.dg_ses_economy=state['economy']
    return u'Экономный режим включён.' if state['economy'] else u'Стандартная длина ответа.'

def select_background(slug):
    if slug and slug not in state['models']:
        return ERRORS['model']
    state['background_model']=slug
    _store.persistent.dg_ses_background=slug
    return u'Фоновая модель сохранена.'

def usage_rows():
    return sorted(state['usage'].items())

def record_usage(job,result):
    key=u'Диалоги' if job.get('actor') else u'Фон и прочее'
    if job.get('probe'):
        key=u'Проверка'
    if job.get('op')=='study':
        key=u'Анализ речи'
    row=dict(state['usage'].get(key,{}))
    row['calls']=row.get('calls',0)+1
    row['errors']=row.get('errors',0)+(0 if result.get('ok') else 1)
    usage=result.get('usage') or {}
    for name in ('input_tokens','output_tokens','total_tokens','cached_tokens'):
        val=usage.get(name)
        if type(val) is int and val>=0:
            row[name]=row.get(name,0)+val
    row['reported']=row.get('reported',0)+int('total_tokens' in usage or ('input_tokens' in usage and 'output_tokens' in usage))
    state['usage'][key]=row

def completion(*args,**kwargs):
    previous=getattr(TLS,'channel',None)
    TLS.channel=kwargs.get('channel',args[8] if len(args)>8 else 'completion')
    try:
        genre=kwargs.get('prose_genre',args[7] if len(args)>7 else None)
        if genre=='finale':
            try:
                hint=dg_ses_world.story_finale()
                if hint:
                    rule,evidence=hint
                    if args:args=(args[0]+rule,)+args[1:]
                    else:kwargs['system']+=rule
                    if len(args)>1:args=(args[0],args[1]+u'\nАрхив смены: '+evidence)+args[2:]
                    else:kwargs['user_text']+=u'\nАрхив смены: '+evidence
                    if len(args)<=4 and 'max_tokens' not in kwargs:
                        kwargs['max_tokens']=2400
            except Exception:pass
        return _completion(*args,**kwargs)
    finally:
        TLS.channel=previous

def study_source(actor):
    p=profile(actor)
    source=p['source'] if p['source']!='global' else state['source']
    if source=='off':
        return ERRORS['source']
    result=run(dict(op='study',actor=actor,source=source,model=state['background_model'] or state['preferred']),180)
    if not result.get('ok'):
        return state['last']
    # Preserve manually authored fields and mode. Never activate a draft.
    count=0
    for key,label in FIELDS:
        value=clean(result.get('traits',{}).get(key))
        if not profile(actor)[key] and value:
            save_field(actor,key,value)
            count+=1
    return u'Заполнено пустых полей: %d. Проверь текст и выбери режим применения.' % count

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
            if job['op'] in ('generate','study') and not ready():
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
        if job['op'] in ('generate','study'):
            record_usage(job,result)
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
    previous=getattr(TLS,'probe',False)
    TLS.probe=True
    try:
        raw,err=portal(json.dumps(payload),timeout=45)
    finally:
        TLS.probe=previous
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
    previous_hint=getattr(TLS,'scene_hint',None)
    previous_cg_hint=getattr(TLS,'cg_hint',None)
    previous_cg=getattr(TLS,'cg_meta',None)
    previous_story=getattr(TLS,'story_request',False)
    previous_story_meta=getattr(TLS,'story_meta',None)
    TLS.story_request=False
    TLS.story_meta=None
    TLS.cg_meta=None
    TLS.cg_hint=None
    TLS.actor=char
    TLS.scene_hint=None
    try:
        try:
            player=args[1] if len(args)>1 else kwargs.get('player_input','')
            TLS.scene_hint=dg_ses_world.prompt_hint(char,player)
        except Exception:pass
        try:
            story_hint=dg_ses_world.story_hint(char,player,state['economy'])
            if story_hint:
                TLS.scene_hint=(TLS.scene_hint or u'')+story_hint+dg_ses_story.metadata_instruction()
                TLS.story_request=True
        except Exception:pass
        try:
            if dg_ses_world.scene_enabled():TLS.cg_hint=dg_ses_cg.prompt_hint()
        except Exception:pass
        result=_request(char,*args,**kwargs)
        if TLS.cg_hint and isinstance(result,dict) and not result.get('error') and not result.get('_fallback_reason'):
            result['_dg_cg']=TLS.cg_meta
        if TLS.story_request and TLS.story_meta and isinstance(result,dict) and not result.get('error') and not result.get('_fallback_reason'):
            result['_dg_story']=TLS.story_meta
        return result
    finally:
        TLS.actor=previous
        TLS.scene_hint=previous_hint
        TLS.cg_meta=previous_cg
        TLS.cg_hint=previous_cg_hint
        TLS.story_request=previous_story
        TLS.story_meta=previous_story_meta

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
        probe=getattr(TLS,'probe',False)
        # Background helpers can run inside a dialogue. Tag explicitly.
        if getattr(TLS,'channel',None) is not None:
            actor=None
        hint=getattr(TLS,'scene_hint',None)
        cg_hint=getattr(TLS,'cg_hint',None) if actor and not probe else None
        story_requested=bool(actor and not probe and getattr(TLS,'story_request',False))
        if story_requested:TLS.story_meta=None
        if cg_hint:
            TLS.cg_meta=None
            hint=(hint or u'')+cg_hint
        if actor and hint:
            # Keep the player's exact words unchanged. The local rule is system context.
            msgs=payload.get('messages',[])
            if msgs and msgs[0].get('role')=='system':msgs[0]['content']+=hint
        day=_store._ai_day_num() if actor else 1
        job=dict(op='generate',payload=payload,actor=actor,day=day,source=actor_source(actor),model=state['preferred'] if actor or probe else (state['background_model'] or state['preferred']),economy=state['economy'] and not probe,probe=probe)
        response=run(job,max(90,min(240,int(timeout)*3)))
        if not response.get('ok'):
            return json.dumps({'error':{'code':'upstream_unavailable','message':state['last']}}),None
        content=response['content']
        if cg_hint:content,TLS.cg_meta=dg_ses_cg.split_response(content)
        if story_requested:content,TLS.story_meta=dg_ses_story.split_response(content)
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
    global _store,_request,_python,_scene,_personality,_completion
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
    state.update(auth=False,model='',models=[],economy=getattr(store.persistent,'dg_ses_economy',False) is True)
    bg=getattr(store.persistent,'dg_ses_background',None)
    state['background_model']=bg if isinstance(bg,type(u'')) else ''
    original=getattr(store,'_ai_simple_completion',None)
    if original is not None and original is not completion:
        _completion=original
        store._ai_simple_completion=completion
    visual=getattr(store.persistent,'dg_ses_visual',None)
    state['visual']=visual if visual in ('seven','bkrr') else 'off'
    _python=_read('bridge.json')['python']
    if not os.path.isabs(_python) or not os.path.isfile(_python):
        raise RuntimeError('Python 3 missing. Run SES Connect installer again.')
    # New P4 installs default to the live camp; explicit existing choices remain.
    for key in ('agenda','initiative'):
        attr='dg_ses_'+key
        if getattr(store.persistent,attr,None) is None:setattr(store.persistent,attr,True)
    dg_ses_world.install(store,_python)
    dg_ses_cg.install(store,_python)
    source=getattr(store.persistent,'dg_ses_voice',None)
    state['source']=source if source in SOURCE_NAMES else 'off'
    config.label_overrides['ai_key_settings']='dgsc_account'
    config.label_overrides['ai_ask_api_key']='dgsc_account'
    store.mods['ai_live']=u'Still Everlasting Summer · ChatGPT'
    install_talk_controls(getattr(store,'renpy',None))
    control('status')
