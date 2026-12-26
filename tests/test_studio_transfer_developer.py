"""Private synthetic data only: explicit transfer and developer review."""
import json,os,pathlib,tempfile,threading,unittest,types,subprocess
from unittest.mock import Mock,patch
from nova_studio_transfer import TransferManager,encode_bundle,decode_bundle,write_exclusive,read_transfer_file,LIMIT
from nova_studio_archive import StudioArchive
from nova_studio_preferences import Preferences,DEFAULT
from core.memory import MemoryStore
from nova_studio_developer import project_directory,terminal_command,read_source,unchanged,build_request,run_review,DeveloperTask,ARGS
from core.task_registry import TaskRegistry,TrackedState
from nova_studio import validate

class TransferDeveloperTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.base=pathlib.Path(self.temp.name).resolve()
        self.prefs=Preferences(self.base/'prefs.json')
        self.archive=StudioArchive(self.base/'archive.json')
        self.archive.record('Synthetic question',['Synthetic reply'])
        self.store=MemoryStore(str(self.base/'memory.json'),semantic=Mock())
        self.rows=[{'fact':'Люблю кофе','category':'preference','source':'command','important':True},{'fact':'Other fact','category':'user_fact','source':'ai'},{'fact':'Hidden fact','category':'general','source':'command','protected':True}]
        self.store._write_unlocked(self.rows)
        self.transfer=TransferManager(self.prefs,self.archive,self.store)
    def test_opt_in_and_filtered_export_version(self):
        pre=self.transfer.prepare_export(['preferences']);data=decode_bundle(self.transfer.export(pre['token']))
        self.assertEqual(list(data),['preferences'])
        with self.assertRaises(ValueError):self.transfer.export(pre['token'])
        preview=self.transfer.prepare_export(['history','memory'])
        self.assertEqual(preview['excluded']['memory'],2)
        raw=self.transfer.export(preview['token']);groups=decode_bundle(raw)
        self.assertEqual(len(groups['history']),1);self.assertEqual(len(groups['memory']),1)
        self.assertIn('Люблю кофе',raw);self.assertNotIn('Hidden fact',raw);self.assertNotIn('Other fact',raw)
    def test_import_preview_no_changes_and_merge_backup(self):
        self.prefs.save(DEFAULT)
        existing=self.archive.sessions[0].copy()
        incoming={'preferences':{**DEFAULT,'style':'expert'},'history':[{'id':existing['id'],'at':123,'messages':[{'role':'user','text':'Different question'}]}],
                  'memory':[{'fact':'Люблю кофе','category':'preference','important':False},{'fact':'Новый факт','category':'user_fact','important':False}]}
        ticket=self.transfer.prepare_import(encode_bundle(incoming))
        self.assertEqual(len(self.archive.sessions),1);self.assertEqual(json.loads(pathlib.Path(self.store.path).read_text()),self.rows)
        result=self.transfer.commit(ticket['token'],['preferences','history','memory'])
        self.assertIn('Добавлено диалогов: 1',result['history']);self.assertEqual(self.archive.sessions[0],existing)
        self.assertEqual(len(self.archive.sessions),2);self.assertNotEqual(self.archive.sessions[0]['id'],self.archive.sessions[1]['id'])
        saved=json.loads(pathlib.Path(self.store.path).read_text());self.assertEqual(saved[:3],self.rows);self.assertEqual(saved[3]['fact'],'Новый факт')
        self.store._semantic.add_text.assert_not_called()
        self.assertEqual(self.prefs.value['style'],'expert')
        self.assertEqual(len(list((self.base/'studio_transfer_backups').glob('*.json'))),3)
        with self.assertRaises(ValueError):self.transfer.commit(ticket['token'],['memory'])
    def test_strict_schema_rejects_unknown_and_duplicate_keys(self):
        bad=[b'{"format":"nova.studio.transfer","version":2,"groups":{"preferences":{}}}',b'{"format":"nova.studio.transfer","version":1,"groups":{"keys":[]}}',b'{"format":"nova.studio.transfer","version":1,"groups":{"memory":[{"fact":"Hidden","category":"general","important":false,"protected":true}]}}',b'{"format":"nova.studio.transfer","version":1,"version":1,"groups":{"history":[]}}']
        for raw in bad:
            with self.assertRaises(ValueError):self.transfer.prepare_import(raw)
        with self.assertRaises(ValueError):decode_bundle(b'x'*(LIMIT+1))
    def test_history_capacity_preserves_all_existing(self):
        self.archive.sessions=[{'id':f'{i:032x}','at':i,'messages':[{'role':'user','text':'Synthetic dialog '+str(i)}]} for i in range(30)]
        original=list(self.archive.sessions);self.archive._save()
        incoming={'history':[{'id':'f'*32,'at':999,'messages':[{'role':'user','text':'New dialog'}]}]}
        t=self.transfer.prepare_import(encode_bundle(incoming));self.transfer.commit(t['token'],['history'])
        self.assertEqual(self.archive.sessions,original)
    def test_exclusive_save_and_no_follow(self):
        p=self.base/'transfer.json';raw=encode_bundle({'preferences':DEFAULT});write_exclusive(p,raw)
        self.assertEqual(read_transfer_file(p),raw);self.assertEqual(os.stat(p).st_mode&0o777,0o600)
        with self.assertRaises(FileExistsError):write_exclusive(p,b'overwrite')
        self.assertEqual(p.read_bytes(),raw)
        link=self.base/'link.json';link.symlink_to(p)
        with self.assertRaises(OSError):read_transfer_file(link)
    def test_developer_single_source_no_hidden_files_and_quote(self):
        project=self.base/"project ' test";project.mkdir();f=project/'sample.py';f.write_text('print("synthetic")')
        source=read_source(project,f);self.assertTrue(unchanged(source));self.assertIn('synthetic',source['text'])
        self.assertIn(' --permission-mode default',terminal_command(project))
        self.assertIn("cd -- ",terminal_command(project));self.assertNotIn('print(',terminal_command(project))
        f.write_text('changed');self.assertFalse(unchanged(source))
        hidden=project/'.env';hidden.write_text('dummy fixture')
        with self.assertRaises(ValueError):read_source(project,hidden)
        outside=self.base/'outside.py';outside.write_text('x=1')
        with self.assertRaises(ValueError):read_source(project,outside)
    def test_review_request_bounded_no_secret_and_missing_auth_no_launch(self):
        self.assertIn(b'"source_filename": "sample.py"',build_request('Review syntax',{'name':'sample.py','text':'x = 1'}))
        with self.assertRaises(ValueError):build_request('Review',{'name':'sample.py','text':'token = "TEST_PLACEHOLDER_NOT_A_SECRET"'})
        factory=Mock()
        ok,text=run_review('Review',{'name':'sample.py','text':'x=1'},threading.Event(),factory=factory,credential='')
        self.assertFalse(ok);self.assertIn('OAuth',text);factory.assert_not_called()
        self.assertIn('--bare',ARGS);self.assertEqual(ARGS[ARGS.index('--tools')+1],'');self.assertIn('--no-session-persistence',ARGS);self.assertNotIn('--dangerously-skip-permissions',ARGS)
    def test_task_registry_review_mock_cancel(self):
        runtime=types.SimpleNamespace(tasks=TaskRegistry(),has_pending_confirmation=lambda:False)
        task=DeveloperTask(runtime);runner=Mock(return_value=(True,'Synthetic review'))
        ok,text=task.run('a'*32,'Review',{'name':'sample.py','text':'x=1'},runner=runner)
        self.assertTrue(ok);self.assertEqual(runtime.tasks.recent(1)[0].state,TrackedState.COMPLETED)
        task.cancel('b'*32)
        def fake(prompt,source,cancel):self.assertTrue(cancel.is_set());return False,'Cancelled'
        self.assertFalse(task.run('b'*32,'Review',{},runner=fake)[0]);self.assertEqual(runtime.tasks.recent(1)[0].state,TrackedState.CANCELLED)
    def test_bridge_never_accepts_paths_or_internal_content(self):
        self.assertEqual(validate({'type':'transfer_export_prepare','groups':['history'],'path':'/private'}),{'type':'transfer_export_prepare','groups':['history']})
        self.assertIsNone(validate({'type':'transfer_export_prepare','groups':['keys']}))
        self.assertIsNone(validate({'type':'transfer_import_prepare','raw':'secret'}))
        self.assertIsNone(validate({'type':'developer_run','source':'secret'}))
        self.assertEqual(validate({'type':'developer_prepare','prompt':'Review syntax','source':'outside'}),{'type':'developer_prepare','prompt':'Review syntax'})

    def test_isolated_review_transport_fake_process_no_network(self):
        import sys
        calls=[]
        def factory(argv,**kw):
            calls.append((argv,kw['cwd'],set(kw['env'])))
            self.assertEqual(kw['env']['HOME'],kw['cwd'])
            self.assertEqual(kw['env']['ANTHROPIC_API_KEY'],'synthetic-only-test')
            # Substitute a local, completely synthetic process at the boundary.
            return subprocess.Popen([sys.executable,'-I','-c','import sys; sys.stdin.buffer.read(); print("Synthetic review")'],**kw)
        ok,text=run_review('Review',{'name':'sample.py','text':'x=1'},threading.Event(),factory=factory,credential='synthetic-only-test')
        self.assertTrue(ok);self.assertEqual(text,'Synthetic review')
        argv,cwd,envkeys=calls[0]
        self.assertIn('--bare',argv);self.assertEqual(argv[argv.index('--tools')+1],'')
        self.assertEqual(argv[argv.index('--max-budget-usd')+1],'0.10')
        self.assertNotIn(str(self.base),cwd);self.assertNotIn('ANTHROPIC_AUTH_TOKEN',envkeys)
    def test_cancel_before_review_no_process(self):
        event=threading.Event();event.set();factory=Mock()
        ok,text=run_review('Review',{'name':'sample.py','text':'x=1'},event,factory=factory,credential='synthetic-only-test')
        self.assertFalse(ok);self.assertIn('до запуска',text);factory.assert_not_called()

    def test_explicit_category_preserved_on_merge(self):
        incoming={'memory':[{'fact':'Люблю кофе','category':'project','important':False}]}
        p=self.transfer.prepare_import(encode_bundle(incoming))
        self.transfer.commit(p['token'],['memory'])
        saved=json.loads(pathlib.Path(self.store.path).read_text())
        self.assertEqual(saved[:3],self.rows);self.assertEqual(saved[3]['category'],'project')
    def test_cancel_running_isolated_fake_process(self):
        import sys,time
        event=threading.Event();created=[]
        def factory(argv,**kw):
            proc=subprocess.Popen([sys.executable,'-I','-c','import time; time.sleep(20)'],**kw)
            created.append(proc);threading.Timer(.25,event.set).start();return proc
        ok,text=run_review('Review',{'name':'sample.py','text':'x=1'},event,factory=factory,credential='synthetic-only-test')
        self.assertFalse(ok);self.assertIn('остановлено',text);self.assertIsNotNone(created[0].poll())
