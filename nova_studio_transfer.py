"""Versioned, opt-in local transfer. No credentials, protected notes, logs or embeddings."""
import json,math,os,stat,secrets,time,uuid,copy
from pathlib import Path
from nova_studio_archive import MAX_SESSIONS,MAX_MESSAGES,MAX_TEXT,MAX_BYTES as ARCHIVE_BYTES
from nova_studio_preferences import validate_preferences
from nova_studio_workspace import MemoryPanel
GROUPS=('preferences','history','memory')
MEMORY_CATEGORIES=('general','user_fact','preference','project')
LIMIT=8*1024*1024

def selected_groups(groups):
    if not isinstance(groups,(list,tuple)) or not groups or len(groups)>3 or any(not isinstance(x,str) or x not in GROUPS for x in groups) or len(set(groups))!=len(groups):return None
    return tuple(groups)

def safe_text(text,maxchars):
    from core.ai_providers import redact_secrets
    from core.command_language import private_turn
    return isinstance(text,str) and 0<len(text.strip())<=maxchars and not '\x00' in text and not private_turn(text) and redact_secrets(text)==text

def history_row(row):
    if not isinstance(row,dict) or set(row)!={'id','at','messages'}:return None
    identifier=row['id'];at=row['at'];messages=row['messages']
    if not isinstance(identifier,str) or len(identifier)!=32 or any(c not in 'abcdef0123456789' for c in identifier):return None
    if not isinstance(at,(int,float)) or isinstance(at,bool) or not 0<=at<=253402300799 or not math.isfinite(at):return None
    if not isinstance(messages,list) or not 1<=len(messages)<=MAX_MESSAGES:return None
    result=[]
    for msg in messages:
        if not isinstance(msg,dict) or set(msg)!={'role','text'} or msg['role'] not in ('user','nova_ai') or not safe_text(msg['text'],MAX_TEXT):return None
        result.append({'role':msg['role'],'text':msg['text']})
    return {'id':identifier,'at':at,'messages':result}

def memory_row(row):
    if not isinstance(row,dict) or set(row)!={'fact','category','important'}:return None
    if row['category'] not in MEMORY_CATEGORIES or not isinstance(row['important'],bool) or not safe_text(row['fact'],2000):return None
    return dict(row)

def encode_bundle(groups):
    raw=json.dumps({'format':'nova.studio.transfer','version':1,'groups':groups},ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')
    if len(raw)>LIMIT:raise ValueError('Размер превышает 8 МБ.')
    return raw

def decode_bundle(raw):
    if isinstance(raw,str):raw=raw.encode('utf-8')
    if not isinstance(raw,bytes) or not 0<len(raw)<=LIMIT:raise ValueError('Размер файла должен быть до 8 МБ.')
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result:raise ValueError('Повторяющийся ключ.')
            result[k]=v
        return result
    try:value=json.loads(raw,object_pairs_hook=unique)
    except (ValueError,TypeError,RecursionError,UnicodeDecodeError):raise ValueError('Ожидался корректный JSON NOVA.') from None
    if not isinstance(value,dict) or set(value)!={'format','version','groups'} or value['format']!='nova.studio.transfer' or type(value['version']) is not int or value['version']!=1:raise ValueError('Неизвестный формат или версия.')
    groups=value['groups']
    if not isinstance(groups,dict) or not selected_groups(list(groups)):raise ValueError('Неизвестные группы данных.')
    validated={}
    for k,data in groups.items():
        if k=='preferences':
            clean=validate_preferences(data)
            if clean is None:raise ValueError('Некорректные настройки.')
        else:
            if not isinstance(data,list) or len(data)>(MAX_SESSIONS if k=='history' else 500):raise ValueError('Слишком много записей.')
            validator=history_row if k=='history' else memory_row
            clean=[validator(x) for x in data]
            if any(x is None for x in clean):raise ValueError('Недопустимые или чувствительные записи; ничего не импортировано.')
            if k=='history' and len({x['id'] for x in clean})!=len(clean):raise ValueError('Дублированные ID диалогов.')
        validated[k]=clean
    return validated

def read_transfer_file(path,limit=LIMIT):
    p=Path(path)
    if p.suffix.lower()!='.json':raise ValueError('Выберите JSON-файл NOVA.')
    fd=os.open(str(p),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        info=os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>limit:raise ValueError('Нужен обычный файл в пределах 8 МБ.')
        raw=f.read(limit+1)
    if len(raw)>limit:raise ValueError('Файл превышает 8 МБ.')
    return raw

def write_exclusive(path,data):
    if isinstance(data,str):data=data.encode('utf-8')
    if not isinstance(data,bytes) or len(data)>LIMIT:raise ValueError('Размер файла превышает 8 МБ.')
    path=Path(path)
    if path.suffix.lower()!='.json':raise ValueError('Используйте расширение .json.')
    fd=os.open(str(path),os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
    except BaseException:
        try:path.unlink()
        except OSError:pass
        raise

def backup_existing(path):
    """Private, one-shot local backup only when user confirmed import."""
    path=Path(path)
    try:
        fd=os.open(str(path),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:return
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size>ARCHIVE_BYTES or st.st_uid!=os.getuid():raise ValueError('Нельзя безопасно создать резервную копию.')
        data=f.read(ARCHIVE_BYTES+1)
    if len(data)>ARCHIVE_BYTES:raise ValueError('Резервная копия слишком велика.')
    folder=path.parent/'studio_transfer_backups'
    folder.mkdir(mode=0o700,exist_ok=True)
    st=folder.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:raise ValueError('Папка резервных копий небезопасна.')
    handle=os.open(str(folder),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        actual=os.fstat(handle)
        if (actual.st_dev,actual.st_ino)!=(st.st_dev,st.st_ino) or actual.st_uid!=os.getuid() or actual.st_mode&0o077:raise ValueError('Папка резервных копий изменилась.')
        target=path.stem+'-'+uuid.uuid4().hex+'.json'
        fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=handle)
        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
    finally:os.close(handle)

class TransferManager:
    def __init__(self,preferences,archive,store):
        self.preferences=preferences;self.archive=archive;self.store=store;self.ticket=None
    def _plan(self,mode,groups,excluded=None):
        token=secrets.token_hex(16);self.ticket=(mode,token,time.monotonic()+120,groups)
        return {'token':token,'groups':{k:1 if k=='preferences' else len(v) for k,v in groups.items()},'excluded':excluded or {}}
    def _take(self,mode,token):
        ticket=self.ticket;self.ticket=None
        if not ticket or ticket[0]!=mode or not isinstance(token,str) or not secrets.compare_digest(ticket[1],token) or ticket[2]<time.monotonic():raise ValueError('Подтверждение устарело. Подготовьте файл снова.')
        return ticket[3]
    def prepare_export(self,names):
        self.ticket=None
        if not selected_groups(names):raise ValueError('Выберите группы.')
        groups={};excluded={}
        for k in names:
            if k=='preferences':
                if not self.preferences or not self.preferences.available:raise ValueError('Настройки недоступны.')
                groups[k]=dict(self.preferences.value)
            elif k=='history':
                if not self.archive or not self.archive.available:raise ValueError('Архив недоступен.')
                groups[k]=[r for row in self.archive.sessions if (r:=history_row(row)) is not None]
                excluded[k]=len(self.archive.sessions)-len(groups[k])
            else:
                if not self.store:raise ValueError('Память недоступна.')
                panel=MemoryPanel(self.store)
                with self.store._lock:
                    rows=self._memory_rows()
                    groups[k]=[{'fact':r['fact'],'category':r.get('category','general'),'important':bool(r.get('important'))}
                        for r in rows if panel._visible(r) and r.get('source')=='command' and r.get('category','general') in MEMORY_CATEGORIES]
                    excluded[k]=len(rows)-len(groups[k])
        encode_bundle(groups)  # bound before showing preview
        return self._plan('export',groups,excluded)
    def export(self,token):
        return encode_bundle(self._take('export',token)).decode('utf-8')
    def prepare_import(self,raw):
        self.ticket=None
        return self._plan('import',decode_bundle(raw))
    def commit(self,token,names):
        groups=self._take('import',token)
        if not selected_groups(names) or any(k not in groups for k in names):raise ValueError('Выберите предложенные группы.')
        results={}
        for k in names:
            try:results[k]=self._apply(k,groups[k])
            except (OSError,ValueError,TypeError,RuntimeError):results[k]='Импорт не подтверждён: проверьте состояние. Резервные копии, если созданы, остаются локально.'
        return results
    def _memory_rows(self):
        rows=json.loads(read_transfer_file(self.store.path))
        if not isinstance(rows,list) or len(rows)>self.store.MAX_FACTS:raise ValueError('Недопустимый размер памяти.')
        return rows
    def _apply(self,k,data):
        if k=='preferences':
            if not self.preferences or not self.preferences.available:raise ValueError()
            backup_existing(self.preferences.path)
            if not self.preferences.save(data):raise ValueError()
            return 'Настройки применены. Предыдущий файл сохранён локально, если существовал.'
        if k=='history':
            if not self.archive or not self.archive.available:raise ValueError()
            old=copy.deepcopy(self.archive.sessions);merged=copy.deepcopy(old)
            for row in data:
                if any(r['at']==row['at'] and r['messages']==row['messages'] for r in merged):continue
                item=copy.deepcopy(row)
                if any(x['id']==item['id'] for x in merged):item['id']=uuid.uuid4().hex
                merged.append(item)
            if len(merged)>MAX_SESSIONS or len(json.dumps(merged,ensure_ascii=False).encode('utf-8'))>ARCHIVE_BYTES:raise ValueError()
            if len(old)==len(merged):return 'Новых диалогов нет.'
            backup_existing(self.archive.path)
            self.archive.sessions=merged
            if not self.archive._save():self.archive.sessions=old;raise ValueError()
            return 'Добавлено диалогов: '+str(len(merged)-len(old))+'. Старые сохранены.'
        if not self.store:raise ValueError()
        panel=MemoryPanel(self.store)
        with self.store._lock:
            rows=self._memory_rows();merged=copy.deepcopy(rows)
            normalized={(x['fact'].strip().casefold(),str(x.get('category','general'))) for x in rows if isinstance(x,dict) and isinstance(x.get('fact'),str)}
            now=time.time()
            for item in data:
                key=(item['fact'].strip().casefold(),item['category'])
                if key in normalized:continue
                normalized.add(key);merged.append({**item,'source':'command','confidence':1.0,'created_at':now,'updated_at':now,'uses':0})
            if len(merged)>self.store.MAX_FACTS:raise ValueError()
            if len(merged)==len(rows):return 'Новых фактов нет.'
            backup_existing(self.store.path)
            self.store._write_unlocked(merged)
            return 'Добавлено фактов: '+str(len(merged)-len(rows))+'. Совпадения сохранены без замены; индекс не создавался.'
