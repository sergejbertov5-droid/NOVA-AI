"""Private JSON-line wire from chat to core, using isolated deterministic stubs."""
import io,json,sys,types,unittest
from unittest.mock import patch
import nova_studio_runtime as runtime

class RuntimeWireTests(unittest.TestCase):
    def run_wire(self,commands,fail=False):
        result=io.StringIO()
        state=types.SimpleNamespace(silent=False)
        state.is_silent=lambda:state.silent
        state.set_silent=lambda value:setattr(state,"silent",value)
        voice=types.ModuleType("voice");voice.state=state
        engine=types.ModuleType("main")
        engine._handle_voice_preview=lambda assistant,text:False
        class Assistant:
            def speak(self,text):pass
            def handle(self,text):
                if fail: raise RuntimeError("no provider")
                self.speak("Ответ: "+text)
        with patch.dict(sys.modules,{"voice":voice,"main":engine}), patch.object(runtime,"_wire",result), patch.object(sys,"stdin",io.StringIO("\n".join(json.dumps(c,ensure_ascii=False) for c in commands))):
            runtime.run_studio_loop(Assistant())
        return [json.loads(x) for x in result.getvalue().splitlines()]

    def test_text_to_core_and_reply(self):
        events=self.run_wire([{"type":"send","text":"Который час?"}])
        self.assertEqual(events[0]["ready"],True)
        self.assertEqual(events[1],{"type":"message","role":"user","text":"Который час?"})
        self.assertTrue(events[2]["busy"])
        self.assertEqual(events[3],{"type":"message","role":"nova_ai","text":"Ответ: Который час?"})
        self.assertFalse(events[-1]["busy"])

    def test_core_error_resets_busy(self):
        events=self.run_wire([{"type":"send","text":"Проверка"}],fail=True)
        self.assertTrue(any(e["type"]=="error" for e in events))
        self.assertFalse(events[-1]["busy"])

    def test_mute_and_invalid_commands(self):
        events=self.run_wire([{"type":"mute","muted":True},{"type":"shell","text":"never"},{"type":"send","text":" "},{"type":"send","text":"x"*4001}])
        self.assertTrue(any(e.get("muted")==True for e in events))
        self.assertFalse(any(e["type"]=="message" for e in events))

if __name__=="__main__":
    unittest.main()
