import io, json, os, sys, tempfile, types, unittest
from pathlib import Path
from unittest.mock import patch
from nova_studio_archive import StudioArchive
from nova_studio import validate
from nova_studio_runtime import _model_status, run_studio_loop
import nova_studio_runtime as wire
from nova_studio_speech import buffer_level

class ArchiveTests(unittest.TestCase):
    def test_persistence_search_and_separate_sessions(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d).resolve()/'archive.json'; book=StudioArchive(path)
            self.assertTrue(book.record('Как дела?',['Хорошо'])); first=book.current
            book.new(); self.assertTrue(book.record('Сфера',['Включена'])); second=book.current
            self.assertNotEqual(first,second); self.assertEqual(os.stat(path).st_mode&0o777,0o600)
            again=StudioArchive(path); self.assertEqual(again.list('хорошо')[0]['id'],first)
            self.assertEqual(again.open(second)[1]['text'],'Включена'); self.assertNotEqual(again.current,second)
    def test_unsafe_archive_does_not_replace(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d).resolve()/'archive.json';path.write_text('broken');path.chmod(0o644)
            book=StudioArchive(path);self.assertFalse(book.available);self.assertFalse(book.record('x',['y']));self.assertEqual(path.read_text(),'broken')
    def test_symlink_parent_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve(); real=root/'real';real.mkdir(mode=0o700); link=root/'link';link.symlink_to(real,target_is_directory=True)
            book=StudioArchive(link/'archive.json');self.assertFalse(book.available);self.assertFalse(book.record('x',['y']));self.assertFalse((real/'archive.json').exists())
    def test_archive_validation(self):
        self.assertEqual(validate({'type':'archive_list','query':'рельеф'}),{'type':'archive_list','query':'рельеф'})
        self.assertIsNone(validate({'type':'archive_open','id':'../../etc/passwd'}))
        self.assertIsNone(validate({'type':'archive_list','query':'x'*151}))
        self.assertEqual(validate({'type':'stop_speech','cmd':'ignored'}),{'type':'stop_speech'})
    def test_model_only_after_success(self):
        b=types.SimpleNamespace(_provider_success_seq=4,_last_provider='groq',_last_request_model='llama')
        assistant=types.SimpleNamespace(router=types.SimpleNamespace(brain=b))
        self.assertFalse(_model_status(assistant,4)['confirmed']);self.assertTrue(_model_status(assistant,3)['confirmed'])
    def test_meter_from_synthetic_pcm(self):
        class Channel:
            def as_tuple(self,n):return (.1,)*n
        class Buffer:
            def frameLength(self):return 10
            def stride(self):return 1
            def floatChannelData(self):return [Channel()]
        self.assertAlmostEqual(buffer_level(Buffer()),.5)
        self.assertIsNone(buffer_level(None))
    def test_private_dialogs_not_saved_and_speech_stops(self):
        with tempfile.TemporaryDirectory() as d:
            book=StudioArchive(Path(d).resolve()/'archive.json');out=io.StringIO(); state=types.SimpleNamespace(is_silent=lambda:True,stop_speaking=lambda:None)
            vm=types.ModuleType('voice');vm.state=state;engine=types.ModuleType('main');engine._handle_voice_preview=lambda *_:False
            lang=types.ModuleType('core.command_language');lang.private_turn=lambda text:'секрет' in text
            api=types.ModuleType('core.ai_providers');api.redact_secrets=lambda x:x.replace('token-demo','***')
            assistant=types.SimpleNamespace(runtime=types.SimpleNamespace(language=types.SimpleNamespace(private=False)),_private_turn=False,stopped=False,speak=lambda _:None)
            assistant.handle=lambda t:assistant.speak('Ответ '+t)
            assistant.stop_speaking=lambda:setattr(assistant,'stopped',True)
            inputs=[{'type':'send','text':'публичный token-demo'},{'type':'send','text':'секрет'},{'type':'stop_speech'}]
            with patch.dict(sys.modules,{'voice':vm,'main':engine,'core.command_language':lang,'core.ai_providers':api}),patch.object(wire,'_wire',out),patch.object(sys,'stdin',io.StringIO('\n'.join(json.dumps(x) for x in inputs))):
                run_studio_loop(assistant,book)
            self.assertEqual(len(book.sessions),1);self.assertTrue(assistant.stopped);self.assertEqual(len(book.sessions[0]['messages']),2)
            self.assertNotIn('секрет',book.path.read_text());self.assertNotIn('token-demo',book.path.read_text())
            self.assertTrue(any(x.get('type')=='playback' for x in map(json.loads,out.getvalue().splitlines())))
if __name__=='__main__':unittest.main()
