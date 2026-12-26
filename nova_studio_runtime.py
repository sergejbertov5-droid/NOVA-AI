"""Private JSON-line channel from Studio to the normal foreground runtime."""
import contextlib
import json
import os
import sys
import threading
import queue
from collections import deque
from pathlib import Path

_lock = threading.Lock()
_wire = sys.stdout


def send(kind, **fields):
    with _lock:
        try:
            print(json.dumps({"type": kind, **fields}, ensure_ascii=True), file=_wire, flush=True)
        except BrokenPipeError:
            pass


def _brain(assistant):
    return getattr(getattr(assistant, 'router', None), 'brain', None)


def _seq(assistant):
    return getattr(_brain(assistant), '_provider_success_seq', None)


def _model_status(assistant, before):
    brain = _brain(assistant)
    if before is None or brain is None or getattr(brain, '_provider_success_seq', None)==before:
        return {'confirmed':False, 'label':'Модель не подтверждена для этого ответа'}
    provider = getattr(brain,'_last_provider',None)
    reported = getattr(brain,'_last_reported_model',None)
    requested = getattr(brain,'_last_request_model',None)
    model = reported if isinstance(reported,str) and reported.strip().casefold()!='auto' else requested
    if isinstance(provider,str) and isinstance(model,str) and provider and model:
        return {'confirmed':True, 'provider':provider[:60], 'model':model[:160], 'label':'Модель из ответа API' if reported==model and model.casefold()!='auto' else 'Запрошенная модель · успешный API-запрос', 'route':[v[:60] for v in getattr(brain,'_last_request_route',()) if isinstance(v,str)][:10]}
    return {'confirmed':False,'label':'Модель не подтверждена для этого ответа'}


def _provider_choices(assistant):
    """Use only the already resolved provider cache; neither probes nor credentials."""
    brain=_brain(assistant)
    results=[]
    try:
        from core.ai_providers import cooldown_left
    except (ImportError,AttributeError):
        cooldown_left=lambda _:0
    from nova_studio_attachments import vision_route
    for p in (getattr(brain,'_providers',None) or []):
        if not isinstance(p,dict) or not isinstance(p.get('id'),str):continue
        identifier=p['id'][:60]
        model=p.get('model','')
        results.append({'id':identifier,'model':str(model)[:160],'cooldown':max(0,int(cooldown_left(identifier))),'vision':vision_route(p)})
    return results


def _reset_short_context(assistant):
    runtime=getattr(assistant,'runtime',None)
    if runtime is None or runtime.has_pending_confirmation(): return False
    if getattr(runtime,'_active_plan',None) is not None: return False
    from core import conversation
    conversation.clear()
    assistant._last_user_text = assistant._last_response = ''
    brain=_brain(assistant)
    if brain:
        brain.clear_context(); brain._memory_block=''
        if getattr(brain,'_recent_answers',None) is not None: brain._recent_answers.clear()
    return True


def run_studio_loop(assistant, archive=None, recovery=None, preferences=None, setup=None):
    from voice import state
    import main as engine
    original = assistant.speak
    from nova_studio_dialogue import Dialogue
    dialogue=Dialogue()
    replies=[]
    archivable=False
    from nova_studio_session import VoiceTurn
    voice_turn=VoiceTurn(assistant,original,state.is_silent) if hasattr(assistant,'stop_speaking') else None
    def voice_status():
        if voice_turn:send('playback',**voice_turn.snapshot())
    def begin_voice(private=False):
        if voice_turn:
            scope=voice_turn.begin(private);voice_status();return scope
    def speak(text):
        send("message", role="nova_ai", text=str(text))
        if archivable and not getattr(assistant,'_private_turn',False): replies.append(str(text))
        if voice_turn:voice_turn.offer(text,getattr(assistant,'_private_turn',False))
        else:original(text)

    assistant.speak = speak
    if getattr(assistant,"router",None) is not None and hasattr(assistant.router,"progress_callback"):
        assistant.router.progress_callback=speak
    send("state", phase="idle", ready=True, voice=False, muted=state.is_silent())
    if archive is not None:
        send('archive_list',items=archive.list(),available=archive.available)
        send('provider',confirmed=False,label='Модель ещё не проверена',choices=_provider_choices(assistant))
    from nova_studio_workspace import tasks_snapshot, MemoryPanel
    store=getattr(getattr(assistant,"runtime",None),"memory",None)
    panel=MemoryPanel(store) if store is not None else None
    from nova_studio_transfer import TransferManager
    transfer=TransferManager(preferences,archive,store)
    from nova_studio_developer import DeveloperTask
    developer=None
    from nova_studio_actions import ActionTracker
    runtime=getattr(assistant,'runtime',None)
    local=ActionTracker(runtime) if runtime is not None and hasattr(runtime,'tasks') else None
    developer=DeveloperTask(runtime) if runtime is not None and hasattr(runtime,'tasks') else None
    developer_seen=deque(maxlen=128)
    def setup_status():
        send('setup_status',completed=bool(setup and setup.completed),available=bool(setup and setup.available),
             providers=_provider_choices(assistant),voice=voice_turn.snapshot() if voice_turn else {})
    if setup is not None:setup_status()

    setup_tests=deque(maxlen=128)
    inbox=queue.Queue(); stop_ids=deque(maxlen=32); completed_ids=deque(maxlen=128); stop_lock=threading.Lock()
    source=sys.stdin
    def reader():
        try:
            for line in source:
                try: value=json.loads(line)
                except (ValueError,TypeError):continue
                if not isinstance(value,dict):continue
                if value.get('type')=='dialogue_stop' and isinstance(value.get('id'),str):
                    with stop_lock:
                        if value['id'] not in completed_ids:stop_ids.append(value['id'])
                elif value.get('type')=='developer_cancel' and developer:
                    developer.cancel(value.get('token'))
                elif value.get('type')=='voice_snapshot':
                    voice_status()
                elif value.get('type')=='stop_speech' and voice_turn:
                    voice_turn.stop(value.get('id'));voice_status()
                elif value.get('type')=='tasks_snapshot':
                    try:
                        result=tasks_snapshot(assistant)
                        if recovery:result['recovery']=recovery.snapshot()
                        if local and local.pending():result['pending']=True
                        send('tasks_snapshot',**result)
                    except Exception:send('tasks_snapshot',available=False,pending=False,active=[],history=[])
                else:inbox.put(value)
        finally:inbox.put(None)
    threading.Thread(target=reader,daemon=True).start()
    while True:
        try:cmd=inbox.get(timeout=.5)
        except queue.Empty:
            if local and local.expire():send('local_state',token=local.token,state='expired',notice='Срок действия истёк. Повторите вручную; действия не перезапускаются.')
            continue
        if cmd is None:break
        command_started=False; handled_stream_id=None; recovery_started=False; interrupted=False
        try:
            kind=cmd.get('type')
            if kind=='transfer_cancel':transfer.ticket=None;continue
            if kind in ('transfer_export_prepare','transfer_import_prepare','transfer_export','transfer_import_commit'):
                if local and local.active():
                    send('transfer_notice',notice='Сначала завершите локальный сценарий.');continue
                try:
                    if kind=='transfer_export_prepare':
                        send('transfer_preview',mode='export',**transfer.prepare_export(cmd.get('groups')))
                    elif kind=='transfer_import_prepare':
                        send('transfer_preview',mode='import',**transfer.prepare_import(cmd.get('raw')))
                    elif kind=='transfer_export':
                        send('transfer_payload',token=cmd.get('token'),data=transfer.export(cmd.get('token')))
                    else:
                        results=transfer.commit(cmd.get('token'),cmd.get('groups'))
                        if preferences and not preferences.value['context']:
                            dialogue.clear();send('dialogue_last',provider='',retry=False)
                        if archive:send('archive_list',items=archive.list(),available=archive.available)
                        send('transfer_result',results=results)
                except (OSError,ValueError,TypeError,RuntimeError) as error:
                    send('transfer_notice',notice=str(error) if isinstance(error,ValueError) else 'Не удалось подготовить локальный перенос.')
                continue
            if kind=='developer_run':
                token=cmd.get('token')
                if not isinstance(token,str) or len(token)!=32 or token in developer_seen or not developer or (local and local.active()):
                    send('developer_result',token=token,ok=False,text='Запрос уже обработан или недоступен.');continue
                developer_seen.append(token)
                command_started=True
                send('state',phase='thinking',busy=True)
                send('developer_state',token=token,state='running')
                ok,result=developer.run(token,cmd.get('prompt'),cmd.get('source'))
                send('developer_result',token=token,ok=ok,text=result)
                continue
            if kind=='setup_get':
                setup_status();continue
            if kind=='setup_complete':
                if setup and setup.complete():setup_status()
                else:send('setup_notice',notice='Не удалось сохранить завершение первого запуска.')
                continue
            if kind=='setup_voice_test':
                if local and local.active():
                    send('setup_notice',notice='Сначала завершите локальный сценарий.');continue
                rt=getattr(assistant,'runtime',None)
                if rt and rt.has_pending_confirmation():
                    send('setup_notice',notice='Сначала завершите подтверждение.');continue
                if not voice_turn:
                    send('setup_notice',notice='Озвучка недоступна.');continue
                command_started=True
                scope=begin_voice(True)
                send('setup_voice_scope',id=scope)
                try:
                    if not getattr(engine,"_handle_voice_preview",lambda *_:False)(assistant,"Проверить голос"):
                        send('setup_notice',notice='Тест озвучки недоступен.')
                except Exception:send('setup_notice',notice='Не удалось выполнить тест озвучки.')
                voice_status()
                continue
            if kind=='setup_model_test':
                test_id=cmd.get('id')
                if not isinstance(test_id,str) or not test_id or test_id in setup_tests:
                    send('setup_model_result',ok=False,notice='Этот тест уже обработан или недоступен.');continue
                setup_tests.append(test_id)
                if local and local.active():
                    send('setup_model_result',ok=False,notice='Сначала завершите локальный сценарий.');continue
                rt=getattr(assistant,'runtime',None)
                if rt and (rt.has_pending_confirmation() or getattr(rt,'_active_plan',None) is not None):
                    send('setup_model_result',ok=False,notice='Сначала завершите ожидающее подтверждение.');continue
                provider=cmd.get('provider')
                if not any(x['id']==provider and not x.get('cooldown') for x in _provider_choices(assistant)):
                    send('setup_model_result',ok=False,notice='Провайдер не настроен или находится на паузе.');continue
                from nova_studio_setup import model_test
                command_started=True
                send('state',phase='thinking',busy=True)
                try:ok=model_test(_brain(assistant),provider)
                except Exception:ok=False
                send('setup_model_result',ok=ok,provider=provider,notice='Получен текстовый ответ API.' if ok else 'API не подтвердился. Проверьте конфигурацию и лимиты; автоматического повтора нет.')
                continue
            if kind=='local_register':
                ok=bool(local and local.start(cmd.get('scenario'),cmd.get('token')))
                send('local_registered',token=cmd.get('token'),ok=ok,notice='' if ok else 'Сначала завершите текущее действие или подтверждение.');continue
            if kind=='local_confirm':
                if local and local.confirm(cmd.get('token')):
                    send('local_state',token=local.token,state='running',done=0,total=len(local.task.plan.steps))
                    send('local_execute',token=local.token,index=0)
                else:
                    if local:local.expire()
                    send('local_state',token=cmd.get('token'),state='failed',notice='Подтверждение устарело или недоступно. Ничего не выполнено.')
                continue
            if kind=='local_cancel':
                if local and local.cancel(cmd.get('token')):send('local_state',token=local.token,state='cancelled',notice='Сценарий отменён. Ничего не выполнено.')
                continue
            if kind=='local_result':
                status=local.result(cmd.get('token'),cmd.get('index'),cmd.get('accepted')) if local else None
                if status is not None:
                    finished=isinstance(status,str)
                    send('local_state',token=local.token,state=status if finished else 'running',done=local.task.counts()['done'],total=len(local.task.plan.steps),notice='macOS приняла запросы на открытие. Окна не проверены.' if status=='complete' else 'Шаг не принят. Остальные шаги не выполнены.' if status=='failed' else '')
                    if not finished:send('local_execute',token=local.token,index=status)
                continue
            if local and local.active() and kind in ('send','preview','dialogue_send','dialogue_retry','attachment_send','archive_new'):
                send('error',text='Сначала завершите или отмените локальный сценарий.');continue
            if kind=='preferences_get':
                send('preferences',available=bool(preferences and preferences.available),values=preferences.value if preferences else {});continue
            if kind=='preferences_save':
                ok=bool(preferences and preferences.save(cmd.get('values')))
                if ok and not preferences.value['context']:
                    dialogue.clear();send('dialogue_last',provider='',retry=False)
                send('preferences',available=bool(preferences and preferences.available),values=preferences.value if preferences else {},notice='Настройки сохранены.' if ok else 'Настройки не сохранены.');continue
            if kind == 'diagnostics':
                send('diagnostics',providers=_provider_choices(assistant),voice=voice_turn.snapshot() if voice_turn else {},recovery=bool(recovery and recovery.available));continue
            if kind == 'voice_resume':
                if voice_turn:
                    if not voice_turn.replay(cmd.get('id')):send('error',text='Повторная озвучка сейчас недоступна.')
                    voice_status()
                continue
            if kind == 'memory_list':
                send('memory_list',**(panel.list(cmd.get('query','')) if panel else {'available':False,'items':[]}));continue
            if kind == 'memory_prepare':
                send('memory_prepare',**(panel.prepare(cmd.get('id')) if panel else {'ok':False,'notice':'Память недоступна.'}));continue
            if kind in ('memory_pin','memory_delete'):
                notice=panel.mutate(cmd.get('id'),'pin' if kind=='memory_pin' else 'delete',cmd.get('token','')) if panel else 'Память недоступна.'
                send('memory_notice',notice=notice)
                send('memory_list',**(panel.list() if panel else {'available':False,'items':[]}));continue
            if kind == "mute":
                state.set_silent(cmd.get("muted") is True)
                if voice_turn and state.is_silent():voice_turn.stop(voice_turn.id);voice_status()
                send("state", muted=state.is_silent()); continue
            if kind == 'stop_speech':
                send('playback',state='unavailable');continue
            if archive is not None and kind == 'archive_list':
                send('archive_list',items=archive.list(cmd.get('query','')),available=archive.available);continue
            if archive is not None and kind == 'archive_open':
                messages=archive.open(cmd.get('id'))
                if messages is not None: send('archive_messages',id=cmd['id'],messages=messages)
                continue
            if archive is not None and kind == 'archive_new':
                if _reset_short_context(assistant):
                    archive.new(); dialogue.clear(); send('dialogue_last',provider='',retry=False); send('archive_new',notice='Новый диалог: краткий контекст очищен. Файлы долговременной памяти не изменялись.')
                else:send('archive_notice',notice='Завершите или отмените текущее подтверждение/задачу прежде чем начать новый диалог.')
                continue
            if kind in ('dialogue_send','dialogue_retry','attachment_send'):
                command_started=True
                runtime=getattr(assistant,'runtime',None)
                provider=cmd.get('provider','')
                identifier=cmd.get('id','')
                if not isinstance(identifier,str) or not identifier:
                    send('error',text='Некорректный идентификатор текстового запроса.');continue
                with stop_lock:
                    duplicate=identifier in completed_ids
                if duplicate:
                    send('error',text='Этот запрос уже обработан.');continue
                handled_stream_id=identifier
                def cancelled():
                    with stop_lock:return identifier in stop_ids
                repeat=kind=='dialogue_retry'
                attachment=kind=='attachment_send'
                text=dialogue.last['text'] if repeat and dialogue.last else cmd.get('text')
                if not isinstance(text,str) or not text.strip() or len(text)>4000 or not isinstance(provider,str):
                    send('error',text='Нет вопроса для текстового диалога.');continue
                if runtime is None or runtime.has_pending_confirmation() or getattr(runtime,'_active_plan',None) is not None:
                    send('error',text='Сначала завершите или отмените текущее действие ассистента.');continue
                from core.command_language import private_turn
                if private_turn(text) or getattr(getattr(runtime,'language',None),'private',False) is True:
                    send('error',text='Этот запрос не отправлен модели: используйте обычный режим ассистента для локальной работы.');continue
                choices=_provider_choices(assistant)
                if (attachment and not provider) or (provider and not any(x['id']==provider for x in choices)):
                    send('error',text='Этот провайдер не настроен. Выберите доступный или автоматический режим.');continue
                if provider and any(x['id']==provider and x.get('cooldown',0)>0 for x in choices):
                    send('error',text='Выбранный провайдер временно недоступен. Проверьте диагностику.');continue
                if repeat and (not dialogue.last or not provider or provider==dialogue.last['provider']):
                    send('error',text='Для повторного ответа выберите другой настроенный провайдер.');continue
                media=cmd.get('media') if attachment else None
                if attachment and not media and (not isinstance(cmd.get('content'),str) or not 0<len(cmd['content'])<=16000):
                    send('error',text='Файл недоступен. Выберите его снова.');continue
                if media and not any(x['id']==provider and x.get('vision') for x in choices):
                    send('error',text='Для изображения нужен настроенный подтверждённый по документации маршрут Gemini.');continue
                if recovery:recovery.start('attachment' if attachment else 'dialogue');recovery_started=True
                begin_voice(attachment)
                send('message',role='user',text=('Повтор вопроса: '+text) if repeat else (text+(' [изображение]' if media else ' [файл]') if attachment else text))
                send('state',phase='thinking',busy=True)
                before=_seq(assistant)
                send('stream_start',id=identifier)
                chunks=[]
                def chunk(piece):
                    if isinstance(piece,str) and piece and not cancelled():
                        chunks.append(piece);send('stream_delta',id=identifier,text=piece)
                if attachment:
                    from nova_studio_attachments import ask_attachment
                    result,ok=ask_attachment(_brain(assistant),text,cmd.get('content',''),provider,chunk,cancelled,media=media,style=preferences.hint() if preferences else '')
                else:result,ok=dialogue.ask(_brain(assistant),text,provider,chunk,repeat=repeat,cancelled=cancelled,style=preferences.hint() if preferences else '',keep_context=preferences.value['context'] if preferences else True)
                stopped=cancelled()
                if stopped:ok=False;interrupted=True
                send('stream_end',id=identifier,ok=ok,text=result if ok else ''.join(chunks),notice='' if ok else (('Ответ остановлен. Файл мог уже поступить провайдеру; отмена не отзывает данные.' if attachment else 'Ответ остановлен.') if stopped else ('Провайдер не вернул завершённый ответ. Проверьте диагностику. Вложение могло быть передано; автоматического повтора нет.' if attachment else 'Поток не завершился. Автоматический повтор после частичного ответа не выполняется.')))
                send('provider',**_model_status(assistant,before),choices=_provider_choices(assistant))
                if ok and not attachment:
                    send('dialogue_last',provider=(dialogue.last or {}).get('provider') or '',retry=bool(dialogue.last))
                    if archive is not None and (not preferences or preferences.value['archive']):
                        from core.ai_providers import redact_secrets
                        archive.record(redact_secrets(text),[redact_secrets(result)])
                        send('archive_list',items=archive.list(),available=archive.available)
                    if voice_turn:voice_turn.offer(result)
                    else:original(result)  # Existing voice setting only; don't duplicate the streamed visual message.
                continue
            text = "Проверить голос" if kind == "preview" else cmd.get("text")
            if kind not in ("send", "preview") or not isinstance(text, str) or not text.strip() or len(text) > 4000:
                continue
            command_started=True; replies.clear(); archivable=False
            if archive is not None and kind=='send':
                try:
                    from core.command_language import private_turn
                    language=getattr(assistant.runtime,'language',None)
                    archivable=not private_turn(text) and getattr(language,'private',False) is not True
                except (ImportError,AttributeError): pass
            if recovery and archivable and kind=='send':recovery.start('assistant');recovery_started=True
            begin_voice(not archivable)
            send("message", role="user", text=text)
            send("state", phase="thinking", busy=True)
            if text.casefold() in {"выход", "exit", "quit", "завершить"}:
                send("quit"); break
            before=_seq(assistant)
            if not getattr(engine, "_handle_voice_preview", lambda *_: False)(assistant, text):
                assistant.handle(text)
            if archive is not None:
                send('provider',**_model_status(assistant,before),choices=_provider_choices(assistant))
                if archivable and replies and (not preferences or preferences.value['archive']):
                    from core.ai_providers import redact_secrets
                    archive.record(redact_secrets(text),[redact_secrets(x) for x in replies])
                    send('archive_list',items=archive.list(),available=archive.available)
        except Exception:
            if isinstance(locals().get('cmd'),dict) and cmd.get('type') in ('dialogue_send','dialogue_retry','attachment_send'):
                send('stream_end',id=cmd.get('id',''),ok=False,notice='Поток прерван. Повтор не выполнялся.')
            send("error", text="Запрос не выполнен. Подробнее в журнале NOVA.")
        finally:
            archivable=False;replies.clear()
            if handled_stream_id is not None:
                with stop_lock:
                    completed_ids.append(handled_stream_id)
                    while handled_stream_id in stop_ids:stop_ids.remove(handled_stream_id)
            if recovery and (recovery_started or (command_started and recovery.current)):
                runtime=getattr(assistant,'runtime',None)
                recovery.finish(bool(runtime and runtime.has_pending_confirmation()),interrupted=interrupted)
            if command_started: send("state", phase="idle", busy=False)
            if voice_turn and command_started:voice_status()


def main():
    if os.environ.get("NOVA_RC_MODE")!="1" or Path.cwd().resolve()!=Path(__file__).resolve().parent:
        return 2
    os.environ["JARVIS_INPUT_MODE"] = "text"
    os.environ["NOVA_STUDIO_EXPLICIT_START"]="1"
    from nova_studio_archive import StudioArchive
    archive=StudioArchive(Path(__file__).resolve().parent/'data'/'studio_archive.json')
    from nova_studio_session import Recovery
    recovery=Recovery(Path(__file__).resolve().parent/'data'/'studio_recovery.json')
    from nova_studio_preferences import Preferences
    preferences=Preferences(Path(__file__).resolve().parent/'data'/'studio_preferences.json')
    from nova_studio_setup import SetupState
    setup=SetupState(Path(__file__).resolve().parent/'data'/'studio_setup.json')
    with contextlib.redirect_stdout(sys.stderr):
        import main as engine
        engine.run_text_loop = lambda assistant: run_studio_loop(assistant, archive, recovery, preferences, setup)
        code = engine.studio_main()
        return code if isinstance(code, int) else 0


if __name__ == "__main__":
    sys.exit(main())
