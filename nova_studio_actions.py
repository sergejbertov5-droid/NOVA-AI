"""Explicit local action plans. No shell, external services, path transfer or auto-resume."""
from pathlib import Path
import os,stat,secrets,time
from core.execution_plan import ExecutionPlan,PlanStep,StepStatus,PlanStatus
from core.task_registry import TrackedState

APPS={
    'finder':('Finder','/System/Library/CoreServices/Finder.app'),
    'textedit':('TextEdit','/System/Applications/TextEdit.app'),
    'calculator':('Калькулятор','/System/Applications/Calculator.app'),
    'preview':('Просмотр','/System/Applications/Preview.app'),
}
DOCUMENTS={'.txt':'textedit','.md':'textedit','.csv':'textedit','.pdf':'preview','.png':'preview','.jpg':'preview','.jpeg':'preview'}
SCENARIOS={
    'work':('Начать рабочий день',('finder','textedit','calculator')),
    'project':('Подготовить проект',('folder','textedit')),
    'document':('Открыть выбранный документ',('document',)),
    'finder':('Открыть Finder',('finder',)),
    'textedit':('Открыть TextEdit',('textedit',)),
    'calculator':('Открыть калькулятор',('calculator',)),
    'preview':('Открыть Просмотр',('preview',)),
}

def _stamp(path,folder=False):
    st=os.lstat(path)
    if folder:
        if not stat.S_ISDIR(st.st_mode):raise ValueError('Выберите обычную папку, не ссылку.')
    else:
        if not stat.S_ISREG(st.st_mode) or Path(path).suffix.lower() not in DOCUMENTS:raise ValueError('Поддерживаются только обычные документы TXT, MD, CSV, PDF, PNG и JPEG.')
    # Never read document contents. Do not follow symlinks.
    return (st.st_dev,st.st_ino,st.st_mode,st.st_size,st.st_mtime_ns)

class NativePlan:
    def __init__(self,scenario,selected=None,*,now=time.monotonic):
        if scenario not in SCENARIOS:raise ValueError('Сценарий недоступен.')
        self.scenario=scenario;self.title,self.steps=SCENARIOS[scenario]
        self.token=secrets.token_hex(16);self.now=now;self.expires=now()+120
        self.path=None;self.stamp=None;self.next=0;self.confirmed=False;self.finished=False
        if any(s in ('folder','document') for s in self.steps):
            if selected is None:raise ValueError('Нужно явно выбрать папку или файл.')
            self.path=str(Path(selected))
            self.stamp=_stamp(self.path,'folder' in self.steps)
    def preview(self):
        rows=[]
        for step in self.steps:
            if step=='folder':rows.append('Открыть папку «'+Path(self.path).name[:120]+'» в Finder')
            elif step=='document':rows.append('Открыть «'+Path(self.path).name[:120]+'» в '+APPS[DOCUMENTS[Path(self.path).suffix.lower()]][0])
            else:rows.append('Открыть '+APPS[step][0])
        return {'token':self.token,'title':self.title,'steps':rows,'expires_sec':120}
    def approve(self,token):
        if not isinstance(token,str) or not secrets.compare_digest(token,self.token) or self.finished or self.confirmed or self.now()>self.expires:return False
        self.confirmed=True;return True
    def execute(self,token,index,workspace):
        """One confirmed step, one Launch Services request. True = accepted, not GUI verification."""
        if not isinstance(token,str) or not secrets.compare_digest(token,self.token) or not self.confirmed or self.finished or index!=self.next or index>=len(self.steps):return None
        self.next+=1  # consume before dispatch; duplicate callbacks never reopen anything.
        step=self.steps[index]
        try:
            if step in ('folder','document'):
                if _stamp(self.path,step=='folder')!=self.stamp:return False
                if step=='folder':return bool(workspace.open_folder(self.path))
                return bool(workspace.open_document(self.path,APPS[DOCUMENTS[Path(self.path).suffix.lower()]][1]))
            return bool(workspace.open_app(APPS[step][1]))
        except (OSError,ValueError,RuntimeError):return False

class CocoaWorkspace:
    """Use native Launch Services, fixed bundled app paths. No arbitrary command lines."""
    def open_app(self,path):
        from AppKit import NSWorkspace
        from Foundation import NSURL
        if not Path(path).is_dir():return False
        return NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(path))
    def open_folder(self,path):
        from AppKit import NSWorkspace
        from Foundation import NSURL
        return NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_isDirectory_(path,True))
    def open_document(self,path,app):
        from AppKit import NSWorkspace
        if not Path(app).is_dir():return False
        return NSWorkspace.sharedWorkspace().openFile_withApplication_(path,app)

class ActionTracker:
    """Worker-owned plan with actual TaskRegistry states, only fixed generic descriptions."""
    def __init__(self,runtime,now=time.monotonic):
        self.runtime=runtime;self.now=now;self.token=None;self.task=None;self.index=0;self.deadline=0
    def pending(self):
        return bool(self.task and self.task.state is TrackedState.WAITING)
    def active(self):
        return bool(self.task and self.task.is_active())
    def start(self,scenario,token):
        if scenario not in SCENARIOS or not isinstance(token,str) or len(token)!=32 or any(c not in 'abcdef0123456789' for c in token):return False
        if self.active() or self.runtime.has_pending_confirmation() or getattr(self.runtime,'_active_plan',None) is not None or self.runtime.tasks.current():return False
        title,steps=SCENARIOS[scenario]
        descriptions={'folder':'Открыть выбранную папку','document':'Открыть выбранный документ'}
        plan=ExecutionPlan(title,steps=[PlanStep(description=descriptions.get(s,'Открыть '+APPS[s][0]) if s in APPS else descriptions[s],confirmation_required=True,expected='Запрос принял macOS') for s in steps])
        self.task=self.runtime.tasks.start(title,plan);self.runtime.tasks.wait(self.task,'Подтвердите показанные локальные шаги.')
        self.token=token;self.index=0;self.deadline=self.now()+120
        return True
    def confirm(self,token):
        if token!=self.token or not self.pending() or self.now()>self.deadline:return False
        if not self.runtime.tasks.resume_local(self.task):return False
        self.task.plan.status=PlanStatus.RUNNING
        self.runtime.tasks.update_local_step(self.task,0,StepStatus.RUNNING)
        self.deadline=self.now()+30
        return True
    def cancel(self,token):
        if token!=self.token or not self.pending():return False
        self.task.plan.status=PlanStatus.CANCELLED
        for i in range(len(self.task.plan.steps)):self.runtime.tasks.update_local_step(self.task,i,StepStatus.CANCELLED)
        self.runtime.tasks.finish(self.task,TrackedState.CANCELLED)
        return True
    def expire(self):
        if self.active() and self.now()>self.deadline:
            # Unknown outcome if already dispatched. Never retry.
            waiting=self.pending();self.task.plan.status=PlanStatus.CANCELLED if waiting else PlanStatus.TIMEOUT
            for i in range(self.index,len(self.task.plan.steps)):self.runtime.tasks.update_local_step(self.task,i,StepStatus.TIMEOUT if not waiting and i==self.index else StepStatus.CANCELLED)
            self.runtime.tasks.finish(self.task,TrackedState.CANCELLED if waiting else TrackedState.FAILED)
            return True
        return False
    def result(self,token,index,accepted):
        if token!=self.token or not self.active() or self.pending() or index!=self.index or not isinstance(accepted,bool):return None
        steps=self.task.plan.steps
        self.runtime.tasks.update_local_step(self.task,index,StepStatus.SUCCESS if accepted else StepStatus.FAILED)
        self.index+=1
        if not accepted or self.index==len(steps):
            self.task.plan.status=PlanStatus.COMPLETED if accepted else PlanStatus.FAILED
            if not accepted:
                for i in range(self.index,len(steps)):self.runtime.tasks.update_local_step(self.task,i,StepStatus.SKIPPED)
            self.runtime.tasks.finish(self.task,TrackedState.COMPLETED if accepted else TrackedState.FAILED)
            return 'complete' if accepted else 'failed'
        self.runtime.tasks.update_local_step(self.task,self.index,StepStatus.RUNNING)
        self.deadline=self.now()+30
        return self.index
