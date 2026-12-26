"""QA fixture only: actual Studio runtime with absolutely no real API, microphone, or actions."""
import os,sys,types,time,threading
from pathlib import Path

class Speaker:
    def __init__(self):self.phase='idle';self.generation=0
    def studio_status(self):return {'state':self.phase,'reason':''}
    def speak(self,text):
        self.generation+=1;token=self.generation;self.phase='speaking'
        def finish():
            if token==self.generation:self.phase='idle'
        threading.Timer(.35,finish).start()
    def stop(self):self.generation+=1;self.phase='idle'

class Brain:
    def __init__(self):
        self._providers=[{'id':'fixture','model':'Synthetic QA fixture','url':'http://invalid.local'}]
        self._last_provider=None;self._last_request_model=None;self._provider_success_seq=0
    def stream_chat(self,messages,provider_id=None,on_chunk=None,cancelled=lambda:False,**kw):
        raw=messages[-1]['content'];text=str(raw)
        if os.environ.get('NOVA_RC_SMOKE_WATCHDOG')=='1':
            if on_chunk:on_chunk('Синтетический частичный ответ. ')
            time.sleep(30)  # Deliberately ignores cancellation: tests host recovery only.
            return ''
        if 'fixture offline' in text or 'fixture 429' in text or 'fixture timeout' in text:return ''
        parts=['Синтетический ответ RC. ','API и микрофон не использовались.']
        if 'fixture slow' in text:parts=['Часть '+str(i)+' ' for i in range(40)]
        out=''
        for piece in parts:
            time.sleep(.10)
            if cancelled():return ''
            out+=piece
            if on_chunk:on_chunk(piece)
        self._last_provider='fixture';self._last_request_model='Synthetic QA fixture';self._provider_success_seq+=1
        return out

class Assistant:
    def __init__(self):
        from core.task_registry import TaskRegistry
        self.speaker=Speaker();self.router=types.SimpleNamespace(brain=Brain())
        self.runtime=types.SimpleNamespace(tasks=TaskRegistry(),has_pending_confirmation=lambda:False,language=types.SimpleNamespace(private=False))
    def speak(self,text):self.speaker.speak(text)
    def stop_speaking(self):self.speaker.stop()
    def handle(self,text):self.speak('Синтетическая локальная реплика RC.')

def main():
    if os.environ.get('NOVA_RC_SMOKE')!='1':return 2
    qa=Path(os.environ['NOVA_RC_SMOKE_OUTPUT']).resolve()
    # Do not import real config, main engine or provider libraries in QA.
    state=types.SimpleNamespace(silent=False)
    state.is_silent=lambda:state.silent;state.set_silent=lambda val:setattr(state,'silent',bool(val))
    voice=types.ModuleType('voice');voice.state=state
    fake_engine=types.ModuleType('main');fake_engine._handle_voice_preview=lambda assistant,text:(assistant.speak('Синтетическая озвучка. Звук не воспроизводится.') or True)
    api=types.ModuleType('core.ai_providers');api.redact_secrets=lambda text,**kw:text;api.cooldown_left=lambda _:0
    lang=types.ModuleType('core.command_language');lang.private_turn=lambda _:False
    sys.modules.update({'voice':voice,'main':fake_engine,'core.ai_providers':api,'core.command_language':lang})
    from nova_studio_archive import StudioArchive
    from nova_studio_preferences import Preferences
    from nova_studio_session import Recovery
    from nova_studio_setup import SetupState
    from nova_studio_runtime import run_studio_loop
    setup=SetupState(qa/'setup.json');setup.complete()
    run_studio_loop(Assistant(),StudioArchive(qa/'archive.json'),Recovery(qa/'recovery.json'),Preferences(qa/'prefs.json'),setup)
    return 0
if __name__=='__main__':sys.exit(main())
