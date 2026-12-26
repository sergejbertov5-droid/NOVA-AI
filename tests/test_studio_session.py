import json,tempfile,unittest, threading
from pathlib import Path
from unittest.mock import Mock
from nova_studio_session import VoiceTurn,Recovery
from nova_studio_attachments import load_selected,ask_attachment
from nova_studio import validate

class SessionTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
    def test_scoped_stop_prevents_late_speech_and_explicit_replay(self):
        speaker=Mock();speaker.studio_status.return_value={'state':'idle'}
        assistant=Mock(speaker=speaker);original=Mock()
        voice=VoiceTurn(assistant,original,lambda:False)
        first=voice.begin();self.assertTrue(voice.stop(first))
        voice.offer('Late answer')
        original.assert_not_called();self.assertTrue(voice.snapshot()['can_resume'])
        self.assertTrue(voice.replay(first));speaker.speak.assert_called_once_with('Late answer')
        second=voice.begin();self.assertFalse(voice.stop(first))
        voice.offer('New response');original.assert_called_once_with('New response')
        self.assertFalse(voice.replay(first))
    def test_private_never_replay(self):
        assistant=Mock();assistant.speaker.studio_status.return_value={'state':'idle'}
        original=Mock();voice=VoiceTurn(assistant,original,lambda:False)
        token=voice.begin(True);voice.stop(token);voice.offer('protected',private=True)
        self.assertFalse(voice.replay(token));self.assertFalse(voice.snapshot()['can_resume'])
    def test_recovery_after_restart_only_metadata(self):
        p=self.base/'recovery.json'
        a=Recovery(p);a.start('assistant')
        raw=json.loads(p.read_text());self.assertEqual(set(raw['current']),{'id','kind','at'})
        b=Recovery(p);self.assertEqual(1,len(b.snapshot()['interrupted']))
        self.assertIsNone(json.loads(p.read_text())['current'])
        b.start('dialogue');b.finish();self.assertEqual(1,len(Recovery(p).snapshot()['interrupted']))
    def test_recovery_corrupt_file_unchanged(self):
        p=self.base/'recovery.json';p.write_text('broken')
        x=Recovery(p);x.start('assistant');self.assertFalse(x.available);self.assertEqual(p.read_text(),'broken')
    def test_attachment_regular_selected_text_and_limits(self):
        f=self.base/'data.txt';f.write_text('sample')
        self.assertEqual(load_selected(f)['text'],'sample')
        s=self.base/'another.txt';s.symlink_to(f)
        with self.assertRaises(OSError):load_selected(s)
        f.write_text('x'*65537)
        with self.assertRaises(ValueError):load_selected(f)
        for ext in ('.pdf','.png'):
            malformed=self.base/('fake'+ext);malformed.write_bytes(b'Not media')
            with self.assertRaises(ValueError):load_selected(malformed)
    def test_attachment_provider_fixed_and_no_history(self):
        brain=Mock();brain.stream_chat.return_value='done'
        self.assertEqual(ask_attachment(brain,'Question','sample','test',lambda _:None,lambda:False),('done',True))
        args,kw=brain.stream_chat.call_args
        self.assertEqual(kw['provider_id'],'test');self.assertEqual(len(args[0]),2)
        brain.reset_mock();self.assertFalse(ask_attachment(brain,'Question','sample','',lambda _:None,lambda:False)[1]);brain.stream_chat.assert_not_called()
    def test_native_wire_rejects_file_path_and_missing_provider(self):
        payload={'type':'attachment_submit','id':'request-1','token':'a'*32,'provider':'test','text':'Question','path':'/private/do-not-read'}
        self.assertNotIn('path',validate(payload))
        self.assertIsNone(validate({**payload,'provider':''}))
        self.assertIsNone(validate({'type':'attachment_send','content':'untrusted'}))
        self.assertEqual(validate({'type':'stop_speech','id':'b'*32})['id'],'b'*32)

    def test_wire_immediate_stop_while_assistant_busy(self):
        import io,sys,types,queue,time
        from unittest.mock import patch
        import nova_studio_runtime as wire
        events=io.StringIO();commands=queue.Queue();entered=threading.Event();release=threading.Event();stopped=threading.Event()
        class Source:
            def __iter__(self):
                while True:
                    item=commands.get(timeout=5)
                    if item is None:return
                    yield json.dumps(item)
        class Assistant:
            def __init__(self):
                self.speaker=Mock();self.speaker.studio_status.return_value={'state':'idle'}
                self.calls=[];self.stop_count=0
            def stop_speaking(self):
                self.stop_count+=1
                if self.stop_count>1:stopped.set()
            def speak(self,text):self.calls.append(text)
            def handle(self,text):
                entered.set()
                if not release.wait(5):raise RuntimeError('Test timeout')
                self.speak('Late answer')
        assistant=Assistant()
        voice=types.ModuleType('voice');voice.state=types.SimpleNamespace(is_silent=lambda:False)
        engine=types.ModuleType('main');engine._handle_voice_preview=lambda *_:False
        commands.put({'type':'send','text':'Question'})
        with patch.dict(sys.modules,{'voice':voice,'main':engine}),patch.object(wire,'_wire',events),patch.object(sys,'stdin',Source()):
            thread=threading.Thread(target=wire.run_studio_loop,args=(assistant,));thread.start()
            self.assertTrue(entered.wait(2))
            payload=[json.loads(line) for line in events.getvalue().splitlines()]
            scope=next(x['id'] for x in payload if x['type']=='playback')
            commands.put({'type':'stop_speech','id':scope})
            self.assertTrue(stopped.wait(2),'stop must execute while handler blocked')
            release.set();commands.put(None);thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(assistant.calls,[])
        self.assertTrue(any(x.get('text')=='Late answer' for x in [json.loads(line) for line in events.getvalue().splitlines()]))

    def test_interrupted_stream_preserves_metadata_and_resume_failure(self):
        p=self.base/'recovery.json';r=Recovery(p)
        r.start('dialogue');r.finish(interrupted=True)
        self.assertEqual(len(r.snapshot()['interrupted']),1)
        self.assertEqual(len(Recovery(p).snapshot()['interrupted']),1)
        assistant=Mock();assistant.speaker.speak.side_effect=RuntimeError()
        assistant.speaker.studio_status.return_value={'state':'idle'}
        v=VoiceTurn(assistant,Mock(),lambda:False);token=v.begin()
        v.offer('First response');v.stop(token);v.offer('Another response')
        self.assertFalse(v.replay(token))
        self.assertTrue(v.snapshot()['can_resume'])
        assistant.speaker.speak.assert_called_once_with('First response')
