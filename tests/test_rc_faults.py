"""RC synthetic fault gates; no real endpoints, audio, microphone or actions."""
import ast,json,os,random,subprocess,sys,tempfile,types,typing,unittest
from pathlib import Path
from unittest.mock import Mock
from nova_studio_session import Recovery
ROOT=Path(__file__).resolve().parents[1]
class Faults(unittest.TestCase):
    def stream_method(self):
        tree=ast.parse((ROOT/'core/brain.py').read_text())
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='AIBrain')
        fn=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='stream_chat')
        class Timeout(Exception):pass
        class RequestException(Exception):pass
        class Retryable(Exception):pass
        failures=[]
        errors=types.SimpleNamespace(Timeout=Timeout,ConnectionError=RequestException,RequestException=RequestException)
        ns=dict(Optional=typing.Optional,AI_TEMPERATURE=.2,AI_TEMPERATURE_JITTER=0,random=random,is_on_cooldown=lambda _:False,
                mark_failure=lambda provider,reason,**kw:failures.append((provider,reason)),record_provider_failure=lambda _:None,mark_success=lambda _:None,record_provider_success=lambda _:None,
                requests=types.SimpleNamespace(exceptions=errors),RetryableHTTPError=Retryable,logging=Mock(),json=json,redact_secrets=lambda x,**kw:x,quota_ttl_from_body=lambda body:60 if 'quota' in body else None)
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'<rc-fixture>','exec'),ns)
        return ns['stream_chat'],failures,Timeout
    def test_explicit_offline_no_transport(self):
        method,failures,_=self.stream_method()
        post=Mock();brain=types.SimpleNamespace(active_providers=lambda:[],_post_provider=post)
        self.assertEqual(method(brain,[],provider_id='fixture'),'' );post.assert_not_called()
    def test_explicit_429_no_fallback_or_duplicate_request(self):
        method,failures,_=self.stream_method()
        response=Mock(ok=False,status_code=429,text='quota')
        post=Mock(return_value=response)
        brain=types.SimpleNamespace(active_providers=lambda:[{'id':'fixture','name':'fixture'},{'id':'other','name':'other'}],_post_provider=post)
        self.assertEqual(method(brain,[],provider_id='fixture',private_payload=True),'')
        post.assert_called_once();self.assertEqual(failures,[('fixture','quota')]);response.close.assert_called_once()
    def test_explicit_timeout_no_fallback_and_cancel_before_request(self):
        method,failures,Timeout=self.stream_method()
        post=Mock(side_effect=Timeout())
        brain=types.SimpleNamespace(active_providers=lambda:[{'id':'fixture','name':'fixture'},{'id':'other','name':'other'}],_post_provider=post)
        self.assertEqual(method(brain,[],provider_id='fixture'),'');post.assert_called_once()
        self.assertEqual(failures,[('fixture','conn')]);post.reset_mock()
        self.assertEqual(method(brain,[],provider_id='fixture',cancelled=lambda:True),'');post.assert_not_called()
    def fixture_wire(self,commands,folder):
        env={'PATH':'/usr/bin:/bin','HOME':os.environ.get('HOME','/tmp'),'NOVA_RC_SMOKE':'1','NOVA_RC_SMOKE_OUTPUT':str(folder),'NOVA_RC_STORAGE':str(folder/'store')}
        raw='\n'.join(json.dumps(x) for x in commands)+'\n'
        r=subprocess.run([sys.executable,'-B',str(ROOT/'nova_rc_smoke_worker.py')],cwd=ROOT,env=env,input=raw,text=True,capture_output=True,timeout=12,check=True)
        return [json.loads(x) for x in r.stdout.splitlines()]
    def test_runtime_fault_recovery_and_next_manual_request(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d).resolve()
            commands=[{'type':'dialogue_send','id':f's{i}','provider':'fixture','text':p} for i,p in enumerate(('fixture offline','fixture 429','fixture timeout','manual follow-up'))]
            events=self.fixture_wire(commands,folder)
            self.assertEqual([x['ok'] for x in events if x['type']=='stream_end'],[False,False,False,True])
            self.assertFalse([x for x in events if x['type']=='state'][-1]['busy'])
            self.assertEqual(sum(x['type']=='stream_start' for x in events),4)
            self.assertNotIn('fixture offline',(folder/'archive.json').read_text())
    def test_restart_metadata_only_no_automatic_replay(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d).resolve();Recovery(folder/'recovery.json').start('assistant')
            events=self.fixture_wire([{'type':'tasks_snapshot'}],folder)
            snapshot=next(x for x in events if x['type']=='tasks_snapshot')
            self.assertEqual(len(snapshot['recovery']['interrupted']),1)
            self.assertFalse(any(x['type'] in ('local_execute','stream_start') for x in events))
    def test_rc_config_and_storage_source_boundaries(self):
        self.assertIn('Path(__file__).resolve().with_name(".env")',(ROOT/'config.py').read_text())
        self.assertIn('NOVA_RC_STORAGE',(ROOT/'core/command_language.py').read_text())
        self.assertIn('NOVA_RC_STORAGE',(ROOT/'core/build_diagnostics.py').read_text())
        self.assertNotIn('com.nova_ai.assistant',(ROOT/'nova_studio.py').read_text())
        self.assertIn('ai.cardinal.nova.studio.rc3.20261226',(ROOT/'NOVA AI RC3.app/Contents/Info.plist').read_text())
        self.assertNotIn('control_settings.py',(ROOT/'nova_studio.py').read_text())

    def test_direct_entrypoints_refuse_unscoped_launch(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d).resolve()
            for script in ('main.py','nova_studio.py','nova_studio_runtime.py'):
                result=subprocess.run([sys.executable,'-B',str(ROOT/script)],cwd=folder,env={'PATH':'/usr/bin:/bin','HOME':os.environ.get('HOME','/tmp')},capture_output=True,timeout=5)
                self.assertEqual(result.returncode,2)
            self.assertEqual(list(folder.iterdir()),[])
    def test_webkit_content_security_and_smoke_guard(self):
        html=(ROOT/'nova_studio.html').read_text();host=(ROOT/'nova_studio.py').read_text()
        self.assertIn("connect-src 'none'",html);self.assertNotIn('fetch(',html);self.assertNotIn('XMLHttpRequest',html)
        self.assertIn('The QA window accepts only its known synthetic prompt.',host)
        self.assertIn('QA never dispatches mic, tools, file pickers, or external commands.',host)
