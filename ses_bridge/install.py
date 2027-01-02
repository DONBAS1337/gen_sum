# -*- coding: utf-8 -*-
"""Build a local SES variant using the installed v28 game and our overlay only."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
MODULES = ('dg_backend.py', 'dg_bkrr.py', 'dg_resources.py',
           'dg_source_7dl.py', 'dg_source_bkrr.py')
NAME = 'dg_ses_connector'
MARKER = 'don-gen/SES-Connect-1'

def inspect_game(path):
    root = Path(path).expanduser().resolve()
    game = root if root.name.lower() == 'game' else root / 'game'
    if not game.is_dir():
        raise ValueError('Не найдена папка game.')
    return game

def verify(game):
    expected = json.loads((HERE/'v28.json').read_text(encoding='utf-8'))
    if (len(expected)!=81 or not (game/'ses-assets.rpa').is_file()
            or (game/'ses-assets.rpa').stat().st_size!=226000493):
        raise ValueError('Установи SES v28 из исходного установщика в эту копию игры.')
    for name, digest in expected.items():
        path = game/name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError('Другая или неполная сборка SES. Проверь '+name)
        if name.endswith('.rpyc') and path.with_suffix('.rpy').exists():
            raise ValueError('Есть дополнительный исходник '+str(path.with_suffix('.rpy')))
    for path in game.glob('*_ai_live_*.rpy*'):
        if path.name not in expected:
            raise ValueError('Дополнительный скрипт SES '+path.name)

def files():
    for name in MODULES:
        yield HERE.parent/'don_gen'/name, 'worker/'+name
    for src,target in [('connector.rpy.in','connector.rpy'),('dg_ses_link.py','dg_ses_link.py'),('dg_ses_world.py','dg_ses_world.py'),
                       ('dg_ses_cg.py','dg_ses_cg.py'),('dg_ses_story.py','dg_ses_story.py'),('dg_ses_psychology.py','dg_ses_psychology.py'),('cg_worker.py','worker/cg_worker.py'),('worker.py','worker/worker.py'),('v28.json','v28.json')]:
        yield HERE/src,target

def health(dest):
    meta=json.loads((dest/'bridge.json').read_text(encoding='utf-8'))
    if meta.get('owner')!=MARKER or meta.get('version')!='P6.0-beta4':
        raise ValueError('Нужно обновить адаптер до P6.0-beta4.')
    for source,name in files():
        if source.read_bytes()!=(dest/name).read_bytes():
            raise ValueError('Переустанови адаптер. Отличается '+name)
    # Never run an arbitrary binary recorded in an existing game.
    if Path(meta['python']).resolve()!=Path(sys.executable).resolve():
        raise ValueError('Путь Python изменился. Установи адаптер заново.')
    try:
        proc=subprocess.run([sys.executable,'-I','-B',str(dest/'worker'/'worker.py')],
                            input=b'{"op":"health"}',stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,timeout=20)
        if proc.returncode or json.loads(proc.stdout)!=dict(ok=True,version='P6.0-beta4'):
            raise ValueError('Не удалось запустить локальный модуль P6.0-beta4.')
    except subprocess.TimeoutExpired:
        raise ValueError('Локальный модуль не ответил за 20 секунд.')

def save_probe(game,dest):
    folder=game/'saves' if (game/'saves').is_dir() else game
    with tempfile.TemporaryDirectory(prefix='.dgsc-doctor-',dir=str(folder)) as tmp:
        path=Path(tmp)/'проверка.json'
        tool=dest/'dg_ses_world.py'
        for day in (1,2):
            wire=(json.dumps(str(path),ensure_ascii=True)+'\n'+json.dumps({'world_state':{'day':day}})).encode('ascii')
            try:
                proc=subprocess.run([sys.executable,'-I','-B',str(tool),'--save-local'],input=wire,
                                    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=30)
                result=json.loads(proc.stdout)
            except subprocess.TimeoutExpired:
                raise ValueError('Проверка записи не ответила за 30 секунд.')
            except ValueError:
                raise ValueError('Локальный модуль записи не вернул диагностику.')
            if proc.returncode or not result.get('ok'):
                raise ValueError('Проверка записи не прошла: '+str(result))
        if json.loads(path.read_text(encoding='ascii'))['world_state']['day']!=2 or json.loads(Path(str(path)+'.bak').read_text(encoding='ascii'))['world_state']['day']!=1:
            raise ValueError('Не совпадает содержимое тестового сохранения.')

def apply(path, mode='install'):
    if sys.version_info<(3,8):
        raise ValueError('Нужен Python 3.8 или новее.')
    game = inspect_game(path)
    dest = game/'mods'/NAME
    if mode!='remove':
        verify(game)
    if mode=='check':
        return 'SES v28 OK. Проверены 80 скриптов и модуль спрайтов. Папки не менялись.'
    if dest.exists():
        if dest.is_symlink() or dest.resolve().parent!=dest.parent.resolve():
            raise ValueError('Не изменяю ссылку '+str(dest))
        meta = json.loads((dest/'bridge.json').read_text(encoding='utf-8'))
        if meta.get('owner')!=MARKER:
            raise ValueError('Папка не принадлежит адаптеру.')
    if mode=='doctor':
        if not dest.is_dir():
            raise ValueError('Адаптер не установлен.')
        health(dest)
        save_probe(game,dest)
        return 'SES Connect P6.0-beta4 OK. Проверены SES, файлы адаптера, запуск Python без сети и запись тестового сейва.'
    if mode=='remove' and not dest.exists():
        return 'Адаптер уже удалён.'
    if mode not in ('install','remove'):
        raise ValueError('Неверный режим.')
    parent=game.parent
    backup=parent/('DG-SES-backup-'+uuid.uuid4().hex)
    save_backup=None
    with tempfile.TemporaryDirectory(dir=str(parent)) as tmp:
        stage=Path(tmp)/NAME
        if mode=='install':
            stage.mkdir()
            (stage/'worker').mkdir()
            for source,target in files():
                shutil.copyfile(str(source),str(stage/target))
            (stage/'bridge.json').write_text(json.dumps(dict(owner=MARKER,version='P6.0-beta4',python=sys.executable)),encoding='utf-8')
            for script in stage.rglob('*.py'):
                compile(script.read_bytes(),str(script),'exec')
            health(stage)
            if (game/'saves').is_dir():
                # Copy only the mod's JSON slots (including custom worlds).
                slots=[x for x in (game/'saves').glob('ailive-*.json') if x.is_file() and not x.is_symlink()]
                custom=game/'saves'/'world_builder'
                if custom.is_dir() and not custom.is_symlink():
                    slots.extend(x for x in custom.glob('*/ailive-*.json') if x.is_file() and not x.is_symlink() and not x.parent.is_symlink())
                if slots:
                    save_backup=parent/('DG-SES-saves-'+uuid.uuid4().hex)
                    for x in slots:
                        target=save_backup/x.relative_to(game/'saves')
                        target.parent.mkdir(parents=True,exist_ok=True)
                        shutil.copy2(str(x),str(target))
            dest.parent.mkdir(parents=True,exist_ok=True)
        if dest.exists():
            dest.rename(backup)
        if mode=='install':
            try:
                stage.rename(dest)
            except Exception:
                if backup.exists():
                    backup.rename(dest)
                raise
    note=('\nПредыдущая папка адаптера сохранена в '+str(backup)) if backup.exists() else ''
    if save_backup:
        note+='\nКопия сохранений: '+str(save_backup)
    return ('Установлено в '+str(dest) if mode=='install' else
            'Адаптер удалён. SES снова использует исходные сетевые настройки.')+note

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('game',nargs='?',default=r'D:\SteamLibrary\steamapps\common\Everlasting Summer')
    parser.add_argument('--mode',choices=('check','install','remove','doctor'),default='install')
    opt=parser.parse_args()
    try:
        print(apply(opt.game,opt.mode))
    except (OSError,ValueError,SyntaxError) as exc:
        sys.exit('Ошибка установки. '+str(exc))
