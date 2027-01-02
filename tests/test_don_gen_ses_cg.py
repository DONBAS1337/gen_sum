import json
import os
import struct
import sys
import tempfile
import threading
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, mock_open, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ses_bridge'))
import cg_worker as w
import dg_ses_cg as cg

def png(w=64,h=64):
    def chunk(t,x):return struct.pack('>I',len(x))+t+x+struct.pack('>I',zlib.crc32(t+x)&0xffffffff)
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2,0,0,0))+chunk(b'IDAT',zlib.compress((b'\0'+b'\0'*3*w)*h))+chunk(b'IEND',b'')

class CGTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.calls=[];self.busy=False;self.cap=True; self.art=True; self.invalid=False
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def send(self,data,code=200):
                if isinstance(data,dict):data=json.dumps(data).encode()
                self.send_response(code);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):
                owner.calls.append(('GET',self.path))
                if self.path=='/api/image/health':self.send(dict(server='wayward-imagegen',status='ok',comfyui='connected',jobs={'active':int(owner.busy)},capabilities=(['ses-cg-landscape'] if owner.cap else [])+(['ses-cg-art-v2'] if owner.art else [])))
                elif self.path=='/api/image/status/job-1':self.send(dict(status='completed',imageUrl='/images/scene.png'))
                elif self.path=='/images/scene.png':self.send(b'invalid' if owner.invalid else png(128,64))
                else:self.send({},404)
            def do_POST(self):
                data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                owner.calls.append(('POST',self.path,data))
                self.send(dict(status='queued',promptId='job-1'))
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.job=dict(provider='wayward',url='http://127.0.0.1:%s'%self.server.server_port,key='a'*64,prompt='A peaceful summer scene.')
    def test_actual_http_and_cache(self):
        with patch.object(w.time,'sleep'):
            r=w.execute(self.job,self.tmp.name)
        self.assertTrue(r['ok']);self.assertEqual((r['width'],r['height']),(128,64))
        post=[x for x in self.calls if x[0]=='POST'][0][2]
        self.assertEqual(post['width'],1344);self.assertEqual(post['imageType'],'ses-cg');self.assertNotIn('bypassCache',post)
        self.assertEqual(post['promptHash'],'a'*64)
        self.assertIn('empty scenery',post['negativePrompt'])
        n=len(self.calls);self.assertTrue(w.execute(self.job,self.tmp.name)['cached']);self.assertEqual(len(self.calls),n)
    def test_busy_or_invalid_response(self):
        self.busy=True
        with self.assertRaisesRegex(w.Failure,'busy'):w.execute(self.job,self.tmp.name)
        self.assertFalse(any(x[0]=='POST' for x in self.calls))
        self.busy=False;self.invalid=True
        with patch.object(w.time,'sleep'),self.assertRaisesRegex(w.Failure,'image-format'):w.execute(self.job,self.tmp.name)
        self.assertFalse(list(Path(self.tmp.name).glob('*.png')))
    def test_unpatched_server_square(self):
        self.cap=False
        with patch.object(w.time,'sleep'):w.execute(self.job,self.tmp.name)
        post=[x for x in self.calls if x[0]=='POST'][0][2]
        self.assertEqual((post['width'],post['height']),(1024,1024))
    def test_openai_key_not_sent_to_wayward(self):
        with patch.dict(os.environ,{'OPENAI_API_KEY':'secret'}),patch.object(w,'obj',return_value={'data':[{'b64_json':__import__('base64').b64encode(png()).decode()}]}) as request:
            r=w.execute(dict(self.job,provider='openai'),self.tmp.name)
        self.assertTrue(r['ok']);args,kw=request.call_args
        self.assertEqual(args[0],'https://api.openai.com/v1/images/generations');self.assertEqual(args[1]['size'],'1536x864');self.assertEqual(kw['headers']['Authorization'],'Bearer secret')
    def test_split_and_off(self):
        plain='{"messages":[],"world_update":{}}'
        self.assertEqual(cg.split_response(plain),(plain,None))
        raw=json.dumps({'messages':[],'dg_cg':{'subjects':['A young adult in a green summer shirt'],'action':'Smiles and gestures toward a chair','setting':'Bright rehearsal room in daylight','shot':'medium'}})
        clean,meta=cg.split_response(raw);self.assertNotIn('dg_cg',json.loads(clean));self.assertTrue(meta)
        bad='{"messages":[],"messages":[],"dg_cg":{"prompt":"A peaceful illustration"}}'
        self.assertEqual(cg.split_response(bad),(bad,False))
        cg.install(SimpleNamespace(persistent=SimpleNamespace()),sys.executable)
        self.assertEqual(cg.prompt_hint(),'')
    def test_renpy_persistent_unset_settings(self):
        class RenpyPersistent:
            def __getattr__(self,name):return None
        st=SimpleNamespace(persistent=RenpyPersistent())
        cg.install(st,sys.executable)
        cg.configure('provider','wayward')
        self.assertEqual('Сервер: '+cg.option('url',cg.DEFAULT_URL),'Сервер: http://127.0.0.1:8189')
        self.assertEqual(cg.base_job(),dict(provider='wayward',url=cg.DEFAULT_URL,model=cg.MODELS[0]))
        self.assertEqual(cg.limit(),3)
        st.persistent.dg_ses_cg_frequency=[]
        st.persistent.dg_ses_cg_model=None
        st.persistent.dg_ses_cg_url=42
        self.assertEqual(cg.limit(),3)
        self.assertEqual(cg.base_job()['url'],cg.DEFAULT_URL)
        self.assertEqual(cg.base_job()['model'],cg.MODELS[0])
        self.assertIn('Укажи адрес',cg.configure('url','http://localhost:99999'))
        cg.configure('url','http://127.0.0.1:9191/')
        self.assertEqual(cg.base_job()['url'],'http://127.0.0.1:9191')
        cg.configure('frequency','often')
        self.assertEqual(cg.limit(),5)
        cg.configure('provider','openai')
        self.assertEqual(cg.base_job()['model'],cg.MODELS[0])

    def test_cadence_missing_and_decline(self):
        st=SimpleNamespace(persistent=SimpleNamespace(dg_ses_cg_provider='wayward',dg_ses_cg_frequency='often'),_ai_day_num=lambda:1)
        st._ai_run_data=lambda:SimpleNamespace(ai_world_state={})
        cg.install(st,sys.executable)
        self.assertIn('обязательное поле',cg.prompt_hint())
        val={'messages':[{'type':'event','text':'hello'}]}
        with patch.object(cg,'accept') as submit:
            cg.finish(True,None,val,'x','bg int_musclub',False)
            submit.assert_not_called()
            self.assertIn('нет полноценного описания',cg.STATE['status'])
            submit.reset_mock()
            cg.finish(True,None,val,'x','bg int_musclub',True)
            cg.finish(True,False,val,'x','bg int_musclub',False)
            submit.assert_not_called()
            self.assertEqual(cg.prompt_hint(),'')
            cg.finish(False,None,val,'x')
            self.assertTrue(cg.prompt_hint())
            cg.configure('frequency','very_often')
            self.assertEqual(cg.limit(),10)
            self.assertIn('cinematic',cg.configure('style','cinematic') and cg.option('style','neutral'))
        _,meta=cg.split_response('{"messages":[],"dg_cg":null}')
        self.assertIs(meta,False)

    def test_story_frame_contract_and_cache_revision(self):
        plan={'subjects':['A short-haired young adult in a green shirt','A young adult in a blue summer jacket'],
              'action':'Both laugh while sharing a sheet of handwritten music',
              'setting':'Camp rehearsal room, clear afternoon light','shot':'two_shot'}
        raw=json.dumps({'messages':[{'text':'untouched'}],'dg_cg':plan})
        clean,meta=cg.split_response(raw)
        self.assertEqual(json.loads(clean),{'messages':[{'text':'untouched'}]})
        self.assertIn('Both laugh',meta['prompt']);self.assertIn('two-shot',meta['prompt']);self.assertEqual(meta['count'],2)
        for bad in [dict(plan,subjects=[]),dict(plan,subjects=['A person alone']),dict(plan,shot='portrait'),
                    dict(plan,action=''),dict(plan,setting='x'*171),dict(plan,shot=[]),{'prompt':'An empty room with a book'}]:
            _,m=cg.split_response(json.dumps({'messages':[],'dg_cg':bad}))
            self.assertIsNone(m)
        st=SimpleNamespace(persistent=SimpleNamespace(dg_ses_cg_provider='wayward'),_ai_day_num=lambda:1,_ai_minute=lambda:500)
        ws={'world_seed':123};st._ai_run_data=lambda:SimpleNamespace(ai_world_state=ws,ai_full_history={})
        cg.install(st,sys.executable)
        val={'messages':[{'text':'untouched'}]}
        before=cg.event_key('x',val)
        cg.configure('style','warm')
        self.assertNotEqual(before,cg.event_key('x',val))
        gate=threading.Event()
        with patch.object(cg,'invoke',side_effect=lambda *a:(gate.set() or {'ok':False,'error':'test'})) as call:
            cg.accept(meta,val,'x');self.assertTrue(gate.wait(1))
            prompt=call.call_args.args[0]['prompt']
            self.assertTrue(prompt.startswith(meta['prompt']));self.assertIn('cel shadows',prompt)
            self.assertIn('preserve distinct colors',prompt)
            self.assertNotIn('untouched',prompt)
            for _ in range(100):
                if not cg.STATE['job']:break
                threading.Event().wait(.01)
        self.assertFalse(cg.STATE['job'])

    def test_health_exposes_landscape_capability(self):
        with patch.object(cg,'invoke',side_effect=lambda req,timeout:w.execute(req,self.tmp.name)):
            cg.install(SimpleNamespace(persistent=SimpleNamespace(dg_ses_cg_provider='wayward',dg_ses_cg_url=self.job['url'])),sys.executable)
            self.assertIn('1344×768',cg.test())
            self.cap=False
            self.assertIn('1024×1024',cg.test())

    def test_render_presets_and_art_options(self):
        cg.install(SimpleNamespace(persistent=SimpleNamespace(dg_ses_cg_provider='wayward')),sys.executable)
        self.assertEqual(cg.quality_opts(),dict(steps=28,cfg=5.5,loraStrength=0.0))
        cg.configure('quality','high');self.assertEqual(cg.quality_opts()['steps'],36)
        cg.configure('steps','30');cg.configure('cfg','5.2')
        self.assertEqual(cg.option('quality','balanced'),'custom')
        self.assertEqual(cg.quality_opts()['steps'],30)
        self.assertIn('диапазон',cg.configure('cfg','nan'))
        self.assertIn('имя',cg.configure('art_lora','../bad.safetensors'))
        cg.configure('art_lora','original-style.safetensors');cg.configure('art_strength','0.7')
        cg.configure('checkpoint','original-anime.safetensors')
        cg.configure('reference','original-portrait.png')
        render=cg.quality_opts({'count':1})
        self.assertNotIn('portraitReference',render)
        cg.STATE['force']=True
        self.assertNotIn('portraitReference',cg.quality_opts({'count':2}))
        self.assertIn('portraitReference',cg.quality_opts({'count':1}))
        self.assertEqual(render['artLora'],'original-style.safetensors')
        with patch.object(w.time,'sleep'):
            w.execute(dict(self.job,render=render),self.tmp.name)
        post=[x for x in self.calls if x[0]=='POST'][0][2]
        self.assertEqual(post['steps'],30);self.assertEqual(post['artLoraStrength'],0.7)
        self.assertEqual(post['checkpoint'],'original-anime.safetensors')
        cg.configure('provider','openai');self.assertEqual(cg.quality_opts(),{})

    def test_render_asset_validation_and_capability(self):
        for render in [{'steps':1000},{'cfg':float('nan')},{'loraStrength':True},{'artLora':'C:/x.safetensors'},
                       {'artLora':'../x.safetensors'},{'portraitReference':'../../x.png'},{'artLoraStrength':0.5}]:
            with self.assertRaises(w.Failure):w.execute(dict(self.job,render=render),self.tmp.name)
        self.art=False
        with self.assertRaisesRegex(w.Failure,'patch-required'):
            w.execute(dict(self.job,render={'artLora':'original.safetensors'}),self.tmp.name)
        self.assertFalse(any(x[0]=='POST' for x in self.calls))
        with patch.object(w.time,'sleep'):
            w.execute(dict(self.job,render={'steps':28,'cfg':5.5,'loraStrength':0}),self.tmp.name)
        self.assertTrue(any(x[0]=='POST' for x in self.calls))

    def test_windows_absolute_path_never_reaches_renpy_loader(self):
        path=r'C:\Users\Player\AppData\Local\DON-GEN\ses-connect\cg\scene.webp'
        raw=b'RIFF test WEBP bytes'
        im=SimpleNamespace(Data=Mock(return_value='image-data'),Scale=Mock(return_value='scaled-picture'),cache=SimpleNamespace(get=Mock()))
        cg.install(SimpleNamespace(persistent=SimpleNamespace(dg_ses_cg_provider='wayward'),im=im),sys.executable)
        cg.STATE['ready']=dict(path=path,width=1024,height=1024)
        with patch('builtins.open',mock_open(read_data=raw)) as opening:
            self.assertEqual(cg.image(),'scaled-picture')
            self.assertEqual(cg.image(),'scaled-picture')
            cg.dismiss();self.assertIsNone(cg.image());cg.reopen();self.assertEqual(cg.image(),'scaled-picture')
            opening.assert_called_once_with(path,'rb')
        content,filename=im.Data.call_args.args
        self.assertEqual(content,raw);self.assertTrue(filename.endswith('.webp'))
        self.assertNotIn('\\',filename);self.assertNotIn(':',filename)
        im.Scale.assert_called_once_with('image-data',1080,1080)
        im.cache.get.assert_called_once_with('scaled-picture',render=True)
        cg.reset();self.assertIsNone(cg.STATE['picture']);self.assertIsNone(cg.image())

    def test_external_png_and_deferred_decoder_failure(self):
        path=Path(self.tmp.name)/'изображение.png';content=png(128,64);path.write_bytes(content)
        picture=Mock();picture.load.side_effect=ValueError('bad image at render time')
        im=SimpleNamespace(Data=Mock(return_value='image-data'),Scale=Mock(return_value=picture))
        store=SimpleNamespace(persistent=SimpleNamespace(dg_ses_cg_provider='wayward'),im=im,_ai_log_note=Mock())
        cg.install(store,sys.executable);cg.STATE['ready']=dict(path=str(path),width=128,height=64)
        self.assertIsNone(cg.image());self.assertIsNone(cg.STATE['ready']);self.assertIsNone(cg.STATE['picture'])
        self.assertIn('не отображена',cg.STATE['status']);self.assertIn('display-failed',store._ai_log_note.call_args.args[0])
        self.assertIsNone(cg.image());picture.load.assert_called_once()
        self.assertEqual(path.read_bytes(),content) # preserve original cache
        picture.load.side_effect=None
        cg.STATE['ready']=dict(path=str(path),width=128,height=64)
        self.assertIs(cg.image(),picture);im.Scale.assert_called_with('image-data',1920,960)

    def test_missing_and_oversize_file_do_not_enter_renderer(self):
        im=SimpleNamespace(Data=Mock(),Scale=Mock())
        cg.install(SimpleNamespace(persistent=SimpleNamespace(dg_ses_cg_provider='wayward'),im=im),sys.executable)
        cg.STATE['ready']=dict(path=str(Path(self.tmp.name)/'absent.png'),width=100,height=100)
        self.assertIsNone(cg.image());self.assertIsNone(cg.STATE['ready'])
        cg.STATE['ready']=dict(path='scene.png',width=100,height=100)
        with patch.object(cg,'MAX_IMAGE',5),patch('builtins.open',mock_open(read_data=b'123456')):
            self.assertIsNone(cg.image())
        im.Data.assert_not_called();im.Scale.assert_not_called()

    def test_budget_and_stale_result(self):
        st=SimpleNamespace(persistent=SimpleNamespace(dg_ses_cg_provider='wayward',dg_ses_cg_frequency='rare'),_ai_day_num=lambda:1,_ai_minute=lambda:500,_ai_bg='bg camp',_ai_scene_turns=1)
        ws={'world_seed':123};st._ai_run_data=lambda:SimpleNamespace(ai_world_state=ws,ai_full_history={})
        cg.install(st,sys.executable)
        gate=threading.Event()
        def invoke(*args):gate.wait(2);return dict(ok=True,path='unused',width=100,height=100)
        with patch.object(cg,'invoke',side_effect=invoke):
            cg.accept('A peaceful summer camp illustration',{'messages':[{'type':'event','text':'hello'}]},'x')
            self.assertEqual(ws['dg_cg_budget']['count'],1);self.assertFalse(cg.eligible());cg.reset();gate.set()
            for _ in range(100):
                if not cg.STATE['job']:break
                threading.Event().wait(.01)
            self.assertIsNone(cg.STATE['ready']);self.assertIsNone(cg.STATE['job'])

if __name__=='__main__':unittest.main()
