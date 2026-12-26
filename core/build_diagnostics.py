"""One local, opt-in build diagnostic for a user-selected project.

Only the terminal CLI runs a command. The assistant reads a bounded diagnostic
record; raw output is not retained or passed to a model.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

_PROJECT_ENV = "NOVA_BUILD_PROJECT"
_TAIL_LIMIT = 64 * 1024
_RECORD_LIMIT = 2048
_QUESTIONS = {
    "почему сборка упала",
    "почему упала сборка",
    "почему сборка не прошла",
    "почему не прошла сборка",
    "разбери последнюю сборку",
    "проверь последнюю сборку",
    "что с последней сборкой",
    "что сломалось в сборке",
    "где ошибка в сборке",
    "на какой строке ошибка сборки",
    "где упала сборка",
}

# Emit our own text, never echo arbitrary strings from the build.
_RULES = {
    "dependency": (
        r"\b(?:ModuleNotFoundError|ImportError):|\bCannot find module\b|\bno such module\b|\bTS2307\b",
        "Не найдена или не импортируется зависимость. Проверьте её установку в окружении этой сборки и путь импорта.",
    ),
    "syntax": (
        r"\b(?:SyntaxError|IndentationError|TabError):|\bsyntax error\b|\bTS1[0-9]{3}\b",
        "В выводе есть ошибка синтаксиса. Откройте первый файл, указанный компилятором, и проверьте строку ошибки и строку перед ней.",
    ),
    "types": (
        r"\bTS(?:2322|2345|2339|2741|2769)\b|\bcannot convert value of type\b|\btype mismatch\b",
        "В выводе есть несовместимость типов. Сравните ожидаемый и фактический типы в первом сообщении компилятора.",
    ),
    "permissions": (
        r"\b(?:PermissionError|EACCES|EPERM)\b|\bpermission denied\b|\boperation not permitted\b",
        "Сборка не получила доступ к файлу или каталогу. Проверьте права на путь из ошибки, не запуская сборку от администратора.",
    ),
    "disk": (
        r"\bENOSPC\b|\bno space left on device\b",
        "Не хватило дискового пространства. Проверьте свободное место на диске сборки.",
    ),
    "tests": (
        r"\bAssertionError\b|^FAIL(?:ED)?\s+|\btest result: FAILED\b|\btests? failed\b|\b[1-9]\d* failed(?:,| in |$)",
        "В выводе отмечены упавшие тесты. Начните с первого теста, который завершился ошибкой.",
    ),
    "no_command": (r"\bcommand not found\b", "Не найдена команда сборки. Проверьте, установлен ли нужный инструмент и доступен ли он из терминала."),
    "unknown": (r"(?!)", "В выводе причина не распознана. Посмотрите первое сообщение об ошибке в терминале."),
}
_TS_HINTS = {
    "TS2307": "Не найден модуль. Сверьте путь и регистр импорта, затем наличие пакета и его типов.",
    "TS2322": "При присваивании не совпадают типы. Сравните тип справа с типом переменной или свойства.",
    "TS2345": "Аргумент не подходит параметру функции. Проверьте порядок аргументов и их типы.",
    "TS2339": "У типа нет такого свойства. Проверьте имя поля и тип объекта перед точкой.",
    "TS2741": "В объекте не хватает обязательного свойства. Сверьте его поля с объявлением типа.",
    "TS2769": "Ни одна перегрузка функции не подходит. Сверьте число и типы аргументов с сигнатурами.",
}
_PATTERNS = [(name, re.compile(rule[0], re.IGNORECASE | re.MULTILINE)) for name, rule in _RULES.items()]
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def is_build_question(text: str) -> bool:
    clean = re.sub(r"[^\w]+", " ", text.casefold(), flags=re.UNICODE).strip()
    clean = re.sub(r"^(?:нова(?: (?:эй ай|аи))?|nova(?: ai)?|джарвис) ", "", clean)
    return clean in _QUESTIONS


def _record_path(project: Path) -> Path:
    key = hashlib.sha256(os.fsencode(project)).hexdigest()
    return (Path(os.environ["NOVA_RC_STORAGE"]) / "cache" / "builds" if os.environ.get("NOVA_RC_STORAGE") else Path(__file__).resolve().parents[1] / "private-rc" / "cache" / "builds") / f"{key}.json"


# Accept compiler coordinates, never filenames, source text or arbitrary labels.
_TS_LOCATION = re.compile(
    r"(?:\((\d{1,7}),(\d{1,7})\):|:(\d{1,7}):(\d{1,7})\s+-)"
    r"\s*error (TS[0-9]{4}):", re.ASCII,
)
_PY_FRAME = re.compile(r'^\s*File ".*", line ([0-9]{1,7})(?:, in .*|\s*)$')
_PY_FAILURE = re.compile(r"^(?:SyntaxError|IndentationError|TabError|ModuleNotFoundError|ImportError):")


def _kind(clean: str) -> str:
    clean = re.sub(r"\b0 tests? failed\b", "", clean, flags=re.IGNORECASE)
    matches = [(m.start(), name) for name, pattern in _PATTERNS if (m := pattern.search(clean))]
    return min(matches)[1] if matches else "unknown"


def _classify(output: bytes) -> str:
    return _kind(_ANSI.sub("", output.decode("utf-8", errors="replace")))


def _valid_location(kind: str, where: dict) -> bool:
    def coordinate(n):
        return type(n) is int and 1 <= n <= 9_999_999

    if not isinstance(where, dict) or not coordinate(where.get("line")):
        return False
    if set(where) == {"line"}:
        return kind in {"syntax", "dependency"}
    ts = where.get("ts")
    return (
        set(where) == {"line", "column", "ts"} and coordinate(where["column"])
        and isinstance(ts, str) and re.fullmatch(r"TS[0-9]{4}", ts) is not None
        and kind in {"syntax", "dependency", "types"} and _kind(ts) == kind
    )


class _BuildScan:
    """Find the first familiar error even when a very long summary follows."""

    def __init__(self):
        self.kind = "unknown"
        self.where = None
        self._pending = bytearray()
        self._frame = None
        self._remaining = 0

    def feed(self, chunk: bytes) -> None:
        if self.kind != "unknown":
            return
        parts = chunk.split(b"\n")
        for index, part in enumerate(parts):
            self._pending.extend(part)
            if len(self._pending) > _TAIL_LIMIT:
                del self._pending[:-_TAIL_LIMIT]
            if index < len(parts) - 1:
                self._line()
                if self.kind != "unknown":
                    return

    def finish(self) -> None:
        if self._pending:
            self._line()

    def _line(self) -> None:
        line = _ANSI.sub("", self._pending.decode("utf-8", errors="replace")).rstrip("\r")
        self._pending.clear()
        # The last traceback frame points to the source. Expire it promptly:
        # never attach a distant line number to an unrelated compiler message.
        frame = _PY_FRAME.match(line)
        if frame:
            self._frame, self._remaining = int(frame[1]), 4
            return
        if re.match(r"^\s*(?:warning|warn|note):", line, re.IGNORECASE):
            self._remaining = 0
            return
        location = _TS_LOCATION.search(line)
        if location:
            ts = location[5]
            info = {"line": int(location[1] or location[3]),
                    "column": int(location[2] or location[4]), "ts": ts}
            self.kind = _kind(ts)
            if _valid_location(self.kind, info):
                self.where = info
            return
        self.kind = _kind(line)
        if self._remaining > 0:
            if self._frame and _PY_FAILURE.match(line):
                self.where = {"line": self._frame}
            self._remaining -= 1


def _write_record(project: Path, code: int, kind: str, where: dict | None = None) -> None:
    path = _record_path(project)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            name = file.name
            record = {"code": code, "kind": kind, "version": 1, "time": int(time.time())}
            if code > 0 and where is not None and _valid_location(kind, where):
                record["where"] = where
            json.dump(record, file)
        os.replace(name, path)
        name = None
    finally:
        if name:
            Path(name).unlink(missing_ok=True)


def _read_record(path: Path) -> dict:
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags), "rb") as file:
        meta = os.fstat(file.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > _RECORD_LIMIT:
            raise ValueError("invalid record")
        raw = file.read(_RECORD_LIMIT + 1)
    if len(raw) > _RECORD_LIMIT:
        raise ValueError("oversized record")
    record = json.loads(raw)
    if (
        not isinstance(record, dict)
        or type(record.get("version")) is not int
        or record["version"] != 1
        or type(record.get("code")) is not int
        or not -255 <= record["code"] <= 255
        or type(record.get("time")) is not int
        or not 0 < record["time"] <= int(time.time()) + 60
        or not isinstance(record.get("kind"), str)
        or record["kind"] not in _RULES
        or ("where" in record and (record["code"] <= 0 or not _valid_location(record["kind"], record["where"])))
    ):
        raise ValueError("invalid record")
    return record


def latest_build_answer() -> str:
    configured = os.environ.get(_PROJECT_ENV, "").strip()
    if not configured:
        return "Проект для проверки сборки не настроен. Укажите его папку в NOVA_BUILD_PROJECT."
    try:
        root = Path(configured).expanduser()
        if not root.is_absolute():
            return "Для проверки сборки нужен абсолютный путь к проекту в NOVA_BUILD_PROJECT."
        project = root.resolve(strict=True)
        if not project.is_dir():
            return "В NOVA_BUILD_PROJECT должна быть указана папка проекта."
    except (OSError, RuntimeError, ValueError):
        return "Не удалось открыть выбранную папку проекта. Проверьте NOVA_BUILD_PROJECT."
    answer, _ = _answer_for(project)
    return answer


def _answer_for(project: Path) -> tuple[str, bool]:
    try:
        record = _read_record(_record_path(project))
    except FileNotFoundError:
        return "Для выбранного проекта ещё нет результата. Один раз запустите сборку через помощник NOVA в терминале.", False
    except (OSError, ValueError, RuntimeError):
        return "Не удалось прочитать результат последней сборки. Повторите запись через помощник NOVA в терминале.", False
    return _format_answer(record), True


def _format_answer(record: dict) -> str:
    when = time.strftime("%d.%m в %H:%M", time.localtime(record["time"]))
    code = record["code"]
    if code == 0:
        return f"Последняя записанная сборка, {when}, завершилась успешно."
    if code < 0:
        return f"Последняя записанная сборка, {when}, была прервана. Причина ошибки сборки не подтверждена."
    if record["kind"] == "no_command" and code == 127:
        return f"Последняя записанная сборка, {when}, не запустилась. " + _RULES["no_command"][1]
    hint = _RULES[record["kind"]][1]
    location = ""
    if where := record.get("where"):
        location = f"строка {where['line']}"
        if "ts" in where:
            hint = _TS_HINTS.get(where["ts"], hint)
            location = f"{where['ts']}, {location}, столбец {where['column']}"
        location = f"В диагностике: {location}. "
    return (f"Последняя записанная сборка, {when}, завершилась с кодом {code}. "
            + location + hint)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Записать результат явно указанной команды сборки для NOVA.")
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--last", action="store_true", help="Прочитать последнюю запись без запуска команды")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if args.last and args.command:
        parser.error("нельзя запускать команду вместе с --last")
    if not args.last and not command:
        parser.error("укажите команду сборки после --")
    try:
        project = args.project.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as error:
        parser.error(str(error))
    if not project.is_dir():
        parser.error("--project должен указывать на папку проекта")

    if args.last:
        answer, found = _answer_for(project)
        print(answer, file=sys.stdout if found else sys.stderr)
        return 0 if found else 1

    kind = "unknown"
    scan = _BuildScan()
    try:
        with subprocess.Popen(command, cwd=project, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL) as process:
            assert process.stdout is not None
            try:
                for chunk in iter(lambda: process.stdout.read1(8192), b""):
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()
                    scan.feed(chunk)
                code = process.wait()
            except (KeyboardInterrupt, BrokenPipeError):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                code = -2
            if code > 0:
                scan.finish()
                kind = scan.kind
    except FileNotFoundError:
        print("NOVA: команда сборки не найдена.", file=sys.stderr)
        code, kind = 127, "no_command"
    except PermissionError:
        print("NOVA: нет права на запуск команды сборки.", file=sys.stderr)
        code, kind = 126, "permissions"
    except OSError:
        print("NOVA: не удалось запустить команду сборки.", file=sys.stderr)
        code = 126
    try:
        _write_record(project, code, kind, scan.where)
    except OSError:
        print("NOVA: результат не сохранён. Проверьте доступ к локальному кэшу.", file=sys.stderr)
        return code if code > 0 else (128 - code if code < 0 else 1)
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    raise SystemExit(main())
