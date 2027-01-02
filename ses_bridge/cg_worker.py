# -*- coding: utf-8 -*-
"""Independent image transport. No SES/ChatGPT credentials or dialogue history."""
import base64
import hashlib
import json
import os
import re
import struct
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit, quote
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import HTTPError

MAX_IMAGE = 24 * 1024 * 1024
KEY = re.compile(r'^[a-f0-9]{64}$')
OPENAI_MODELS = ('gpt-image-2.6-flare', 'gpt-image-2.6-sunburst')

class Failure(Exception):
    pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise Failure('redirect')

def endpoint(value):
    if not isinstance(value, str):
        raise Failure('address')
    p = urlsplit(value.strip())
    if (p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password
            or p.path not in ('', '/') or p.query or p.fragment):
        raise Failure('address')
    return p.geturl().rstrip('/')

def http(url, body=None, headers=None, timeout=12, limit=1024*1024, proxy=False):
    h = dict(headers or {})
    wire = None if body is None else json.dumps(body, ensure_ascii=True).encode('ascii')
    if wire is not None:
        h['Content-Type'] = 'application/json'
    req = Request(url, data=wire, headers=h)
    opener = build_opener(NoRedirect(), ProxyHandler() if proxy else ProxyHandler({}))
    with opener.open(req, timeout=timeout) as response:
        raw = response.read(limit+1)
    if len(raw) > limit:
        raise Failure('oversize')
    return raw

def obj(url, body=None, **kw):
    result = json.loads(http(url, body, **kw))
    if not isinstance(result, dict):
        raise Failure('response')
    return result

def media_info(raw):
    # File type and dimensions from the header; the renderer never opens a URL.
    if raw.startswith(b'\x89PNG\r\n\x1a\n') and len(raw)>=45 and raw[12:16]==b'IHDR' and raw[-8:-4]==b'IEND':
        w,h = struct.unpack('>II', raw[16:24]); ext='png'
    elif len(raw)>=30 and raw[:4]==b'RIFF' and raw[8:12]==b'WEBP' and int.from_bytes(raw[4:8],'little')+8==len(raw):
        kind=raw[12:16]; ext='webp'
        if kind==b'VP8X':
            w=1+int.from_bytes(raw[24:27],'little'); h=1+int.from_bytes(raw[27:30],'little')
        elif kind==b'VP8L' and raw[20]==47:
            bits=int.from_bytes(raw[21:25],'little'); w=(bits&0x3fff)+1; h=((bits>>14)&0x3fff)+1
        elif kind==b'VP8 ' and raw[23:26]==b'\x9d\x01\x2a':
            w,h=struct.unpack('<HH',raw[26:30]); w&=0x3fff; h&=0x3fff
        else: raise Failure('image-format')
    else: raise Failure('image-format')
    if not (64<=w<=4096 and 64<=h<=4096): raise Failure('image-size')
    return ext,w,h

def cache_root():
    return Path(os.environ.get('LOCALAPPDATA') or Path.home())/'DON-GEN'/'ses-connect'/'cg'

def existing(root,key):
    for ext in ('png','webp'):
        p=root/(key+'.'+ext)
        if p.is_file():
            try:
                if p.stat().st_size>MAX_IMAGE: continue
                _,w,h=media_info(p.read_bytes())
                return dict(ok=True,path=str(p),width=w,height=h,cached=True)
            except (OSError,Failure): pass
    return None

def store(root,key,raw):
    if len(raw)>MAX_IMAGE: raise Failure('oversize')
    ext,w,h=media_info(raw)
    root.mkdir(parents=True,exist_ok=True)
    p=root/(key+'.'+ext)
    fd,tmp=tempfile.mkstemp(prefix='.cg-',dir=str(root))
    try:
        with os.fdopen(fd,'wb') as f: f.write(raw)
        os.replace(tmp,p)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    return dict(ok=True,path=str(p),width=w,height=h,cached=False)

def wayward(job):
    base=endpoint(job['url']); key=job['key']
    health=obj(base+'/api/image/health')
    if health.get('server')!='wayward-imagegen' or health.get('status')!='ok' or health.get('comfyui')!='connected':
        raise Failure('offline')
    # Foreground Wayward submits supersede previous pending jobs. Never submit
    # into a busy shared server, and never send bypassCache/cancel/delete.
    jobs=health.get('jobs') or {}
    if jobs.get('active') or jobs.get('queued'): raise Failure('busy')
    name='ses-cg-'+key
    # Existing v0.1.0 always flips landscape presets to portrait. Square is the
    # safe default until an explicitly landscape-capable server is selected.
    landscape='ses-cg-landscape' in (health.get('capabilities') or [])
    body=dict(talentId=name,talentName=name,imageType='ses-cg',prompt=job['prompt'],
              negativePrompt='photorealistic, 3d render, oil painting, vintage sepia filter, empty scenery, still life, faceless figures, chibi, text, watermark, logo, extra limbs, malformed hands, duplicate people, nudity, sexual content',workflow='illustrious',
              promptHash=key,seed=int(key[:8],16),width=1344 if landscape else 1024,height=768 if landscape else 1024)
    r=obj(base+'/api/image/generate',body,timeout=25)
    deadline=time.monotonic()+120
    while r.get('status') in ('queued','processing'):
        if time.monotonic()>=deadline: raise Failure('timeout')
        pid=r.get('promptId')
        if not isinstance(pid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}',pid): raise Failure('job-id')
        time.sleep(1.5)
        r=obj(base+'/api/image/status/'+quote(pid,safe=''))
    if r.get('status')!='completed': raise Failure('generation')
    path=r.get('imageUrl')
    if not isinstance(path,str) or not path.startswith('/images/') or '\\' in path or '?' in path or '#' in path:
        raise Failure('image-url')
    return http(base+path,limit=MAX_IMAGE,timeout=25)

def openai_image(job):
    key=os.environ.get('OPENAI_API_KEY','').strip()
    if not key: raise Failure('api-key')
    model=job.get('model','gpt-image-2.6-flare')
    if model not in OPENAI_MODELS: raise Failure('model')
    body=dict(model=model,prompt=job['prompt'],n=1,size='1536x864',quality='medium',output_format='png')
    r=obj('https://api.openai.com/v1/images/generations',body,headers={'Authorization':'Bearer '+key},
          timeout=140,limit=MAX_IMAGE*2,proxy=True)
    return base64.b64decode(r['data'][0]['b64_json'],validate=True)

def execute(job,root=None):
    root=cache_root() if root is None else Path(root)
    if job.get('op')=='health':
        if job.get('provider')=='wayward':
            r=obj(endpoint(job['url'])+'/api/image/health'); return dict(ok=r.get('status')=='ok' and r.get('comfyui')=='connected' and r.get('server')=='wayward-imagegen',landscape='ses-cg-landscape' in (r.get('capabilities') or []))
        return dict(ok=bool(os.environ.get('OPENAI_API_KEY','').strip())) if job.get('provider')=='openai' else dict(ok=False)
    key=job.get('key',''); prompt=job.get('prompt')
    if not KEY.fullmatch(key) or not isinstance(prompt,str) or not 1<=len(prompt)<=1800: raise Failure('format')
    provider=job.get('provider')
    if provider not in ('wayward','openai'): raise Failure('provider')
    hit=existing(root,key)
    if hit: return hit
    data=wayward(job) if provider=='wayward' else openai_image(job)
    return store(root,key,data)

def main():
    try:
        raw=sys.stdin.buffer.read(16385)
        if len(raw)>16384: raise Failure('format')
        r=execute(json.loads(raw))
    except Failure as e: r=dict(ok=False,error=str(e))
    except HTTPError as e: r=dict(ok=False,error='HTTP-%d'%e.code)
    except Exception as e: r=dict(ok=False,error=type(e).__name__)
    sys.stdout.buffer.write(json.dumps(r,ensure_ascii=True).encode('ascii'))

if __name__=='__main__': main()
