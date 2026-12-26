import json,tempfile,time,unittest,threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from nova_studio_workspace import MemoryPanel,tasks_snapshot
from nova_studio import validate
from core.task_registry import TaskRegistry,TrackedState
from core.task_monitor import TaskMonitor
from core.memory import MemoryStore

class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'memory.json'
        self.semantic=Mock()
        self.store=MemoryStore(str(self.path),semantic=self.semantic)
        self.rows=[{'fact':'Люблю кофе','category':'preference','important':False},
                   {'fact':'Люблю кофе с молоком','category':'preference'},
                   {'fact':'Не показывать','category':'general','protected':True},
                   {'fact':'Секретные заметки','category':'private'}]
        self.path.write_text(json.dumps(self.rows))
        self.panel=MemoryPanel(self.store)
    def test_exact_delete_requires_single_use_confirmation(self):
        found=self.panel.list('кофе')['items'];self.assertEqual(len(found),2)
        item=next(x for x in found if x['fact']=='Люблю кофе');key=item['id']
        self.assertIn('устарело',self.panel.mutate(key,'delete','wrong'))
        self.assertEqual(self.rows,json.loads(self.path.read_text()))
        ticket=self.panel.prepare(key)
        self.assertTrue(ticket['ok'])
        self.assertIn('удалена',self.panel.mutate(key,'delete',ticket['token']))
        self.semantic.forget_exact_fact.assert_called_once_with('Люблю кофе')
        self.assertEqual(self.rows[1:],json.loads(self.path.read_text()))
        self.assertIn('изменилась',self.panel.mutate(key,'delete',ticket['token']))
    def test_private_and_pin(self):
        result=self.panel.list()
        self.assertEqual(2,len(result['items']))
        item=next(x for x in result['items'] if x['fact']=='Люблю кофе')
        self.assertIn('обновлена',self.panel.mutate(item['id'],'pin'))
        rows=json.loads(self.path.read_text())
        self.assertTrue(rows[0]['important'])
        self.assertEqual(rows[1:],self.rows[1:])
        self.assertFalse(self.panel.prepare(item['id'])['ok'])
    def test_list_corrupt_does_not_change_file(self):
        self.path.write_text('broken')
        self.assertFalse(self.panel.list()['available'])
        self.assertEqual('broken',self.path.read_text())
    def test_pending_and_live_monitor(self):
        registry=TaskRegistry()
        monitor=TaskMonitor(str(Path(self.temp.name)/'tasklogs'))
        runtime=SimpleNamespace(tasks=registry,task_monitor=monitor,has_pending_confirmation=lambda:True)
        assistant=SimpleNamespace(runtime=runtime)
        with monitor.task('do not expose','do not expose'):
            item=tasks_snapshot(assistant)
            self.assertTrue(item['pending'])
            self.assertEqual('Вызов ассистента',item['active'][0]['title'])
            self.assertNotIn('do not expose',str(item))
        task=registry.start('Проверить сборку')
        self.assertEqual('Проверить сборку',tasks_snapshot(assistant)['active'][0]['title'])
        registry.finish(task,TrackedState.COMPLETED)
        self.assertEqual('выполнена',tasks_snapshot(assistant)['history'][0]['state'])
    def test_deletion_validation(self):
        self.assertIsNone(validate({'type':'memory_delete','id':'a'*64,'token':'oops'}))
        self.assertEqual(validate({'type':'memory_delete','id':'a'*64,'token':'b'*32})['token'],'b'*32)
        self.assertIsNone(validate({'type':'memory_pin','id':'../file'}))

    def test_progress_from_real_plan(self):
        from core.execution_plan import ExecutionPlan,PlanStep,StepStatus
        registry=TaskRegistry()
        plan=ExecutionPlan('Проверка',steps=[PlanStep(description='Сборка',status=StepStatus.SUCCESS),PlanStep(description='Тесты',status=StepStatus.RUNNING,arguments={'password':'never display'})])
        registry.start('Проверка',plan)
        runtime=SimpleNamespace(tasks=registry,has_pending_confirmation=lambda:False)
        snap=tasks_snapshot(SimpleNamespace(runtime=runtime))
        self.assertEqual(50,snap['active'][0]['counts']['percent'])
        self.assertEqual('Тесты',snap['active'][0]['step'])
        self.assertNotIn('never display',str(snap))
    def test_semantic_cold_deletion_exact_and_protected(self):
        from core import semantic_memory as sm
        from unittest.mock import patch
        base=Path(self.temp.name)
        cfg=SimpleNamespace(metadata_path=base/'meta.json',index_path=base/'cache.index')
        records=[{'text':'Люблю кофе','source':'command','category':'preference'},
                 {'text':'Люблю кофе','source':'command','category':'preference','protected':True},
                 {'text':'Люблю кофе с молоком','source':'ai','category':'preference'}]
        cfg.metadata_path.write_text(json.dumps(records))
        cfg.index_path.write_text('fake cache')
        with patch.object(sm,'_singleton',None),patch.object(sm.SemanticMemoryConfig,'instance',return_value=cfg),patch.object(sm,'SemanticMemory') as init:
            sm.forget_existing_fact('Люблю кофе')
            init.assert_not_called()
        self.assertEqual(records[1:],json.loads(cfg.metadata_path.read_text()))
        self.assertFalse(cfg.index_path.exists())

    def test_semantic_warm_preserves_other_records_no_model_invocation(self):
        from core import semantic_memory as sm
        instance=sm.SemanticMemory.__new__(sm.SemanticMemory)
        instance._lock=threading.RLock()
        instance._metadata=[{'text':'Люблю кофе','source':'command','category':'preference'},
                            {'text':'Люблю кофе','source':'command','category':'preference','protected':True},
                            {'text':'Люблю кофе с молоком','source':'ai','category':'preference'}]
        expect=instance._metadata[1:]
        instance._index=None;instance._save_metadata=Mock();instance._model=Mock()
        instance.forget_exact_fact('Люблю кофе')
        self.assertEqual(expect,instance._metadata)
        instance._save_metadata.assert_called_once()
        instance._model.encode.assert_not_called()
