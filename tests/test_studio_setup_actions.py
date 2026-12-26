"""No actual Launch Services, configuration secrets, microphone or network."""
import ast,json,pathlib,tempfile,types,unittest
from unittest.mock import Mock,patch
from core.task_registry import TaskRegistry,TrackedState
from nova_studio_actions import NativePlan,ActionTracker
from nova_studio_setup import SetupState,model_test
from nova_studio import validate

class SetupActionsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=pathlib.Path(self.temp.name)
    def test_native_preview_requires_confirmation_and_one_shot(self):
        w=Mock();w.open_app.return_value=True;p=NativePlan('work')
        self.assertEqual(len(p.preview()['steps']),3)
        self.assertIsNone(p.execute(p.token,0,w));w.open_app.assert_not_called()
        self.assertFalse(p.approve('incorrect'))
        self.assertTrue(p.approve(p.token));self.assertFalse(p.approve(p.token))
        self.assertTrue(p.execute(p.token,0,w));self.assertIsNone(p.execute(p.token,0,w))
        self.assertIsNone(p.execute(p.token,2,w));self.assertEqual(w.open_app.call_count,1)
        self.assertTrue(p.execute(p.token,1,w));self.assertTrue(p.execute(p.token,2,w));self.assertEqual(w.open_app.call_count,3)
    def test_selected_file_not_read_and_replacement_rejected(self):
        f=self.base/'test.pdf';f.write_bytes(b'dummy');p=NativePlan('document',f);w=Mock()
        self.assertIn('test.pdf',p.preview()['steps'][0]);self.assertTrue(p.approve(p.token))
        f.unlink();f.write_bytes(b'substitute')
        self.assertFalse(p.execute(p.token,0,w));w.open_document.assert_not_called()
        s=self.base/'test.txt';s.symlink_to(f)
        with self.assertRaises(ValueError):NativePlan('document',s)
        with self.assertRaises(ValueError):NativePlan('document',self.base)
    def test_task_registry_tracks_waiting_progress_failure(self):
        runtime=types.SimpleNamespace(tasks=TaskRegistry(),has_pending_confirmation=lambda:False,_active_plan=None)
        tracker=ActionTracker(runtime);token='a'*32
        self.assertTrue(tracker.start('work',token))
        self.assertEqual(runtime.tasks.current().state,TrackedState.WAITING)
        self.assertFalse(tracker.confirm('b'*32));self.assertTrue(tracker.confirm(token))
        self.assertEqual(tracker.result(token,0,True),1);self.assertEqual(runtime.tasks.current().counts()['done'],1)
        self.assertIsNone(tracker.result(token,0,True))
        self.assertEqual(tracker.result(token,1,False),'failed')
        self.assertEqual(runtime.tasks.recent(1)[0].state,TrackedState.FAILED)
        self.assertIsNone(tracker.result(token,2,True))
    def test_expiry_and_existing_confirmation(self):
        now=[0.0]
        r=types.SimpleNamespace(tasks=TaskRegistry(),has_pending_confirmation=lambda:True,_active_plan=None)
        t=ActionTracker(r,now=lambda:now[0])
        self.assertFalse(t.start('work','a'*32))
        r.has_pending_confirmation=lambda:False
        self.assertTrue(t.start('work','a'*32));now[0]=121
        self.assertFalse(t.confirm('a'*32));self.assertTrue(t.expire())
        self.assertEqual(r.tasks.recent(1)[0].state,TrackedState.CANCELLED)
    def test_setup_completion_only_boolean_and_synthetic_model_test(self):
        p=self.base/'setup.json';setup=SetupState(p)
        self.assertFalse(setup.completed);self.assertTrue(setup.complete());self.assertEqual(json.loads(p.read_text()),{'completed':True})
        self.assertTrue(SetupState(p).completed)
        brain=Mock();brain.stream_chat.return_value='Synthetic reply';brain._last_provider='test'
        self.assertTrue(model_test(brain,'test'));args,kw=brain.stream_chat.call_args
        self.assertTrue(kw['private_payload']);self.assertEqual(kw['provider_id'],'test');self.assertEqual(len(args[0]),2)
    def test_bridge_never_accepts_arbitrary_path_or_internal_execution(self):
        self.assertEqual(validate({'type':'local_prepare','scenario':'project','path':'/private'}) , {'type':'local_prepare','scenario':'project'})
        self.assertIsNone(validate({'type':'local_prepare','scenario':'shell'}))
        self.assertIsNone(validate({'type':'local_execute','token':'a'*32,'index':0}))
        self.assertIsNone(validate({'type':'local_confirm','token':'bad'}))
        self.assertEqual(validate({'type':'setup_model_test','provider':'test','id':'test1'}),{'type':'setup_model_test','provider':'test','id':'test1'})
    def test_studio_start_calls_only_local_bootstrap(self):
        # Compile exact Studio function without importing actual main/config.
        src=pathlib.Path(__file__).resolve().parents[1]/'main.py';tree=ast.parse(src.read_text())
        fn=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=='studio_main')
        calls={}
        for name in ('setup_logging','_claim_single_instance','_shutdown_everything','setup_signal_handlers','init_task_monitor','_bootstrap_tts','Assistant','run_text_loop','atexit','LIFECYCLE'):
            calls[name]=Mock()
        calls['_claim_single_instance'].return_value=True
        ns=dict(calls);exec(compile(ast.Module(body=[fn],type_ignores=[]),str(src),'exec'),ns)
        self.assertEqual(ns['studio_main'](),0)
        calls['run_text_loop'].assert_called_once_with(calls['Assistant'].return_value)
        calls['_bootstrap_tts'].assert_called_once()
        self.assertNotIn('ensure_connectivity',ast.unparse(fn));self.assertNotIn('_run_health_checks_safely',ast.unparse(fn))
    def test_provider_config_resolver_never_probes_when_disabled(self):
        src=pathlib.Path(__file__).resolve().parents[1]/'core'/'ai_providers.py';tree=ast.parse(src.read_text())
        resolve=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=='_resolve')
        import typing
        socket=Mock();socket.create_connection.side_effect=AssertionError('network')
        ollama=Mock(side_effect=AssertionError('network'))
        ns={'List':typing.List,'Dict':typing.Dict,'is_circuit_open':lambda _:False,'PROVIDERS':{'freellm':{'key_env':'MOCK'},'ollama':{'model':'mock'},'gemini':{'key_env':'MOCK','model':'mock'}},'socket':socket,'ollama_up':ollama,'_get':lambda env,k,d='':env.get(k,d),'logging':Mock()}
        exec(compile(ast.Module(body=[resolve],type_ignores=[]),str(src),'exec'),ns)
        result=ns['_resolve'](['freellm','ollama','gemini'],{'MOCK':'synthetic'},check_local=False)
        self.assertEqual(len(result),3);socket.create_connection.assert_not_called();ollama.assert_not_called()

    def test_worker_local_plan_and_model_test_deduplicated(self):
        import io,sys
        import nova_studio_runtime as wire
        r=types.SimpleNamespace(tasks=TaskRegistry(),has_pending_confirmation=lambda:False,_active_plan=None)
        brain=Mock();brain._providers=[{'id':'test','model':'Synthetic'}];brain._last_provider='test';brain.stream_chat.return_value='Synthetic reply'
        assistant=types.SimpleNamespace(runtime=r,router=types.SimpleNamespace(brain=brain),speak=lambda _:None)
        state=types.SimpleNamespace(is_silent=lambda:True);v=types.ModuleType('voice');v.state=state;e=types.ModuleType('main')
        token='c'*32
        commands=[{'type':'local_register','scenario':'work','token':token},{'type':'local_confirm','token':token}]
        commands += [{'type':'local_result','token':token,'index':i,'accepted':True} for i in range(3)]
        commands += [{'type':'setup_model_test','provider':'test','id':'request1'}]*2
        output=io.StringIO()
        with patch.dict(sys.modules,{'voice':v,'main':e}),patch.object(wire,'_wire',output),patch.object(sys,'stdin',io.StringIO('\n'.join(json.dumps(x) for x in commands))):
            wire.run_studio_loop(assistant)
        events=[json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([x['index'] for x in events if x['type']=='local_execute'],[0,1,2])
        self.assertEqual(r.tasks.recent(1)[0].counts()['done'],3)
        brain.stream_chat.assert_called_once()
        self.assertEqual(sum(x.get('ok') is True for x in events if x['type']=='setup_model_result'),1)
