"""Conservative Russian command grammar for the text and voice runtime.

Only the user's utterance enters this module. Never interpret a note, a search
result or an LLM answer as another command. Unknown intents stay with the
existing planner; an ambiguous command is not permission to guess a target.
"""
from __future__ import annotations
import os

import json
from pathlib import Path
import re
import time

from core.build_diagnostics import is_build_question, latest_build_answer
from core.confirmations import ConfirmationManager
from core.file_lock import file_lock
from core.permissions import ConfirmationRequired
from core.secure_write import secure_write_json

# Skip the older substring-based shortcuts, not the policy or planner.
PLAN = object()
OFFLINE = (
    "Сейчас я работаю локально. Для свободных запросов подключите модель "
    "в настройках. Уже можно спросить «Что с последней сборкой?», "
    "«Сколько места на диске?» или сказать «Создай заметку: купить кофе»."
)
_PREFIX = re.compile(
    r"^(?:эй|нова(?: эй ай| аи)?|nova(?: ai)?|джарвис|слушай|пожалуйста|"
    r"будь добр[а]?|будь любез(?:ен|на)|можешь(?: ли ты)?|можно тебя попросить|"
    r"не мог(?:ла)? бы ты|сказать|не подскажешь|подскажи(?:те)?(?: мне)?|скажи(?:те)?(?: мне)?)"
    r"(?:[\s,:—-]+|$)", re.I,
)
_APP = {
    "сафари": "Safari", "safari": "Safari", "хром": "Google Chrome",
    "chrome": "Google Chrome", "google chrome": "Google Chrome", "гугл хром": "Google Chrome",
    "телеграм": "Telegram", "телеграмм": "Telegram", "telegram": "Telegram",
    "тг": "Telegram", "терминал": "Terminal", "terminal": "Terminal",
    "finder": "Finder", "файндер": "Finder", "vs code": "Visual Studio Code",
    "вс код": "Visual Studio Code", "visual studio code": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "опенкод": "OpenCode", "opencode": "OpenCode",
}
_SITES = {
    "ютуб": "https://youtube.com", "youtube": "https://youtube.com",
    "гитхаб": "https://github.com", "github": "https://github.com",
    "telegram web": "https://web.telegram.org", "телеграм веб": "https://web.telegram.org",
    "gmail": "https://mail.google.com", "chatgpt": "https://chatgpt.com",
}
# Full matches only: e.g. «дата сдачи» is not the date on this computer.
_FACTS = {
    "system.time": r"(?:(?:который|сколько) (?:сейчас )?час(?:ов)?|сколько (?:сейчас )?времени|"
                   r"время|назови время|какое (?:сейчас )?время|покажи время|точное время)(?: сейчас)?",
    "system.date": r"(?:какое (?:сегодня )?число|какая (?:сегодня )?дата|какое число сегодня|"
                   r"какая дата сегодня|сегодня какое число|сегодняшняя дата|назови дату|дата|покажи дату)",
    "system.disk": r"(?:(?:сколько |покажи |проверь )?(?:осталось )?(?:свободного )?мест[ао]"
                   r"(?: осталось| свободно)? на диске(?: осталось| свободно)?|сколько свободно на диске)",
    "system.battery": r"(?:батарея|заряд(?: батареи| аккумулятора)?|какой (?:сейчас )?заряд(?: батареи)?|"
                      r"(?:сколько|покажи|проверь) (?:осталось )?(?:заряд[а]?|процентов(?: заряда)?)"
                      r"(?: осталось)?(?: на (?:маке|ноутбуке))?|на сколько заряжен (?:мак|ноутбук))",
}
_BUILD = (
    r"(?:почему|из-за чего) (?:последняя )?(?:сборка|билд) (?:упал[а]?|сломал[а]?сь|"
    r"не собрал[а]?сь|завалил[а]?сь|не прош[её]?л[а]?|провалил[а]?сь)|"
    r"(?:что|как дела) (?:там )?(?:с|по) (?:последн(?:ей|им|ему) )?(?:сборк(?:е|ой)|билд(?:ом|у))|"
    r"(?:покажи|проверь|разбери|объясни|посмотри) (?:мне )?(?:последнюю сборку|последний билд|"
    r"(?:результат|ошибки?|причину падения) (?:последней )?сборки)|"
    r"(?:где|в ч[её]м) (?:была )?(?:ошибка|проблема) (?:в|при) (?:последней )?сборке"
)
_NOTE = re.compile(
    r"^(?:(?:сделай|создай|добавь|запиши|заведи|оставь|сохрани)(?: мне)? (?:новую )?заметку|"
    r"(?:запиши|добавь|сохрани|занеси)(?: мне)? в (?:мои )?заметки|заметка)(?=$|[\s:,—-])"
    r"[ \t,:—-]*(.*)$", re.I | re.S,
)
_NOTE_READ = re.compile(
    r"(?:(?:покажи|прочитай|открой|прочти)(?: мне)? (?:мои |последние )?заметки|"
    r"мои заметки|что (?:у меня )?в заметках|(?:покажи|прочитай|прочти) последнюю заметку|"
    r"(?:найди|поищи) в заметках(?: (.+))?)", re.I,
)
_OPEN = re.compile(r"(?:открой(?:те)?|открыть|запусти(?:те)?|запустить|включи)(?: мне)?(?: (?:приложение|программу|сайт))?(?: (.+))?")
_SEARCH = re.compile(
    r"^(?:погугли|загугли|(?:найди|поищи|посмотри|найти|искать)(?: мне)? "
    r"(?:в интернете|в сети|в инете|в гугле|в google))(?=$|[\s:,])[\s:,]*(.*)$", re.I | re.S,
)
_SEPARATOR = re.compile(
    r"\s*(?:;|,?\s+(?:(?:а |и )?(?:потом|затем|после этого)|и)|,)\s*"
    r"(?=(?:скажи|покажи|сколько|какой|какое|какая|который|что с|где|почему|проверь|открой|"
    r"запусти|запиши|включи|выключи|перезагрузи|заблокируй|узнай|расскажи|назови|добавь|"
    r"найди|поищи|прочитай|нажми|отправь|напиши|дату|время|заряд|место|удали|запомни)\b)", re.I,
)
_NEGATIVE = re.compile(r"\b(?:не (?:надо|нужно|стоит|хочу|смей|открывай|открой|запускай|запусти|"
                       r"делай|удаляй|ищи|проверяй|нажимай|отправляй|показывай|включай|выключай|"
                       r"вводи|записывай|сохраняй|трогай|блокируй)|отмена|передумал[а]?)\b")
_SENSITIVE = re.compile(r"\b(?:парол[ьяеи]|паролей|токен[аы]?|секретный ключ|api[ _-]?key|"
                        r"код (?:из смс|подтверждения)|номер карты|реквизиты|ключ доступа|sk-[\w-]{12,})\b", re.I)


def _trim(text: str) -> str:
    result = text.strip()
    for _ in range(5):
        clean = _PREFIX.sub("", result)
        if clean == result:
            break
        result = clean
    return result


def _normal(text: str) -> str:
    clean = " ".join(_trim(text).casefold().split()).strip(" .?!,")
    clean = re.sub(r"^([а-яё]+),? пожалуйста,? ", r"\1 ", clean)
    return re.sub(r"[, ]+пожалуйста$", "", clean)


def claims_completion(text: str) -> bool:
    """Do not treat an ungrounded model acknowledgement as an action receipt."""
    return isinstance(text, str) and bool(re.match(
        r"^(?:сэр[,! ]+)?(?:я )?(?:готово|сделано|выполнено|успешно выполнено|отправил[а]?|"
        r"запустил[а]?|открыл[а]?|сохранил[а]?|удалил[а]?|сообщение отправлено|"
        r"файл удал[её]н|приложение открыто)\b", text.strip(), re.I))


def private_turn(text: str) -> bool:
    return bool(_NOTE.match(_trim(text)) or _NOTE_READ.fullmatch(_normal(text))
                or _SENSITIVE.search(text))


def _fact(text: str):
    clean = _normal(text)
    clean = re.sub(r"^(?:посмотри|проверь|объясни),? (?=почему |что с |где )", "", clean)
    if is_build_question(clean) or re.fullmatch(_BUILD, clean):
        return "build"
    for tool, pattern in _FACTS.items():
        if re.fullmatch(pattern, clean):
            return tool
    return None


def _notes(content: str = "", query: str = "", last: bool = False) -> str:
    """Fixed private path, bounded storage, no eviction, no model tool."""
    folder = Path(os.environ["NOVA_RC_STORAGE"]) / "notes" if os.environ.get("NOVA_RC_STORAGE") else Path(__file__).resolve().parents[1] / "private-rc" / "notes"
    path = folder / "notes.json"
    try:
        if folder.is_symlink() or path.is_symlink():
            raise ValueError
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with file_lock(str(path)):
            notes = []
            if path.exists():
                if not path.is_file() or path.stat().st_size > 2_000_000:
                    raise ValueError
                notes = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(notes, list) or not all(isinstance(n, str) for n in notes):
                    raise ValueError
            if content:
                if len(notes) >= 500 or len(content) > 2000:
                    return "Не сохранено: лимит 500 заметок, до 2000 символов в каждой."
                notes.append(content)
                if len(json.dumps(notes, ensure_ascii=False, indent=2).encode()) > 2_000_000:
                    return "Не сохранено: хранилище заметок заполнено."
                secure_write_json(path, notes)
                return "Заметка сохранена на этом компьютере."
            matches = [n for n in reversed(notes) if query.casefold() in n.casefold()]
            if not matches:
                return "Совпадений в заметках нет." if query else "Заметок пока нет."
            if last:
                return matches[0]
            return f"Заметок: {len(matches)}. Последние:\n" + "\n".join(matches[:5])
    except (OSError, ValueError, RecursionError):
        return "Не удалось открыть хранилище заметок. Файл не перезаписывал."


class CommandLanguage:
    """One bounded follow-up per session; no reusable permissions."""
    def __init__(self):
        self.slot = None
        self.pending = ConfirmationManager()

    @property
    def private(self):
        return self.pending.pending is not None or bool(self.slot and self.slot[0] == "note")

    def _ask(self, slot, question):
        self.slot = (slot, time.monotonic())
        return question

    def _note_action(self, router, args, confirmed=False):
        write = bool(args.get("content"))
        try:
            router.registry.policy.check("FILE_WRITE" if write else "FILE_READ", confirmed=confirmed)
        except ConfirmationRequired:
            preview = "Сохраню текст в локальных заметках." if write else "Прочитаю локальные заметки."
            return self.pending.request("local.notes", args, preview)
        except PermissionError:
            return "Доступ к заметкам запрещён в настройках."
        return _notes(**args)

    @staticmethod
    def _call(router, name, **args):
        registry = router.registry
        if name not in registry.names():
            return "Инструмент недоступен. Действие не выполнено."
        try:
            registry.policy.check(registry.get(name).required_permission)
        except ConfirmationRequired:
            return router._ask_confirmation(name, args)
        except PermissionError:
            return "Доступ запрещён в настройках. Действие не выполнено."
        result = registry.call_result(name, **args)
        if not result.ok:
            return "Не удалось выполнить команду. Проверьте доступность приложения или сервиса."
        return result.result.strip() or "Нет результата. Подтвердить выполнение не удалось."

    def handle(self, router, text):
        if self.pending.pending is not None:
            decision = self.pending.resolve(text.strip(" .!?"))
            if decision is True:
                pending = self.pending.take()
                if pending is not None:
                    return self._note_action(router, pending.arguments, confirmed=True)
            self.pending.clear()
            return "Операция с заметками отменена."
        previous, self.slot = self.slot, None
        raw = _trim(text)
        clean = _normal(text)
        if previous and previous[0] == "note" and time.monotonic() - previous[1] >= 90:
            return "Время ввода истекло. Начните заново: «Создай заметку»."
        if previous and time.monotonic() - previous[1] < 90:
            if clean in {"отмена", "не надо", "нет", "отмени", "передумал"}:
                return "Отменено."
            if previous[0] == "app" and clean in _APP:
                return self._call(router, "applications.open", app_name=_APP[clean])
            if previous[0] == "note":
                if clean in {"да", "ок", "ага"} or not raw:
                    return self._ask("note", "Какой текст записать?")
                return self._note_action(router, {"content": text.strip()})

        note = _NOTE.match(raw)
        if note:
            content = note.group(1).strip()
            if not content.strip(" .!?"):
                return self._ask("note", "Что записать в заметку? Для отмены скажите «отмена».")
            return self._note_action(router, {"content": content})
        read = _NOTE_READ.fullmatch(clean)
        if read:
            if clean.endswith("в заметках") and clean.startswith(("найди", "поищи")):
                return "Что искать? Скажите «Найди в заметках» и добавьте тему."
            return self._note_action(router, {"query": read.group(1) or "", "last": "последнюю" in clean})
        if _NEGATIVE.search(clean):
            return "Ничего не выполняю. Если нужна другая команда, скажите её отдельно."
        if clean in {"что ты умеешь", "что можно попросить", "помощь", "список команд", "как тобой пользоваться"}:
            return ("Спросите «Почему упала сборка?» или «Сколько времени и сколько места на диске?». "
                    "Можно сказать «Открой Safari», «Запиши в заметки: купить кофе», "
                    "«Покажи заметки» или «Найди в интернете уроки Python». Для поиска нужна сеть.")
        if clean in {"отправь", "напиши ему", "напиши ей", "ответь ему", "ответь ей", "перешли это"}:
            return "Укажите получателя, сервис и текст сообщения. Пока ничего не отправлено."
        if clean in {"сколько", "сколько сейчас", "сколько там", "сколько осталось", "сколько ещё", "сколько еще"}:
            return "Уточните, что вас интересует: время, заряд или место на диске?"
        if clean in {"проверь", "посмотри", "проверь это", "проверь всё", "проверь все", "сделай это"}:
            return "Что проверить: последнюю сборку, заряд или место на диске?"
        if clean in {"найди", "поищи", "найди это", "найди мне"}:
            return "Укажите, что и где искать: например, «Найди в интернете курсы Python»."
        if _SENSITIVE.search(text):
            return "Не передаю секретные данные в поиск или модели. Переформулируйте без них."

        if re.search(r"\b(?:проверь|провери\w*|провер|что нового)\b", clean):
            if not _fact(clean) and not _NOTE_READ.fullmatch(clean) and not re.fullmatch(
                r"(?:проверь|что нового)(?: у меня)? (?:в )?(?:почт[уе]|письма|"
                r"телеграм(?:е|ме|м)?|telegram|тг)(?: и (?:в )?(?:почт[уе]|телеграм(?:е)?|тг|telegram))?", clean
            ) and not _SEPARATOR.search(clean):
                return PLAN

        if clean.startswith(("напомни ", "напомнить ", "поставь напоминание ")):
            return router._reminder_command(clean)
        if clean.startswith(("запомни ", "забудь ")):
            return None

        name = _fact(clean)
        if name == "build":
            return latest_build_answer()
        if name:
            return self._call(router, name)

        # No partial execution of an unknown chain. Only combine fully
        # understood, read-only local queries. Other chains need a plan.
        parts = _SEPARATOR.split(clean)
        if len(parts) > 1:
            tools = [_fact("дата" if p == "дату" else p) for p in parts]
            if not all(tools) or len(parts) > 5:
                return PLAN
            if any(name != "build" and (
                name not in router.registry.names() or
                router.registry.policy.describe(router.registry.get(name).required_permission).confirmation_required
            ) for name in tools):
                return "Для этих действий нужна отдельная проверка. Запросите их по одному."
            return "\n".join(latest_build_answer() if n == "build" else self._call(router, n)
                             for n in dict.fromkeys(tools))
        search = _SEARCH.match(raw)
        if search:
            query = search.group(1).strip()
            if not query.strip(" .!?"):
                return "Что найти в интернете? Добавьте запрос после «Найди в интернете»."
            return self._call(router, "web.search", query=query)
        opened = _OPEN.fullmatch(clean)
        if opened:
            target = opened.group(1) or ""
            if target in _APP:
                return self._call(router, "applications.open", app_name=_APP[target])
            if target in _SITES:
                return self._call(router, "browser.open_url", url=_SITES[target])
            if target in {"", "это", "его", "её", "ее", "браузер", "код", "приложение", "программу"} or " или " in target:
                return self._ask("app", "Что открыть? Например, Safari, Chrome, Telegram или Finder.")
            if clean.startswith(("открой ", "открыть ", "запусти ", "запустить ")) and any(
                keyword in target for keyword in (*_APP, "код", "браузер")
            ):
                return PLAN

        # Quotes and explanatory questions must not trigger the legacy
        # substring shortcuts ("как открыть ...", "что значит открой Safari").
        if re.search(r"\b(?:открой|нажми|выключи|перезагрузи|запусти|проверь|заблокируй)\b", clean):
            if re.match(r"^(?:как |если |объясни|переведи|что значит|что означает|пример |почему |фраза |"
                        r"расскажи|допустим |представь |[«\"])", clean):
                return "Я не выполняю команды из примеров. Что именно вы хотите узнать?"
        return None
