"""NOVA Studio native shell. No HTTP server, browser extensions or remote UI."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent


class StudioProcess:
    """Main-thread supervisor for the Studio worker, independent of AppKit."""

    def __init__(self, clock=time.monotonic, factory=subprocess.Popen, timeout=45, grace=3, stream_idle=60, stream_total=180, cancel_grace=8):
        self.clock, self.factory = clock, factory
        self.timeout, self.grace = timeout, grace
        self.process = None
        self.generation = 0
        self.active = None
        self.ready = False
        self.deadline = None
        self.stop_deadline = None
        self.kill_sent = False
        self.failure = None
        self.retry_announced = False
        self.stream_idle, self.stream_total, self.cancel_grace = stream_idle, stream_total, cancel_grace
        self.stream = None

    def track_request(self, req):
        """Store only an opaque ID and timings; never prompt/file data.

        Watch only a confirmed text-only stream, never assistant/tool requests,
        attachments or queued actions. Cancellation is scoped by stream ID.
        """
        kind, identifier = req.get("type"), req.get("id")
        if kind in ("dialogue_send", "dialogue_retry"):
            if not isinstance(identifier, str) or not identifier or self.stream is not None:
                return False  # Refuse a second text request before it reaches the worker.
            self.stream = {"id": identifier, "start": None, "activity": None, "cancel": None}
        elif kind == "dialogue_stop" and self.stream and identifier == self.stream["id"] and self.stream["cancel"] is None:
            self.stream["cancel"] = self.clock()
        return True

    def can_retry(self):
        return self.failure is not None and (self.process is None or self.process.poll() is not None)

    def state(self):
        if self.failure:
            return {"type": "state", "phase": "error", "ready": False, "busy": False,
                    "retry_visible": True, "retry": self.can_retry(),
                    "notice": self.failure}
        return {"type": "state", "phase": "offline", "ready": False, "busy": False,
                "retry_visible": False, "retry": False, "notice": "Запускаю ядро NOVA…"}

    def start(self, command):
        if self.process is not None and self.process.poll() is None:
            return None
        if self.generation and not self.can_retry():
            return None
        # All supervisor state is accessed on the native main thread; reader only queues.
        self.generation += 1
        self.active = self.generation
        self.ready = False
        self.failure = None
        self.retry_announced = False
        self.stop_deadline = None
        self.kill_sent = False
        self.process = None
        self.stream = None
        try:
            self.process = self.factory(command, cwd=ROOT, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, text=True, encoding="utf-8")
        except OSError:
            self.active = None
            self.failure = "Не удалось запустить ядро NOVA. Попробуйте ещё раз."
            self.retry_announced = True
            return self.state()
        self.deadline = self.clock() + self.timeout
        return self.state()

    def fail(self, notice):
        if self.failure is not None:
            return None
        self.failure = notice
        self.stream = None
        self.active = None  # Invalidate buffered records before terminating.
        self.ready = False
        self.deadline = None
        if self.process is not None and self.process.poll() is None:
            self.stop_deadline = self.clock() + self.grace
            try:
                self.process.terminate()
            except OSError:
                pass  # poll() will decide whether stopping has finished.
        self.retry_announced = self.can_retry()
        return self.state()

    def receive(self, generation, value):
        if generation != self.active or self.failure is not None:
            return None
        if value is None:
            return self.fail("Ядро NOVA завершилось. Попробуйте запустить его снова.")
        if not isinstance(value, dict):
            return None
        if self.stream:
            kind = value.get("type")
            same = value.get("id") == self.stream["id"]
            if same and kind == "stream_start" and self.stream["start"] is None:
                self.stream["start"] = self.stream["activity"] = self.clock()
                if self.stream["cancel"] is not None: self.stream["cancel"] = self.clock()
            elif same and kind == "stream_delta" and self.stream["start"] is not None and value.get("text"):
                self.stream["activity"] = self.clock()
            elif same and kind == "stream_end":
                self.stream = None  # Terminal events may precede start after a preflight exception.
            elif kind == "error" and self.stream["start"] is None:
                self.stream = None  # rejected before it began; no watchdog termination
        if value.get("type") == "state" and value.get("ready") is True:
            self.ready = True
            self.deadline = None
        return value

    def tick(self):
        if self.failure is not None:
            if self.can_retry() and not self.retry_announced:
                self.retry_announced = True
                return self.state()
            if (self.process is not None and self.process.poll() is None and
                    self.stop_deadline is not None and self.clock() >= self.stop_deadline
                    and not self.kill_sent):
                self.kill_sent = True
                try:
                    self.process.kill()
                except OSError:
                    pass
            return None
        if self.process is not None and self.process.poll() is not None:
            return self.fail("Ядро NOVA завершилось. Попробуйте запустить его снова.")
        stream = self.stream
        if stream is not None and stream["start"] is not None:
            now = self.clock()
            if stream["cancel"] is not None and now - stream["cancel"] >= self.cancel_grace:
                return self.fail("Поток не подтвердил остановку. Останавливаю ядро; текст не отправляется повторно. Нажмите «Повторить запуск» после остановки.")
            if now - stream["activity"] >= self.stream_idle or now - stream["start"] >= self.stream_total:
                return self.fail("Текстовый поток завис или превысил время ожидания. Останавливаю ядро; провайдер мог получить запрос. Автоповтора нет.")
        if self.deadline is not None and self.clock() >= self.deadline:
            return self.fail("Ядро NOVA не запустилось за 45 секунд. Завершаю попытку; затем можно повторить.")
        return None


def validate(payload):
    """Only allow Studio input, never shell, network or filesystem requests."""
    if not hasattr(payload, "get"):
        return None
    kind = payload.get("type")
    if kind in ("ready", "wake", "cancel_voice", "preview", "quit", "settings", "retry", "system_dictation", "archive_new", "attachment_choose", "attachment_clear", "diagnostics", "voice_snapshot", "preferences_get", "settings_voice", "setup_get", "setup_complete", "setup_voice_test", "local_cancel", "transfer_import_choose", "transfer_cancel", "developer_project", "developer_source", "developer_copy"):
        return {"type": kind}
    if kind in ("transfer_export_prepare","transfer_import_commit"):
        from nova_studio_transfer import selected_groups
        groups=payload.get("groups")
        if not isinstance(groups,(list,tuple)):
            try:groups=list(groups)
            except (TypeError,ValueError):return None
        if not selected_groups(groups):return None
        if kind=="transfer_export_prepare":return {"type":kind,"groups":list(groups)}
        token=payload.get("token","")
        if isinstance(token,str) and len(token)==32 and all(c in "0123456789abcdef" for c in token):return {"type":kind,"groups":list(groups),"token":token}
    if kind in ("transfer_export","developer_confirm","developer_cancel"):
        token=payload.get("token","")
        if isinstance(token,str) and len(token)==32 and all(c in "0123456789abcdef" for c in token):return {"type":kind,"token":token}
    if kind=="developer_prepare":
        prompt=payload.get("prompt","")
        if isinstance(prompt,str) and 0<len(prompt.strip())<=2000:return {"type":kind,"prompt":prompt.strip()}
    if kind=="setup_model_test":
        provider=payload.get("provider","");identifier=payload.get("id","")
        if isinstance(provider,str) and 0<len(provider)<=60 and all(c in "abcdefghijklmnopqrstuvwxyz0123456789_-" for c in provider) and isinstance(identifier,str) and 0<len(identifier)<=64 and all(c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in identifier):return {"type":kind,"provider":provider,"id":identifier}
    if kind=="local_prepare":
        from nova_studio_actions import SCENARIOS
        scenario=payload.get("scenario")
        if isinstance(scenario,str) and scenario in SCENARIOS:return {"type":kind,"scenario":scenario}
    if kind=="local_confirm":
        token=payload.get("token","")
        if isinstance(token,str) and len(token)==32 and all(c in "0123456789abcdef" for c in token):return {"type":kind,"token":token}
    if kind=="preferences_save":
        from nova_studio_preferences import validate_preferences
        values=payload.get("values")
        if hasattr(values,"items"):values=dict(values)
        valid=validate_preferences(values)
        return {"type":kind,"values":valid} if valid else None
    if kind in ("stop_speech","voice_resume"):
        identifier=payload.get("id","")
        if not isinstance(identifier,str) or len(identifier)>32 or any(c not in "0123456789abcdef" for c in identifier):return None
        if kind=="voice_resume" and len(identifier)!=32:return None
        return {"type":kind,"id":identifier} if identifier else {"type":kind}
    if kind=="attachment_submit":
        identifier=payload.get("id","");token=payload.get("token","");provider=payload.get("provider","");question=payload.get("text","")
        if not all(isinstance(x,str) for x in (identifier,token,provider,question)):return None
        if not 0<len(identifier)<=64 or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in identifier):return None
        if len(token)!=32 or any(c not in "0123456789abcdef" for c in token):return None
        if not 0<len(provider)<=60 or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for c in provider):return None
        if not 0<len(question.strip())<=4000:return None
        return {"type":kind,"id":identifier,"token":token,"provider":provider,"text":question.strip()}
    if kind == "tasks_snapshot":
        return {"type":kind}
    if kind == "memory_list":
        query=payload.get("query","")
        if isinstance(query,str) and len(query)<=150:return {"type":kind,"query":query}
    if kind in ("memory_prepare","memory_pin","memory_delete"):
        identifier=payload.get("id","")
        if not isinstance(identifier,str) or len(identifier)!=64 or any(c not in "0123456789abcdef" for c in identifier):return None
        if kind=="memory_delete":
            token=payload.get("token","")
            if not isinstance(token,str) or len(token)!=32 or any(c not in "0123456789abcdef" for c in token):return None
            return {"type":kind,"id":identifier,"token":token}
        return {"type":kind,"id":identifier}
    if kind == "archive_list":
        query = payload.get("query", "")
        if isinstance(query, str) and len(query) <= 150:
            return {"type": kind, "query": query}
    if kind == "archive_open":
        value = payload.get("id")
        if isinstance(value, str) and len(value) == 32 and all(c in "0123456789abcdef" for c in value):
            return {"type": kind, "id": value}
    if kind in ("dialogue_send", "dialogue_retry", "dialogue_stop"):
        identifier=payload.get("id","")
        if not isinstance(identifier,str) or not identifier or len(identifier)>64 or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in identifier):return None
        if kind=="dialogue_stop":return {"type":kind,"id":identifier}
        provider=payload.get("provider", "")
        if not isinstance(provider,str) or len(provider)>60 or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for c in provider):return None
        if kind=="dialogue_retry":return {"type":kind,"provider":provider,"id":identifier} if provider else None
        text=payload.get("text")
        if isinstance(text,str) and 0<len(text.strip())<=4000:return {"type":kind,"text":text.strip(),"provider":provider,"id":identifier}
        return None
    if kind == "send":
        text = payload.get("text")
        if isinstance(text, str) and 0 < len(text.strip()) <= 4000:
            return {"type": kind, "text": text.strip()}
    if kind == "mute" and isinstance(payload.get("muted"), bool):
        return {"type": kind, "muted": payload["muted"]}
    return None


def install_studio_menu(app, target=None):
    """Standard Cocoa application/Edit menus; system Dictation is a normal responder action."""
    from AppKit import NSMenu, NSMenuItem, NSCommandKeyMask, NSShiftKeyMask
    menu = NSMenu.alloc().init()
    app_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("NOVA", None, "")
    menu.addItem_(app_item)
    submenu = NSMenu.alloc().initWithTitle_("NOVA")
    app_item.setSubmenu_(submenu)
    submenu.addItem_(NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Закрыть NOVA", "terminate:", "q"))
    if target is not None:
        for title, action, key in (("Показать NOVA","showNova:","n"),("Быстрый доступ в строке меню (до выхода)","toggleQuickAccess:","")):
            item=NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title,action,key)
            item.setTarget_(target)
            if key:item.setKeyEquivalentModifierMask_(NSCommandKeyMask | NSShiftKeyMask)
            submenu.addItem_(item)
    edit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Правка", None, "")
    menu.addItem_(edit_item)
    edit = NSMenu.alloc().initWithTitle_("Правка")
    edit_item.setSubmenu_(edit)
    for title, action, key in (
        ("Отменить", "undo:", "z"), ("Повторить", "redo:", "Z"),
        ("Вырезать", "cut:", "x"), ("Копировать", "copy:", "c"),
        ("Вставить", "paste:", "v"), ("Выбрать всё", "selectAll:", "a"),
        ("Начать диктовку macOS", "startDictation:", ""),
    ):
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
        if key == "Z":
            item.setKeyEquivalentModifierMask_(NSCommandKeyMask | NSShiftKeyMask)
        edit.addItem_(item)
    app.setMainMenu_(menu)


def toggle_quick_access(target, existing=None):
    """Opt-in, process-local macOS status item; never monitors keyboard events."""
    from AppKit import NSStatusBar,NSVariableStatusItemLength
    bar=NSStatusBar.systemStatusBar()
    if existing is not None:
        bar.removeStatusItem_(existing)
        return None
    item=bar.statusItemWithLength_(NSVariableStatusItemLength)
    item.button().setTitle_("NOVA")
    item.button().setTarget_(target)
    item.button().setAction_("showNova:")
    return item


def system_dictation_action(app, window, focused):
    """Ask the current macOS responder to start system Dictation.
    Does not enable Dictation, request app microphone rights or simulate a key.
    The OS owns recording, consent and recognition; this does not prove that
    recording has started.  Dispatch only from the focused user text field.
    """
    if not focused:
        return False
    try:
        if not window.isKeyWindow() or not app.targetForAction_("startDictation:"):
            return False
        return bool(app.sendAction_to_from_("startDictation:", None, None))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def read_voice_status(path, now):
    """Use a fresh allowlisted phase only, never provider errors or log text."""
    try:
        if path.stat().st_size > 8192:
            return ""
        data = json.loads(path.read_text(encoding="utf-8"))
        stamp = data.get("updated_at")
        # Managed voice writes epoch timestamps.
        if not isinstance(stamp, (float, int)) or not 0 <= now - stamp <= 10:
            return ""
        phase = data.get("state")
        return phase if phase in ("idle", "synthesizing", "speaking", "unavailable", "muted") else ""
    except (OSError, ValueError, AttributeError):
        return ""


def is_studio_document(url, expected):
    """Only the single packaged and local document can call the native bridge."""
    try:
        if not url or not url.isFileURL():
            return False
        path = url.path()
        return bool(path) and Path(path).resolve() == expected
    except (OSError, RuntimeError, TypeError, ValueError, AttributeError):
        return False


def is_studio_microphone_host(bundle, executable):
    """Do not request permissions under a generic venv/python process."""
    expected = ROOT / "NOVA AI RC3.app"
    try:
        # Validating metadata alone is not enough: a script's parent bundle
        # can declare usage strings while Python runs outside that bundle.
        if Path(bundle.bundlePath()).resolve() != expected.resolve():
            return False
        if bundle.bundleIdentifier() != "ai.cardinal.nova.studio.rc3.20261226":
            return False
        info = bundle.infoDictionary() or {}
        for key in ("NSMicrophoneUsageDescription", "NSSpeechRecognitionUsageDescription"):
            if not isinstance(info.get(key), str) or not info[key].strip():
                return False
        actual = Path(executable).resolve()
        return actual.is_relative_to(expected.resolve() / "Contents" / "MacOS")
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def main():
    if os.environ.get("NOVA_RC_MODE")!="1" or Path.cwd().resolve()!=ROOT:
        print("Запускайте только отдельный NOVA AI RC3.app.",file=sys.stderr);return 2
    if sys.platform != "darwin":
        print("NOVA Studio требует macOS. Запуск в Терминале: bash launch_nova_ai.sh --fg", file=sys.stderr)
        return 2

    smoke=os.environ.get("NOVA_RC_SMOKE")=="1"
    smoke_watchdog=smoke and os.environ.get("NOVA_RC_SMOKE_WATCHDOG")=="1"
    smoke_result={"started":False,"orb_moved":False,"compact_moved":False,"paused_static":False,"reply_visible":False,"voice_simulated":False,"snapshot":False,"welcome_snapshot":False,"settings_snapshot":False}
    smoke_done=False
    from objc import python_method
    from Foundation import NSObject, NSTimer, NSURL
    from AppKit import (NSApplication, NSApplicationActivationPolicyRegular, NSWindow,
                        NSWindowStyleMaskClosable, NSWindowStyleMaskMiniaturizable,
                        NSWindowStyleMaskResizable, NSWindowStyleMaskTitled, NSBackingStoreBuffered)
    from WebKit import WKWebView, WKWebViewConfiguration, WKUserScript, WKUserScriptInjectionTimeAtDocumentStart
    import time
    incoming = queue.Queue(maxsize=256)
    from nova_dictation_host import NativeSession, signed_helper
    helper = None if smoke else signed_helper(ROOT)
    speech_controller = request_access = None
    try:
        # Without a signed-in-app identity and privacy strings, macOS may
        # terminate an interpreter upon requesting recording permission.
        from Foundation import NSBundle
        if not smoke and is_studio_microphone_host(NSBundle.mainBundle(), sys.executable):
            from nova_studio_speech import native
            speech_controller, request_access = native(incoming.put)
    except Exception:
        pass

    class Handler(NSObject):
        worker = None
        supervisor = None
        started = False
        listening_until = 0
        permission_pending = None
        permission_generation = 0
        permission_deadline = None
        system_pending = None
        system_generation = 0
        system_deadline = None
        native_session = None
        local_plan=None
        transfer_save=None
        developer_root=None
        developer_source=None
        developer_ticket=None
        selected_attachment = None
        attachment_generation=0
        last_host_visibility=None
        native_recording = False
        voice_state = ""
        next_voice = 0

        def userContentController_didReceiveScriptMessage_(self, controller, message):
            frame = message.frameInfo()
            request = frame.request()
            if not frame.isMainFrame() or not request or not is_studio_document(request.URL(), path):
                return
            req = validate(message.body())
            if req is None:
                return
            if smoke and req["type"] not in ("ready","send","dialogue_send","dialogue_stop","voice_snapshot","stop_speech","voice_resume","retry","setup_get","setup_complete","tasks_snapshot","archive_list","diagnostics"):
                return  # QA never dispatches mic, tools, file pickers, or external commands.
            if smoke and req["type"] in ("send","dialogue_send") and (req.get("text")!="RC smoke test" or (req["type"]=="dialogue_send" and req.get("provider")!="fixture")):
                return  # The QA window accepts only its known synthetic prompt.
            if req["type"] == "ready":
                if self.started:
                    return
                self.started = True
                self.start()
            elif req["type"] == "retry":
                if self.supervisor.can_retry():
                    self.start()
            elif req["type"]=="transfer_import_choose":
                if not self.supervisor.ready:return
                from AppKit import NSOpenPanel,NSModalResponseOK
                from nova_studio_transfer import read_transfer_file
                picker=NSOpenPanel.openPanel();picker.setCanChooseDirectories_(False);picker.setCanChooseFiles_(True);picker.setAllowsMultipleSelection_(False);picker.setResolvesAliases_(False)
                picker.setMessage_("Выберите JSON NOVA. До подтверждения ничего не импортируется.")
                if picker.runModal()==NSModalResponseOK:
                    try:
                        raw=read_transfer_file(picker.URL().path()).decode("utf-8")
                        self.forward({"type":"transfer_import_prepare","raw":raw})
                    except (OSError,ValueError):
                        self.evaluate({"type":"transfer_notice","notice":"Не удалось прочитать допустимый JSON до 8 МБ."})
            elif req["type"]=="transfer_export":
                if not self.supervisor.ready or self.transfer_save is not None:return
                from AppKit import NSSavePanel,NSModalResponseOK
                picker=NSSavePanel.savePanel();picker.setNameFieldStringValue_("NOVA-transfer.json")
                picker.setMessage_("Сохраните новый локальный JSON. Существующий файл не заменяется.")
                if picker.runModal()==NSModalResponseOK:
                    self.transfer_save=(req["token"],str(picker.URL().path()))
                    self.forward(req)
            elif req["type"]=="developer_project":
                from AppKit import NSOpenPanel,NSModalResponseOK
                from nova_studio_developer import project_directory,terminal_command
                picker=NSOpenPanel.openPanel();picker.setCanChooseDirectories_(True);picker.setCanChooseFiles_(False);picker.setAllowsMultipleSelection_(False);picker.setResolvesAliases_(False)
                picker.setMessage_("Выберите папку проекта. NOVA не сканирует её содержимое.")
                if picker.runModal()==NSModalResponseOK:
                    try:
                        self.developer_root=project_directory(picker.URL().path());self.developer_source=None;self.developer_ticket=None
                        self.evaluate({"type":"developer_project","name":self.developer_root.name,"command":terminal_command(self.developer_root)})
                    except (OSError,ValueError):self.evaluate({"type":"developer_notice","notice":"Выберите обычную папку проекта."})
            elif req["type"]=="developer_copy":
                if self.developer_root is not None:
                    from AppKit import NSPasteboard,NSPasteboardTypeString
                    from nova_studio_developer import terminal_command
                    try:
                        command=terminal_command(self.developer_root);pb=NSPasteboard.generalPasteboard();pb.clearContents();pb.setString_forType_(command,NSPasteboardTypeString)
                        self.evaluate({"type":"developer_notice","notice":"Команда скопирована. Запустите её сами в Terminal."})
                    except (OSError,ValueError):self.evaluate({"type":"developer_notice","notice":"Папка проекта недоступна."})
            elif req["type"]=="developer_source":
                if self.developer_root is None:
                    self.evaluate({"type":"developer_notice","notice":"Сначала выберите папку проекта."});return
                from AppKit import NSOpenPanel,NSModalResponseOK
                from nova_studio_developer import read_source
                picker=NSOpenPanel.openPanel();picker.setCanChooseDirectories_(False);picker.setCanChooseFiles_(True);picker.setAllowsMultipleSelection_(False);picker.setResolvesAliases_(False)
                picker.setDirectoryURL_(NSURL.fileURLWithPath_(str(self.developer_root)))
                picker.setMessage_("Выберите один исходник UTF-8. До подтверждения он не отправляется.")
                if picker.runModal()==NSModalResponseOK:
                    try:
                        self.developer_source=read_source(self.developer_root,picker.URL().path());self.developer_ticket=None
                        self.evaluate({"type":"developer_source","name":self.developer_source["name"],"size":self.developer_source["size"]})
                    except (OSError,ValueError) as error:
                        self.developer_source=None;self.developer_ticket=None
                        self.evaluate({"type":"developer_source_cleared"})
                        self.evaluate({"type":"developer_notice","notice":str(error) if isinstance(error,ValueError) else "Не удалось открыть выбранный исходник."})
            elif req["type"]=="developer_prepare":
                import secrets,time
                from nova_studio_developer import build_request,unchanged
                try:
                    if self.developer_source is None or not unchanged(self.developer_source):raise ValueError("Выберите исходник заново.")
                    build_request(req["prompt"],self.developer_source)
                    token=secrets.token_hex(16)
                    self.developer_ticket=(token,time.monotonic()+120,req["prompt"],self.developer_source)
                    self.evaluate({"type":"developer_preview","token":token,"name":self.developer_source["name"],"size":self.developer_source["size"]})
                except (OSError,ValueError) as error:self.evaluate({"type":"developer_notice","notice":str(error) if isinstance(error,ValueError) else "Исходник недоступен."})
            elif req["type"]=="developer_confirm":
                import time,secrets
                from nova_studio_developer import unchanged
                ticket=self.developer_ticket;self.developer_ticket=None
                if not ticket or not secrets.compare_digest(ticket[0],req["token"]) or ticket[1]<time.monotonic() or not unchanged(ticket[3]) or not self.supervisor.ready:
                    self.evaluate({"type":"developer_notice","failed":True,"notice":"Подтверждение устарело или файл изменился."});return
                self.forward({"type":"developer_run","token":ticket[0],"prompt":ticket[2],"source":{"name":ticket[3]["name"],"text":ticket[3]["text"]}})
            elif req["type"]=="local_prepare":
                if self.local_plan is not None or not self.supervisor.ready:
                    self.evaluate({"type":"local_notice","notice":"Сначала завершите текущий сценарий."});return
                from nova_studio_actions import NativePlan,SCENARIOS
                selected=None
                scenario=req["scenario"]
                steps=SCENARIOS[scenario][1]
                if "folder" in steps or "document" in steps:
                    from AppKit import NSOpenPanel,NSModalResponseOK
                    picker=NSOpenPanel.openPanel()
                    picker.setCanChooseDirectories_("folder" in steps)
                    picker.setCanChooseFiles_("document" in steps)
                    picker.setAllowsMultipleSelection_(False)
                    picker.setResolvesAliases_(False)
                    picker.setMessage_("Выберите объект. Открытие произойдёт только после просмотра и подтверждения.")
                    if picker.runModal()!=NSModalResponseOK:
                        self.evaluate({"type":"local_notice","notice":"Выбор отменён. Ничего не открыто."});return
                    selected=picker.URL().path()
                try:self.local_plan=NativePlan(scenario,selected)
                except (OSError,ValueError):
                    self.evaluate({"type":"local_notice","notice":"Не удалось выбрать допустимый файл или папку."});return
                self.forward({"type":"local_register","scenario":scenario,"token":self.local_plan.token})
            elif req["type"]=="local_confirm":
                plan=self.local_plan
                if plan is not None and plan.approve(req["token"]):
                    self.forward({"type":"local_confirm","token":plan.token})
                else:self.evaluate({"type":"local_notice","notice":"Подтверждение устарело или уже использовано."})
            elif req["type"]=="local_cancel":
                plan=self.local_plan
                if plan is not None and not plan.confirmed:
                    self.local_plan=None
                    self.forward({"type":"local_cancel","token":plan.token})
                    self.evaluate({"type":"local_state","token":plan.token,"state":"cancelled","notice":"Сценарий отменён. Ничего не открыто."})
            elif req["type"] == "attachment_choose":
                if not self.supervisor.ready:return
                from AppKit import NSOpenPanel,NSModalResponseOK
                import secrets
                from nova_studio_attachments import load_selected
                picker=NSOpenPanel.openPanel()
                picker.setCanChooseDirectories_(False)
                picker.setCanChooseFiles_(True)
                picker.setAllowsMultipleSelection_(False)
                picker.setResolvesAliases_(False)
                picker.setMessage_("Выберите один текстовый файл, PDF или PNG/JPEG. Отправка только после Вашего подтверждения.")
                if picker.runModal()==NSModalResponseOK:
                    self.attachment_generation+=1
                    generation=self.attachment_generation
                    self.selected_attachment=None
                    self.evaluate({"type":"attachment_cleared"})
                    self.evaluate({"type":"attachment_notice","notice":"Подготавливаю выбранный файл локально…"})
                    selected=str(picker.URL().path())
                    def prepare():
                        try:
                            item=load_selected(selected);item["token"]=secrets.token_hex(16)
                            incoming.put({"type":"attachment_loaded","generation":generation,"item":item})
                        except (OSError,ValueError) as error:
                            incoming.put({"type":"attachment_loaded","generation":generation,"notice":str(error) if isinstance(error,ValueError) else "Не удалось открыть выбранный файл."})
                    threading.Thread(target=prepare,daemon=True).start()
            elif req["type"] == "attachment_clear":
                self.attachment_generation+=1
                self.selected_attachment=None
                self.evaluate({"type":"attachment_cleared"})
            elif req["type"] == "attachment_submit":
                item=self.selected_attachment
                if not item or req["token"]!=item["token"] or not self.supervisor.ready:
                    self.evaluate({"type":"stream_end","id":req["id"],"ok":False,"notice":"Выберите файл заново."})
                    return
                self.selected_attachment=None
                self.evaluate({"type":"attachment_cleared"})
                payload=dict(type="attachment_send",id=req["id"],text=req["text"],provider=req["provider"],content=item.get("text",""))
                if item.get("kind")=="image":payload["media"]={"mime":item["mime"],"encoded":item["encoded"]}
                self.forward(payload)
            elif req["type"] in ("settings","settings_voice"):
                # Only this candidate's configuration; original settings/launchd never invoked.
                from AppKit import NSWorkspace,NSAlert
                config=ROOT/".env"
                try:
                    if not config.exists():
                        fd=os.open(str(config),os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                        with os.fdopen(fd,"wb") as stream:stream.write((ROOT/"RC-CONFIG-EXAMPLE.txt").read_bytes())
                    if config.is_symlink() or not config.is_file():raise OSError()
                    alert=NSAlert.alloc().init();alert.setMessageText_("Настройки NOVA AI RC")
                    alert.setInformativeText_("Откроется только отдельный .env этой копии. Старые настройки не используются. Для применения перезапустите RC. API может расходовать квоту; локальный TTS_PROVIDER=system не требует голосового API.")
                    alert.addButtonWithTitle_("Открыть конфиг RC");alert.addButtonWithTitle_("Отмена")
                    if alert.runModal()==1000:NSWorkspace.sharedWorkspace().openFile_withApplication_(str(config),"/System/Applications/TextEdit.app")
                except OSError:self.evaluate({"type":"error","text":"Не удалось открыть отдельный конфиг RC."})
            elif req["type"] == "quit":
                window.performClose_(None)
            elif req["type"] == "system_dictation":
                if self.system_pending is not None:
                    return  # A duplicate event cannot start a second request.
                if not self.supervisor.ready or self.native_session or self.permission_pending is not None:
                    self.evaluate({"type": "system_dictation_result", "notice": "Диктовка уже запускается или NOVA не готова."})
                    return
                self.system_generation += 1
                token = self.system_generation
                self.system_pending = token
                self.system_deadline = time.monotonic() + 5
                def focused(result, error):
                    if self.system_pending != token:
                        return  # A stale WebKit callback cannot initiate dictation.
                    self.system_pending = None
                    self.system_deadline = None
                    launched = system_dictation_action(app, window, self.supervisor.ready and error is None and bool(result))
                    message = ("Запрошена диктовка macOS. Если появится индикатор записи, говорите, затем проверьте текст."
                               if launched else
                               "Диктовка macOS не запустилась. Используйте настроенное сочетание клавиш или включите её в Системных настройках → Клавиатура → Диктовка.")
                    self.evaluate({"type": "system_dictation_result", "notice": message})
                view.evaluateJavaScript_completionHandler_(
                    "document.activeElement !== null && document.activeElement.id === 'input'", focused)
            elif req["type"] in ("wake", "cancel_voice"):
                if not self.supervisor.ready and req["type"] == "wake":
                    self.evaluate({"type": "speech_end", "notice": "Ядро NOVA не готово."})
                    return
                if helper:
                    if self.native_session:
                        self.native_session.cancel()
                    elif req["type"] == "wake":
                        try:
                            self.native_session = NativeSession(helper)
                            self.native_recording = False
                            self.evaluate({"type": "state", "phase": "voice_pending", "notice": "Открываю диктовку; macOS может спросить разрешение."})
                        except OSError:
                            self.evaluate({"type": "speech_end", "notice": "Не удалось открыть помощник диктовки."})
                    else:
                        self.evaluate({"type": "speech_end", "notice": "Диктовка уже завершена."})
                elif not speech_controller:
                    self.evaluate({"type": "speech_end", "notice": "Диктовка недоступна в этой сборке. Используйте текстовый ввод."})
                elif req["type"] == "cancel_voice":
                    if speech_controller.engine:
                        speech_controller.stop()
                    self.listening_until = 0
                    self.permission_pending = None
                    self.permission_deadline = None
                    self.permission_generation += 1
                    self.evaluate({"type": "speech_end", "notice": "Диктовка отменена."})
                elif speech_controller.engine:
                    self.listening_until = 0
                    speech_controller.stop(keep=True)
                elif self.permission_pending is None:
                    self.permission_generation += 1
                    self.permission_pending = self.permission_generation
                    self.permission_deadline = time.monotonic() + 45
                    self.evaluate({"type": "state", "phase": "voice_pending", "notice": "Проверяю разрешения macOS."})
                    try:
                        request_access(self.permission_generation)
                    except Exception:
                        self.permission_pending = None
                        self.permission_deadline = None
                        self.evaluate({"type": "speech_end", "notice": "Не удалось запросить разрешение на диктовку."})
            elif self.supervisor.ready and self.worker and self.worker.poll() is None:
                self.forward(req)

        @python_method
        def forward(self,req):
            if self.worker and self.worker.poll() is None:
                if not self.supervisor.track_request(req):
                    self.evaluate({"type":"stream_end","id":req.get("id",""),"ok":False,"notice":"Другой текстовый запрос ещё обрабатывается. Новый не отправлен."})
                    return
                try:
                    self.worker.stdin.write(json.dumps(req, ensure_ascii=True) + "\n")
                    self.worker.stdin.flush()
                except OSError:
                    event = self.supervisor.fail("Ядро NOVA остановилось. Попробуйте снова.")
                    if event:self.evaluate(event)

        @python_method
        def start(self):
            event = self.supervisor.start([sys.executable, "-B", "-u", str(ROOT / ("nova_rc_smoke_worker.py" if smoke else "nova_studio_runtime.py"))])
            if event is None:
                return
            self.worker = self.supervisor.process
            self.evaluate(event)
            if self.worker is not None:
                threading.Thread(target=self.read, args=(self.worker, self.supervisor.generation),
                                 daemon=True).start()

        @python_method
        def read(self, worker, generation):
            try:
                for line in worker.stdout:
                    try:
                        value = json.loads(line)
                        if isinstance(value, dict):
                            incoming.put((generation, value))
                    except ValueError:
                        pass
            except (OSError, UnicodeError):
                pass
            finally:
                incoming.put((generation, None))

        @python_method
        def finish_smoke(self):
            nonlocal smoke_done
            if smoke_done:return
            smoke_done=True
            try:
                output=Path(os.environ["NOVA_RC_SMOKE_OUTPUT"])
                (output/"smoke-result.json").write_text(json.dumps(smoke_result,ensure_ascii=False,indent=2))
            except OSError:pass
            from AppKit import NSEvent,NSEventTypeApplicationDefined
            window.orderOut_(None);app.stop_(None)
            e=NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(NSEventTypeApplicationDefined,(0,0),0,0,0,None,0,0,0)
            app.postEvent_atStart_(e,False)

        def smokeTimeout_(self,timer):
            if smoke and not smoke_done:self.finish_smoke()

        def smokeCheck_(self,timer):
            if smoke_done:return
            js="JSON.stringify({orb_moved:!!window.__rcOrbMoved,compact_moved:!!window.__rcCompactMoved,paused_static:!!window.__rcPausedStatic,reply_visible:document.getElementById('log').innerText.includes('Синтетический ответ RC'),voice_simulated:!!window.__rcVoiceSeen,render_diagnostics:{hidden:document.hidden,hostVisible:hostVisible,motion:document.getElementById('motion').getAttribute('aria-pressed'),drawCount:window.__rcDrawCount,canvasLength:document.getElementById('orb').toDataURL().length,errors:window.__rcErrors,context:!!ctx}})"
            def checked(result,error):
                try:
                    values=json.loads(str(result)) if not error else {}
                    for key in ("orb_moved","compact_moved","paused_static","reply_visible","voice_simulated"):smoke_result[key]=bool(values.get(key))
                    smoke_result["render_diagnostics"]=values.get("render_diagnostics",{})
                    smoke_result["native_occlusion_visible"]=self.last_host_visibility
                except (ValueError,TypeError):pass
                def captured(img,error):
                    try:
                        from AppKit import NSBitmapImageRep,NSBitmapImageFileTypePNG
                        if img and not error:
                            rep=NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
                            data=rep.representationUsingType_properties_(NSBitmapImageFileTypePNG,{})
                            smoke_result["snapshot"]=bool(data.writeToFile_atomically_(str(Path(os.environ["NOVA_RC_SMOKE_OUTPUT"])/"NOVA-RC-Native.png"),True))
                    except Exception:pass
                    # Capture preferences with synthetic values only. No user state is read.
                    def settings_ready(result,error):
                        def settings_captured(img2,error2):
                            try:
                                from AppKit import NSBitmapImageRep,NSBitmapImageFileTypePNG
                                if img2 and not error2:
                                    rep=NSBitmapImageRep.imageRepWithData_(img2.TIFFRepresentation())
                                    data=rep.representationUsingType_properties_(NSBitmapImageFileTypePNG,{})
                                    smoke_result["settings_snapshot"]=bool(data.writeToFile_atomically_(str(Path(os.environ["NOVA_RC_SMOKE_OUTPUT"])/"NOVA-RC2-Settings.png"),True))
                            except Exception:pass
                            self.finish_smoke()
                        view.takeSnapshotWithConfiguration_completionHandler_(None,settings_captured)
                    view.evaluateJavaScript_completionHandler_("document.getElementById('preferences').click();window.novaReceive({type:'preferences',available:true,values:{style:'neutral',tone:'professional',archive:false,context:false}});document.getElementById('workspace-close').blur();",settings_ready)
                view.takeSnapshotWithConfiguration_completionHandler_(None,captured)
            view.evaluateJavaScript_completionHandler_(js,checked)

        def smokeWelcome_(self,timer):
            def captured(img,error):
                try:
                    from AppKit import NSBitmapImageRep,NSBitmapImageFileTypePNG
                    if img and not error:
                        rep=NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
                        data=rep.representationUsingType_properties_(NSBitmapImageFileTypePNG,{})
                        smoke_result["welcome_snapshot"]=bool(data.writeToFile_atomically_(str(Path(os.environ["NOVA_RC_SMOKE_OUTPUT"])/"NOVA-RC-Sphere.png"),True))
                except Exception:pass
            view.takeSnapshotWithConfiguration_completionHandler_(None,captured)

        def watchdogRestart_(self,timer):
            # QA only: simulate the user's explicit restart after worker exit.
            view.evaluateJavaScript_completionHandler_("window.__watchdogRetry=!document.getElementById('retry').disabled&&window.__watchdogFailed;if(window.__watchdogRetry)document.getElementById('retry').click();",None)

        def watchdogCheck_(self,timer):
            script="""JSON.stringify((()=>{const button=document.getElementById('restore-question');const recoverable=!button.hidden&&!button.disabled;const old=document.getElementById('input').value;if(recoverable)button.click();return {failed:window.__watchdogFailed,retry:window.__watchdogRetry,ready:ready,recoverable:recoverable,restored:document.getElementById('input').value==='RC smoke test'&&!old,partial:document.getElementById('log').innerText.includes('Синтетический частичный ответ.'),marked:document.getElementById('log').innerText.includes('Ответ прерван'),one_request:document.querySelectorAll('.message-user').length===1&&!activeStreamId,errors:window.__rcErrors};})())"""
            def checked(result,error):
                try:smoke_result["watchdog"]=json.loads(str(result)) if not error else {}
                except (ValueError,TypeError):smoke_result["watchdog"]={}
                smoke_result["generation"]=self.supervisor.generation
                def captured(img,error):
                    try:
                        from AppKit import NSBitmapImageRep,NSBitmapImageFileTypePNG
                        if img and not error:
                            rep=NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
                            data=rep.representationUsingType_properties_(NSBitmapImageFileTypePNG,{})
                            smoke_result["snapshot"]=bool(data.writeToFile_atomically_(str(Path(os.environ["NOVA_RC_SMOKE_OUTPUT"])/"NOVA-RC3-Recovery.png"),True))
                    except Exception:pass
                    self.finish_smoke()
                view.takeSnapshotWithConfiguration_completionHandler_(None,captured)
            view.evaluateJavaScript_completionHandler_(script,checked)

        @python_method
        def begin_smoke(self):
            if smoke_result["started"]:return
            smoke_result["started"]=True
            # A locked/occluded desktop cannot establish visible real-user animation.
            # Exercise the actual WK renderer with a labelled synthetic visibility signal instead.
            try:
                from AppKit import NSWindowOcclusionStateVisible
                actual_visible=bool(window.isVisible() and not window.isMiniaturized() and (window.occlusionState()&NSWindowOcclusionStateVisible))
            except Exception:actual_visible=False
            smoke_result["host_visibility_simulated"]=not actual_visible
            if not actual_visible:view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'host_visibility',visible:true});",None)
            if smoke_watchdog:
                script="""window.__watchdogFailed=false;window.__watchdogRestored=false;const receiveWatchdog=window.novaReceive;window.novaReceive=(m)=>{receiveWatchdog(m);if(m?.type==='state'&&m.ready===false&&String(m.notice).includes('поток завис'))window.__watchdogFailed=true;};setTimeout(()=>{const m=document.getElementById('dialogue-mode');m.value='dialogue';m.dispatchEvent(new Event('change'));const p=document.getElementById('dialogue-provider');p.value='fixture';p.dispatchEvent(new Event('change'));const f=document.getElementById('input');f.value='RC smoke test';f.dispatchEvent(new Event('input'));document.getElementById('form').requestSubmit();},700);"""
                view.evaluateJavaScript_completionHandler_(script,None)
                NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(5,self,"watchdogRestart:",None,False)
                NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(8,self,"watchdogCheck:",None,False)
                return
            script="""window.__rcDrawCount=0;const oldDrawRC=draw;draw=function(t){window.__rcDrawCount++;return oldDrawRC(t);};window.__rcVoiceSeen=false;const oldReceive=window.novaReceive;window.novaReceive=(m)=>{if(m?.type==='playback'&&m.state==='speaking')window.__rcVoiceSeen=true;oldReceive(m);};if(document.getElementById('motion').getAttribute('aria-pressed')==='true')document.getElementById('motion').click();setTimeout(()=>window.__rcA=document.getElementById('orb').toDataURL(),250);setTimeout(()=>{window.__rcOrbMoved=window.__rcA!==document.getElementById('orb').toDataURL();const m=document.getElementById('dialogue-mode');m.value='dialogue';m.dispatchEvent(new Event('change'));const p=document.getElementById('dialogue-provider');p.value='fixture';p.dispatchEvent(new Event('change'));const f=document.getElementById('input');f.value='RC smoke test';f.dispatchEvent(new Event('input'));document.getElementById('form').requestSubmit();},1200);window.__rcCompactSamples=[];const compactTimer=setInterval(()=>{const e=document.getElementById('orb');if(document.getElementById('chat').classList.contains('has-messages')&&e.getBoundingClientRect().width<=52&&!window.__rcCompactMoved){const sample=e.toDataURL();if(window.__rcCompactSamples.some(x=>x!==sample))window.__rcCompactMoved=true;else if(!window.__rcCompactSamples.length)window.__rcCompactSamples.push(sample);}},220);setTimeout(()=>{clearInterval(compactTimer);document.getElementById('motion').click();},4100);setTimeout(()=>window.__rcPauseA=document.getElementById('orb').toDataURL(),4400);setTimeout(()=>{window.__rcPausedStatic=window.__rcPauseA===document.getElementById('orb').toDataURL();},5000);"""
            view.evaluateJavaScript_completionHandler_(script,None)
            NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(.7,self,"smokeWelcome:",None,False)
            NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(6.1,self,"smokeCheck:",None,False)

        @python_method
        def evaluate(self, value):
            if value.get("type")=="transfer_payload":
                pending=self.transfer_save;self.transfer_save=None
                if pending is None or pending[0]!=value.get("token"):return
                from nova_studio_transfer import write_exclusive
                try:
                    write_exclusive(pending[1],value.get("data"))
                    value={"type":"transfer_notice","notice":"Новый JSON сохранён локально. Он может содержать личный текст; храните его приватно."}
                except (OSError,ValueError):
                    value={"type":"transfer_notice","notice":"Не удалось сохранить новый файл. Существующие файлы не заменены."}
            elif value.get("type")=="transfer_notice":
                self.transfer_save=None
            if value.get("type")=="local_registered":
                plan=self.local_plan
                if plan is None or value.get("token")!=plan.token:return
                if value.get("ok"):
                    value={"type":"local_preview",**plan.preview()}
                else:
                    self.local_plan=None
                    value={"type":"local_notice","notice":value.get("notice","Сценарий недоступен.")}
            elif value.get("type")=="local_execute":
                plan=self.local_plan
                if plan is None or value.get("token")!=plan.token:return
                from nova_studio_actions import CocoaWorkspace
                result=plan.execute(value.get("token"),value.get("index"),CocoaWorkspace())
                if result is not None:self.forward({"type":"local_result","token":plan.token,"index":value["index"],"accepted":result})
                return
            elif value.get("type")=="local_state":
                if self.local_plan and value.get("token")==self.local_plan.token and value.get("state") in ("complete","failed","expired","cancelled"):
                    self.local_plan.finished=True
                    self.local_plan=None
            if value.get("type")=="playback":
                fingerprint=(value.get("state"),value.get("id"),value.get("can_resume"),value.get("reason"))
                if self.voice_state==fingerprint:return
                self.voice_state=fingerprint
            if value.get("ready"):
                self.last_host_visibility=None
                value["voice"] = bool(helper or (speech_controller and speech_controller.supported()))
                value["dictation_mode"] = "helper" if helper else "native" if value["voice"] else "system"
            if value.get("ready") is False:
                self.local_plan=None
                self.transfer_save=None
                self.developer_source=None
                self.developer_ticket=None
                self.selected_attachment=None
                self.attachment_generation+=1
                self.permission_pending = None
                self.permission_deadline = None
                self.permission_generation += 1
                self.system_pending = None
                self.system_deadline = None
                self.system_generation += 1
                if self.native_session:
                    self.native_session.cancel()
                if speech_controller and speech_controller.engine:
                    speech_controller.stop()
            if value.get("ready") and not value.get("voice") and "notice" not in value:
                value["notice"] = ""
            if value.get("ready") and "notice" not in value:
                value["notice"] = ""
            # JSON escapes arbitrary runtime content instead of treating it as code.
            view.evaluateJavaScript_completionHandler_(
                "window.novaReceive(" + json.dumps(value, ensure_ascii=True) + ")", None)
            if smoke and value.get("ready") is True:self.begin_smoke()

        def tick_(self, timer):
            # NSWindow occlusion is the host-side truth when WebKit's page
            # visibility reports hidden. Do not animate a minimized/occluded view.
            try:
                from AppKit import NSWindowOcclusionStateVisible
                visible=bool(window.isVisible() and not window.isMiniaturized() and (window.occlusionState()&NSWindowOcclusionStateVisible))
            except Exception:visible=False
            if visible!=self.last_host_visibility:
                self.last_host_visibility=visible
                self.evaluate({"type":"host_visibility","visible":visible}) if not (smoke and smoke_result.get("host_visibility_simulated")) else None
            if self.native_session:
                result = self.native_session.poll()
                if result is not None:
                    phase, text = result
                    self.native_session.close()
                    self.native_session = None
                    notices = {
                        "permission_denied": "Нет разрешения на микрофон или распознавание.",
                        "local_unavailable": "Локальное распознавание русского недоступно на этом Mac.",
                        "cancelled": "Диктовка отменена.",
                        "timeout": "Диктовка не завершилась.",
                        "no_speech": "Речь не разобрана. Попробуйте ещё раз.",
                    }
                    event = {"type": "speech_end", "notice": notices.get(phase, "Диктовка недоступна.")}
                    if phase == "ok" and text:
                        event.update(text=text, notice="Проверьте текст перед отправкой.")
                    self.evaluate(event)
                elif not self.native_recording and self.native_session.recording():
                    self.native_recording = True
                    self.evaluate({"type": "state", "phase": "listening", "notice": "Говорите. Для отмены нажмите кнопку ещё раз."})
            for _ in range(32):
                try:
                    event = incoming.get_nowait()
                    if isinstance(event, tuple):
                        generation, value = event
                        value = self.supervisor.receive(generation, value)
                        if value is not None:
                            self.evaluate(value)
                        continue
                    if event["type"]=="attachment_loaded":
                        if self.attachment_generation==event["generation"] and self.supervisor.ready:
                            item=event.get("item")
                            if item:
                                self.selected_attachment=item
                                public={k:item[k] for k in ("name","size","token","kind","width","height","pages","text_pages","preview") if k in item}
                                self.evaluate({"type":"attachment_selected",**public})
                            else:self.evaluate({"type":"attachment_notice","notice":event.get("notice","Файл не прочитан.")})
                    elif event["type"] == "speech_permission":
                        if self.permission_pending is not None and event.get("token") == self.permission_pending:
                            self.permission_pending = None
                            self.permission_deadline = None
                            if event["granted"] and self.supervisor.ready:
                                try:
                                    speech_controller.start()
                                    self.listening_until = time.monotonic() + 14
                                except Exception:
                                    speech_controller.stop()
                                    self.evaluate({"type": "speech_end", "notice": "Не удалось начать диктовку."})
                            else:
                                self.evaluate({"type": "speech_end", "notice": "Нет разрешения на микрофон или распознавание."})
                    elif event["type"] == "mic_level":
                        if speech_controller and speech_controller.engine and event.get("token") == speech_controller.generation:
                            self.evaluate({"type":"mic_level", "level":event.get("level",0)})
                    elif event["type"] == "speech_result":
                        if event["token"] == speech_controller.generation:
                            self.listening_until = 0
                            speech_controller.stop(keep=True)
                    else:
                        self.evaluate(event)
                except queue.Empty:
                    break
            event = self.supervisor.tick()
            if event is not None:
                self.evaluate(event)
            now = time.monotonic()
            if self.permission_deadline is not None and now >= self.permission_deadline:
                self.permission_pending = None
                self.permission_deadline = None
                self.permission_generation += 1
                self.evaluate({"type": "speech_end", "notice": "Ожидание разрешения завершилось. Попробуйте ещё раз."})
            if self.system_deadline is not None and now >= self.system_deadline:
                self.system_pending = None
                self.system_deadline = None
                self.system_generation += 1
                self.evaluate({"type": "system_dictation_result", "notice": "Диктовка macOS не ответила. Попробуйте системное сочетание клавиш."})
            if now >= self.next_voice and self.supervisor.ready:
                self.next_voice=now+.40
                self.forward({"type":"voice_snapshot"})
            if speech_controller and speech_controller.engine and now > self.listening_until:
                self.listening_until = 0
                speech_controller.stop(keep=True)

        def webView_decidePolicyForNavigationAction_decisionHandler_(self, web, action, callback):
            url = action.request().URL()
            callback(1 if is_studio_document(url, path) else 0)

        status_item = None
        def showNova_(self, sender):
            if window.isMiniaturized():window.deminiaturize_(None)
            window.makeKeyAndOrderFront_(None)
            app.activateIgnoringOtherApps_(True)

        def toggleQuickAccess_(self, sender):
            self.status_item=toggle_quick_access(self,self.status_item)
            if hasattr(sender,"setState_"):sender.setState_(1 if self.status_item else 0)

        def applicationShouldTerminateAfterLastWindowClosed_(self, app):
            return True

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    handler = Handler.alloc().init()
    install_studio_menu(app, handler)
    handler.supervisor = StudioProcess(stream_idle=2.2,stream_total=5,cancel_grace=1.2) if smoke_watchdog else StudioProcess()
    app.setDelegate_(handler)
    config = WKWebViewConfiguration.alloc().init()
    if smoke:
        config.userContentController().addUserScript_(WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_("window.__rcErrors=[];window.addEventListener('error',e=>window.__rcErrors.push(String(e.message)));",WKUserScriptInjectionTimeAtDocumentStart,True))
    config.userContentController().addScriptMessageHandler_name_(handler, "nova")
    path = (ROOT / "nova_studio.html").resolve()
    view = WKWebView.alloc().initWithFrame_configuration_(((0, 0), (1280, 800) if smoke else (985, 690)), config)
    view.setNavigationDelegate_(handler)
    style = (NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable |
             NSWindowStyleMaskResizable | NSWindowStyleMaskTitled)
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        ((0, 0), (1280, 800) if smoke else (985, 690)), style, NSBackingStoreBuffered, False,
    )
    window.setMinSize_((390, 430))
    window.setTitle_("NOVA AI RC3 · Synthetic QA" if smoke else "NOVA AI 1.0 RC3")
    window.setContentView_(view)
    window.center()
    url = NSURL.fileURLWithPath_(str(path))
    view.loadFileURL_allowingReadAccessToURL_(url, url)
    timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
        .07, handler, "tick:", None, True,
    )
    window.makeKeyAndOrderFront_(None)
    app.activateIgnoringOtherApps_(True)
    if smoke:NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(12,handler,"smokeTimeout:",None,False)
    try:
        app.run()
    finally:
        timer.invalidate()
        if handler.native_session:
            handler.native_session.close()
        if speech_controller:
            speech_controller.stop()
        worker = handler.worker
        if worker and worker.poll() is None:
            worker.stdin.close()
            try:
                worker.wait(timeout=2)
            except subprocess.TimeoutExpired:
                worker.terminate()
    if smoke_watchdog:
        w=smoke_result.get("watchdog",{})
        return 0 if all(w.get(k) for k in ("failed","retry","ready","recoverable","restored","partial","marked","one_request")) and not w.get("errors") and smoke_result.get("generation")==2 and smoke_result.get("snapshot") else 1
    return (0 if all(smoke_result.get(k) for k in ("started","orb_moved","compact_moved","paused_static","reply_visible","voice_simulated","snapshot","welcome_snapshot","settings_snapshot")) else 1) if smoke else 0


if __name__ == "__main__":
    sys.exit(main())
