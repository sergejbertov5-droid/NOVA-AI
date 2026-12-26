"""Private Studio session metadata and explicit speech interrupts; no network."""
from pathlib import Path
import json
import math
import secrets
import threading
import time
from core.secure_write import secure_write_json


class VoiceTurn:
    def __init__(self, assistant, original, silent):
        self.assistant,self.original,self.silent=assistant,original,silent
        self.lock=threading.RLock()
        self.id=None
        self.stopped=False
        self.last=''
        self.private=False

    def begin(self, private=False):
        with self.lock:
            self.assistant.stop_speaking()
            self.id=secrets.token_hex(16);self.stopped=False;self.last='';self.private=private
            return self.id

    def offer(self,text,private=False):
        with self.lock:
            if not self.private and not private and (not self.stopped or not self.last):self.last=str(text)[:1400]
            if not self.stopped:self.original(text)

    def stop(self,identifier):
        with self.lock:
            if identifier and identifier!=self.id:return False
            self.stopped=True
            self.assistant.stop_speaking()
            return True

    def replay(self,identifier):
        with self.lock:
            if identifier!=self.id or not self.stopped or not self.last or self.private or self.silent():return False
            # Replays known local text from the start, not a model or tool call.
            speaker=getattr(self.assistant,'speaker',None)
            if speaker is None or not callable(getattr(speaker,'speak',None)):return False
            try:speaker.speak(self.last)
            except Exception:return False
            self.stopped=False
            return True

    def snapshot(self):
        with self.lock:
            speaker=getattr(self.assistant,'speaker',None)
            status=speaker.studio_status() if hasattr(speaker,'studio_status') else {}
            phase=status.get('state','idle')
            if phase not in ('idle','synthesizing','speaking','unavailable','muted'):phase='idle'
            return {'state':phase,'id':self.id,'can_resume':bool(self.stopped and self.last and not self.private and not self.silent()),'reason':status.get('reason','')}


class Recovery:
    """Only turn ID, kind and times; never prompts, filenames, goals or args."""
    def __init__(self,path):
        self.path=Path(path);self.lock=threading.RLock();self.current=None;self.history=[]
        self.available=True
        try:
            raw=json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(raw,dict):raise ValueError()
            rows=raw.get('history',[])
            if not isinstance(rows,list):raise ValueError()
            self.history=[self.clean(r) for r in rows if self.clean(r)][-12:]
            old=self.clean(raw.get('current'))
            if old:self.history.append(old)
            if old:self._save()
        except FileNotFoundError:pass
        except (OSError,ValueError,TypeError):self.available=False

    @staticmethod
    def clean(row):
        if not isinstance(row,dict):return None
        identifier=row.get('id');kind=row.get('kind');at=row.get('at')
        if not isinstance(identifier,str) or len(identifier)!=32 or any(c not in 'abcdef0123456789' for c in identifier):return None
        if kind not in ('assistant','dialogue','attachment') or not isinstance(at,(float,int)) or isinstance(at,bool) or not math.isfinite(at) or at<=0:return None
        return {'id':identifier,'kind':kind,'at':at}

    def _save(self):
        if self.available:
            try:secure_write_json(self.path,{'current':self.current,'history':self.history[-12:]})
            except OSError:self.available=False

    def start(self,kind):
        with self.lock:
            self.current={'id':secrets.token_hex(16),'kind':kind,'at':time.time()};self._save()

    def finish(self,pending=False,interrupted=False):
        with self.lock:
            if interrupted and self.current:self.history.append(self.current)
            self.history=self.history[-12:]
            if not pending or interrupted:self.current=None
            self._save()

    def snapshot(self):
        with self.lock:
            return {'available':self.available,'interrupted':[dict(x) for x in reversed(self.history[-12:])]}
