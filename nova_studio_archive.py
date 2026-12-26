"""Bounded local Studio transcript archive; prior sessions are read-only.
No external calls, no import of the conversational engine or legacy history.
"""
from pathlib import Path
import json, os, stat, time, uuid

MAX_SESSIONS = 30
MAX_MESSAGES = 120
MAX_TEXT = 4000
MAX_BYTES = 16 * 1024 * 1024

class StudioArchive:
    def __init__(self, path):
        self.path = Path(path).absolute()
        self.sessions = []
        self.current = uuid.uuid4().hex
        self.available = True
        try:
            if self.path.parent.resolve() != self.path.parent:
                raise ValueError('unsafe archive parent')
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as f:
                s = os.fstat(f.fileno())
                if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077 or s.st_size > MAX_BYTES:
                    raise ValueError('unsafe archive')
                data = json.loads(f.read(MAX_BYTES + 1))
                if not isinstance(data, list): raise ValueError('invalid archive')
                for row in data[-MAX_SESSIONS:]:
                    if not isinstance(row, dict) or not isinstance(row.get('id'), str) or len(row['id']) != 32: continue
                    msgs = []
                    for m in row.get('messages', [])[-MAX_MESSAGES:]:
                        if isinstance(m, dict) and m.get('role') in ('user','nova_ai') and isinstance(m.get('text'),str):
                            msgs.append({'role':m['role'], 'text':m['text'][:MAX_TEXT]})
                    if msgs:
                        self.sessions.append({'id':row['id'],'at':float(row.get('at',0)), 'messages':msgs})
        except FileNotFoundError:
            pass
        except (OSError,ValueError,TypeError,OverflowError):
            self.sessions = []; self.available = False

    def _save(self):
        if not self.available: return False
        handle = None; tmp = None
        try:
            folder = self.path.parent
            folder.mkdir(mode=0o700,parents=True,exist_ok=True)
            if folder.resolve() != folder: raise OSError('unsafe archive location')
            expected=folder.stat()
            handle=os.open(folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            actual=os.fstat(handle)
            if (actual.st_dev,actual.st_ino)!=(expected.st_dev,expected.st_ino) or actual.st_uid!=os.getuid() or actual.st_mode&0o022:
                raise OSError('unsafe archive directory')
            data = json.dumps(self.sessions, ensure_ascii=False).encode('utf-8')
            while len(data) > MAX_BYTES and len(self.sessions)>1:
                self.sessions.pop(0); data = json.dumps(self.sessions,ensure_ascii=False).encode('utf-8')
            tmp='.nova-archive-'+uuid.uuid4().hex
            fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=handle)
            with os.fdopen(fd,'wb') as f:
                f.write(data); f.flush(); os.fsync(f.fileno())
            os.replace(tmp,self.path.name,src_dir_fd=handle,dst_dir_fd=handle)
            tmp=None
            return True
        except (OSError,ValueError):
            self.available=False
            return False
        finally:
            if tmp and handle is not None:
                try: os.unlink(tmp,dir_fd=handle)
                except OSError: pass
            if handle is not None: os.close(handle)

    def new(self):
        self.current=uuid.uuid4().hex
        return self.current

    def record(self, user, replies):
        if not self.available or not isinstance(user,str) or not user.strip() or not replies: return False
        valid=[x[:MAX_TEXT] for x in replies if isinstance(x,str) and x.strip()]
        if not valid: return False
        row=next((x for x in self.sessions if x['id']==self.current),None)
        if row is None:
            row={'id':self.current,'at':time.time(),'messages':[]};self.sessions.append(row)
        row['at']=time.time()
        row['messages']=(row['messages'][:]+[{'role':'user','text':user[:MAX_TEXT]}]+[{'role':'nova_ai','text':x} for x in valid])[-MAX_MESSAGES:]
        self.sessions=self.sessions[-MAX_SESSIONS:]
        return self._save()

    def list(self, query=''):
        q=str(query)[:150].strip().casefold(); result=[]
        for row in reversed(self.sessions):
            if q and not any(q in m['text'].casefold() for m in row['messages']): continue
            first=next((m['text'] for m in row['messages'] if m['role']=='user'),'Диалог')
            result.append({'id':row['id'],'title':first.replace('\n',' ')[:65],'at':row['at'],'count':len(row['messages'])})
        return result

    def open(self, identifier):
        row=next((x for x in self.sessions if x['id']==identifier),None)
        return None if row is None else list(row['messages'])
