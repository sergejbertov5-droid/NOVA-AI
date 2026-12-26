"""Private, read-only task views and exact-record memory management.
No commands, tools or provider calls are initiated by this module.
"""
import hashlib
import json
import secrets
import time

def tasks_snapshot(assistant):
    runtime=getattr(assistant,'runtime',None)
    if runtime is None:
        return {'available':False,'pending':False,'active':[],'history':[]}
    from core.ai_providers import redact_secrets
    from core.command_language import private_turn
    def safe(text):
        return 'Закрытые сведения' if private_turn(str(text or '')) else redact_secrets(str(text or ''))[:180]
    def planrow(row):
        return {'id':str(row['task_id']), 'title':safe(row['goal']), 'state':row['state'],
                'step':safe(row['current_step']), 'counts':row['counts'], 'elapsed':row['elapsed_sec']}
    reg=getattr(runtime,'tasks',None)
    snap=reg.summary() if reg else {}
    active=[planrow(snap['active'])] if snap.get('active') else []
    history=[planrow(row) for row in reversed(snap.get('finished',[]))]
    mon=getattr(runtime,'task_monitor',None)
    if mon and hasattr(mon,'studio_snapshot'):
        seen=mon.studio_snapshot()
        if not active: active=seen['active']
        if not history: history=seen['history']
    try: pending=bool(runtime.has_pending_confirmation())
    except (AttributeError,TypeError): pending=False
    return {'available':True,'pending':pending,'active':active,'history':history}

class MemoryPanel:
    """Only explicit ordinary MemoryStore entries; never reads vault or notes."""
    def __init__(self,store):
        self.store=store
        self.challenge=None
    def _visible(self,row):
        from core.memory import CATEGORIES
        from core.ai_providers import redact_secrets
        from core.command_language import private_turn
        fact=row.get('fact') if isinstance(row,dict) else None
        return isinstance(fact,str) and 0<len(fact.strip())<=2000 and row.get('category','general') in CATEGORIES and not row.get('private') and not row.get('protected') and not private_turn(fact) and redact_secrets(fact)==fact
    def _read(self):
        with open(self.store.path,encoding='utf-8') as f: rows=json.load(f)
        if not isinstance(rows,list): raise ValueError('invalid')
        return rows
    def _id(self,row):
        return hashlib.sha256(json.dumps(row,ensure_ascii=True,sort_keys=True).encode()).hexdigest()
    def list(self,query=''):
        try:
            with self.store._lock:
                rows=self._read()
                items=[]
                for row in reversed(rows):
                    if not self._visible(row) or query.casefold() not in row['fact'].casefold():continue
                    items.append({'id':self._id(row),'fact':row['fact'],'category':row.get('category','general'),'important':bool(row.get('important'))})
                return {'available':True,'items':items[:500]}
        except (OSError,ValueError,TypeError): return {'available':False,'items':[]}
    def _find(self,rows,identifier):
        matches=[(i,r) for i,r in enumerate(rows) if self._visible(r) and self._id(r)==identifier]
        return matches[0] if len(matches)==1 else None
    def prepare(self,identifier):
        with self.store._lock:
            try: found=self._find(self._read(),identifier)
            except (OSError,ValueError,TypeError): found=None
            self.challenge=None
            if not found: return {'ok':False,'notice':'Запись изменилась. Обновите список.'}
            token=secrets.token_hex(16)
            self.challenge=(identifier,token,time.monotonic()+60)
            return {'ok':True,'id':identifier,'token':token}
    def mutate(self,identifier,action,token=''):
        with self.store._lock:
            try:
                rows=self._read()
                found=self._find(rows,identifier)
                if not found:return 'Запись изменилась. Обновите список.'
                i,row=found
                if action=='pin':
                    row['important']=not bool(row.get('important'))
                    self.store._write_unlocked(rows)
                    return 'Запись обновлена.'
                challenge=self.challenge;self.challenge=None
                if not challenge or challenge[0]!=identifier or not isinstance(token,str) or not secrets.compare_digest(challenge[1],token) or challenge[2]<time.monotonic():
                    return 'Подтверждение устарело. Повторите вручную.'
                # Delete exact mirrored fact only. Never initialise/download a semantic model from the panel.
                sm=self.store._semantic
                if sm is not None:sm.forget_exact_fact(row['fact'])
                else:
                    from core.semantic_memory import forget_existing_fact
                    forget_existing_fact(row['fact'])
                del rows[i]
                try:self.store._write_unlocked(rows)
                except OSError:return 'Основная запись не удалена. Семантическое зеркало могло быть удалено. Повторите вручную.'
                return 'Запись удалена из управляемой памяти.'
            except (OSError,ValueError,TypeError,RuntimeError,AttributeError):
                return 'Изменение не завершено. Обновите список и проверьте состояние.'
