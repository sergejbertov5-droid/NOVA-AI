"""Text-stream protocol tests with mocked provider transport and real code, no APIs."""
import ast, io, json, random, sys, tempfile, types, unittest
from pathlib import Path
from unittest.mock import patch
from nova_studio_dialogue import Dialogue
from nova_studio import validate
from nova_studio_archive import StudioArchive
import nova_studio_runtime as wire

class TransportTests(unittest.TestCase):
    def setUp(self):
        # Compile only the existing stream method, without loading config or credentials.
        source=Path(__file__).resolve().parents[1]/'core'/'brain.py';tree=ast.parse(source.read_text())
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='AIBrain')
        fn=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='stream_chat')
        import typing
        class Timeout(Exception):pass
        class RequestException(Exception):pass
        errors=types.SimpleNamespace(Timeout=Timeout,ConnectionError=RequestException,RequestException=RequestException)
        from logging import getLogger
        ns=dict(Optional=typing.Optional,AI_TEMPERATURE=.2,AI_TEMPERATURE_JITTER=0,random=random,is_on_cooldown=lambda _:False,
                mark_failure=lambda *_a,**_k:None,record_provider_failure=lambda _:None,mark_success=lambda _:None,record_provider_success=lambda _:None,
                requests=types.SimpleNamespace(exceptions=errors),RetryableHTTPError=type('RetryableHTTPError',(Exception,),{}),logging=getLogger('mock'),json=json,redact_secrets=lambda x,**_k:x,quota_ttl_from_body=lambda _:None)
        exec(compile(ast.Module(body=[fn],type_ignores=[]),str(source),'exec'),ns)
        self.method=ns['stream_chat'];self.Timeout=Timeout
    def test_private_guard_uses_one_shot_transport(self):
        calls=[]
        class Redirect:
            ok=True
            status_code=307
            text=""
            def close(self):calls.append("closed")
        def original(self,provider,*args,**kwargs):
            calls.append(provider["id"])
            self.test.assertTrue(kwargs["private_payload"])
            return Redirect()
        def decorated(*args,**kwargs):
            raise AssertionError("retry wrapper invoked")
        decorated.__wrapped__=original
        brain=types.SimpleNamespace(test=self,active_providers=lambda:[{"id":"gemini","name":"Gemini"},{"id":"other","name":"Other"}],_post_provider=decorated)
        result=self.method(brain,[],provider_id="gemini",private_payload=True,provider_guard=lambda p:p["id"]=="gemini")
        self.assertEqual(result,"")
        self.assertEqual(calls,["gemini","closed"])
    def test_fallback_only_before_output_and_report_model(self):
        seen=[];chunks=[]
        class Response:
            ok=True;closed=False
            def iter_lines(self):
                yield b'data: {"model":"actual-b","choices":[{"delta":{"reasoning":"hidden"}}]}'
                yield b'data: {"model":"actual-b","choices":[{"delta":{"content":"hello "}}]}'
                yield b'data: {"choices":[{"delta":{"content":"world"}}]}'
                yield b'data: [DONE]'
            def close(self):self.closed=True
        res=Response();test=self
        def post(p,*_a,**_kw):
            seen.append(p['id']);test.assertFalse(_kw.get('json_mode'))
            if p['id']=='a':raise test.Timeout()
            return res
        b=types.SimpleNamespace(active_providers=lambda:[{'id':'a','name':'A','model':'a'},{'id':'b','name':'B','model':'auto'}],_post_provider=post,_provider_success_seq=0)
        self.assertEqual(self.method(b,[],on_chunk=chunks.append),'hello world');self.assertEqual(chunks,['hello ','world']);self.assertEqual(seen,['a','b']);self.assertEqual(b._last_reported_model,'actual-b');self.assertEqual(b._last_request_route,('a','b'));self.assertTrue(res.closed)
        seen.clear();self.assertEqual(self.method(b,[],provider_id='b'),'hello world');self.assertEqual(seen,['b'])
    def test_partial_never_mixed_and_cancel_closes(self):
        attempted=[];pieces=[]
        class Response:
            ok=True;closed=False
            def iter_lines(self):
                yield b'data: {"choices":[{"delta":{"content":"part"}}]}'
                raise RuntimeError('stream broke')
            def close(self):self.closed=True
        res=Response()
        def post(p,*_a,**_k):attempted.append(p['id']);return res
        b=types.SimpleNamespace(active_providers=lambda:[{'id':'a','name':'A','model':'a'},{'id':'b','name':'B','model':'b'}],_post_provider=post,_provider_success_seq=0)
        self.assertEqual(self.method(b,[],on_chunk=pieces.append),'');self.assertEqual(pieces,['part']);self.assertEqual(attempted,['a']);self.assertTrue(res.closed)
        attempted.clear();pieces.clear();res.closed=False
        self.assertEqual(self.method(b,[],on_chunk=pieces.append,cancelled=lambda:bool(pieces)),'');self.assertEqual(attempted,['a']);self.assertTrue(res.closed)

class DialogueTests(unittest.TestCase):
    def test_validate_only_known_text_fields(self):
        self.assertEqual(validate({'type':'dialogue_send','id':'s-1','text':'Hi','provider':'groq','shell':'ignored'}),{'type':'dialogue_send','id':'s-1','text':'Hi','provider':'groq'})
        self.assertIsNone(validate({'type':'dialogue_retry','id':'s-1','provider':'../evil'}))
        self.assertEqual(validate({'type':'dialogue_stop','id':'s-1'}),{'type':'dialogue_stop','id':'s-1'})
    def test_dialogue_repeat_reuses_question_and_no_tools(self):
        calls=[];d=Dialogue();b=types.SimpleNamespace(_last_provider='a')
        def stream(m,**kw):calls.append((list(m),kw['provider_id']));b._last_provider=kw['provider_id'] or 'a';kw['on_chunk']('Hi');return 'Hi'
        b.stream_chat=stream
        pieces=[];self.assertTrue(d.ask(b,'Hello','a',pieces.append)[1]);self.assertEqual(pieces,['Hi'])
        self.assertFalse(d.ask(b,'','a',pieces.append,repeat=True)[1])
        self.assertTrue(d.ask(b,'','b',pieces.append,repeat=True)[1]);self.assertEqual(calls[0][0],calls[1][0]);self.assertEqual(len(d.turns),2)
        self.assertFalse(d.ask(b,'Hello','a',pieces.append,cancelled=lambda:True)[1]);self.assertEqual(len(calls),2)
    def test_runtime_direct_mode_does_not_execute_agent(self):
        result=io.StringIO();state=types.SimpleNamespace(is_silent=lambda:True);v=types.ModuleType('voice');v.state=state;e=types.ModuleType('main')
        lang=types.ModuleType('core.command_language');lang.private_turn=lambda text:'secret' in text
        api=types.ModuleType('core.ai_providers');api.redact_secrets=lambda t:t;api.cooldown_left=lambda _:0
        brain=types.SimpleNamespace(_providers=[{'id':'a'},{'id':'b'}],_last_provider=None,_provider_success_seq=0,_last_request_model='test')
        def stream(m,**kw):
            if kw['cancelled']():return ''
            kw['on_chunk']('one');kw['on_chunk']('two');brain._last_provider=kw['provider_id'] or 'a';brain._provider_success_seq+=1;return 'onetwo'
        brain.stream_chat=stream
        assistant=types.SimpleNamespace(router=types.SimpleNamespace(brain=brain),runtime=types.SimpleNamespace(has_pending_confirmation=lambda:False,language=types.SimpleNamespace(private=False)),speak=lambda t:None,handle=lambda _:self.fail('direct chat executed agent'))
        inputs=[{'type':'dialogue_send','id':'s1','provider':'a','text':'hello'},{'type':'dialogue_retry','id':'s2','provider':'b'},{'type':'dialogue_send','id':'s1','provider':'a','text':'must not repeat'},{'type':'dialogue_send','id':'s3','provider':'a','text':'secret'}]
        with tempfile.TemporaryDirectory() as d:
            book=StudioArchive(Path(d).resolve()/'archive.json')
            with patch.dict(sys.modules,{'voice':v,'main':e,'core.command_language':lang,'core.ai_providers':api}),patch.object(wire,'_wire',result),patch.object(sys,'stdin',io.StringIO('\n'.join(json.dumps(x) for x in inputs))):wire.run_studio_loop(assistant,book)
            self.assertNotIn('secret',book.path.read_text());self.assertNotIn('must not repeat',book.path.read_text())
        events=[json.loads(i) for i in result.getvalue().splitlines()]
        self.assertEqual([x['text'] for x in events if x['type']=='stream_delta'],['one','two','one','two']);self.assertEqual(sum(x['type']=='stream_end' and x['ok'] for x in events),2)
        self.assertTrue(any(x['type']=='error' for x in events))
if __name__=='__main__':unittest.main()
