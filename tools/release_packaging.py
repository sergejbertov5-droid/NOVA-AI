"""NOVA AI: assemble only named application files, never a developer's whole tree."""
import argparse
import os
import plistlib
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "NOVA AI"
# This is a runtime distribution, not a backup. Add new runtime dependencies
# explicitly after review. Never copy a local .env, even one named .env.example.
TEMPLATE = """# Optional local configuration. Copy to .env; never share that file.
JARVIS_INPUT_MODE=text
TTS_PROVIDER=off
JARVIS_VPN_ENABLED=false
JARVIS_VPN_GEO_AUTO=false
TG_BOT_ENABLED=false
TG_BOT_WRITE=false
TG_BOT_AUTOREPLY=false
JARVIS_SCREEN_CAPTURE=false
JARVIS_LEARN_ENABLED=false
JARVIS_ROUTINE_ENABLED=false
JARVIS_STARTUP_SUGGEST=false
JARVIS_STARTUP_BRIEFING=false
AI_API_KEY=
GROQ_API_KEY=
GEMINI_API_KEY=
OPENROUTER_API_KEY=
ELEVENLABS_API_KEY=
TELEGRAM_API_ID=0
TELEGRAM_API_HASH=
TG_BOT_TOKEN=
"""
FILES = set("""
README.md LICENSE requirements.txt requirements-voice.txt
check_release.sh pack_release.sh launch_nova_ai.sh launch_nova_ai_daemon.sh
install_launchagent.sh start_nova_ai_hidden.sh stop_nova_ai.sh
run_nova_ai.sh run_nova_ai_terminal.command nova_ai_control.applescript
launchd/com.novaai.assistant.plist
main.py config.py control_gui.py control_settings.py create_launcher.py
nova_ai_hologram.py nova_panel.py ui_kit.py
prompts/system_terra.md prompts/system_sol.md prompts/system_luna.md
prompts/decide_next.md prompts/decide.md prompts/few_shot.json
modules/mac_control.py core/semantic_memory_config.json tools/release_packaging.py
""".split())
MODULES = {
    "core": """
        __init__ agent_runtime agent_runtime_base ai_providers assistant brain briefing
        build_diagnostics command_language commands confirmations conversation daemon_threads
        emotional_intelligence envconfig error_classifier execution_plan executor
        file_lock health interactions lifecycle mail_intelligence memory permissions
        planner reminders results routine secure_write self_learning semantic_memory
        single_instance task_monitor task_registry tool_registry tool_schemas
        user_context user_profile validators vault vpn_service
    """,
    "tools": """
        __init__ applications benchmark_semantic_memory browser browser_agent mail maps
        news notifications semantic_memory_cli system telegram telegram_bot
        telegram_monitor websearch
    """,
    "voice": """
        __init__ dialog_log ipc managed_tts speech_to_text state text_to_speech
    """,
}
for package, modules in MODULES.items():
    FILES.update(f"{package}/{module}.py" for module in modules.split())
DIRS = {"data", "logs"} | {str(Path(f).parent) for f in FILES if "/" in f}
EXPECTED = FILES | {".env.example"}
STUDIO_SOURCE = {
    "ПЕРВЫЙ ЗАПУСК.txt": "macos/ПЕРВЫЙ_ЗАПУСК.txt",
    "FIRST LAUNCH (EN).txt": "macos/FIRST_LAUNCH.en.txt",
    "RELEASE_CHECK.md": "RELEASE_CHECK.md",
    "SECURITY.md": "SECURITY.md",
    "nova_studio.py": "nova_studio.py",
    "nova_dictation_host.py": "nova_dictation_host.py",
    "nova_studio_runtime.py": "nova_studio_runtime.py",
    "nova_studio_speech.py": "nova_studio_speech.py",
    "nova_studio.html": "nova_studio.html",
    "macos/requirements-studio.txt": "macos/requirements-studio.txt",
    "NOVA AI.app/Contents/MacOS/nova": "macos/studio_bootstrap.sh",
    "Диагностика.command": "macos/diagnostics.sh",
}
APP_PLIST = "NOVA AI.app/Contents/Info.plist"
APP_EXEC = "NOVA AI.app/Contents/MacOS/nova"
APP_INFO = {
    "CFBundleIdentifier": "ai.cardinal.nova.studio.preview",
    "CFBundleName": "NOVA AI",
    "CFBundleDisplayName": "NOVA AI",
    "CFBundlePackageType": "APPL",
    "CFBundleVersion": "1",
    "CFBundleShortVersionString": "0.1",
    "CFBundleExecutable": "nova",
    "LSMinimumSystemVersion": "12.0",
    "NSMicrophoneUsageDescription": "NOVA AI слушает только при включённом голосовом вводе.",
    "NSSpeechRecognitionUsageDescription": "NOVA AI распознаёт речь на устройстве, когда вы нажимаете кнопку микрофона.",
}


def layout(studio):
    files = EXPECTED | (set(STUDIO_SOURCE) | {APP_PLIST} if studio else set())
    dirs = {"data", "logs"} | {str(p) for f in files for p in Path(f).parents if p != Path(".")}
    return files, dirs



def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def validate_file(path):
    meta = path.lstat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1,
            f"Недопустимый файл или ссылка: {path.name}")


def check(root):
    """Check a pristine release, not a developer tree. Do not follow links."""
    studio = os.path.lexists(root / "NOVA AI.app")
    files, dirs = layout(studio)
    for folder in sorted(dirs | {"."}, key=lambda name: (len(Path(name).parts), name)):
        directory = root / folder
        require(stat.S_ISDIR(directory.lstat().st_mode), f"Ожидался каталог: {folder}")
        names = {p.name for p in directory.iterdir()}
        expected = {Path(f).name for f in files | dirs if Path(f).parent == Path(folder)}
        require(names == expected, f"Неверный состав каталога {folder}/")
    for name in sorted(files):
        path = root / name
        validate_file(path)
        if name == APP_PLIST:
            require(plistlib.loads(path.read_bytes()) == APP_INFO, "Изменён Info.plist")
        if name == APP_EXEC:
            require(bool(path.stat().st_mode & 0o100), "NOVA AI.app не исполняется")
        if name == ".env.example":
            require(path.read_text(encoding="utf-8") == TEMPLATE, "Изменён шаблон окружения")
        if path.suffix in {".sh", ".py", ".command", ".plist", ".applescript"}:
            require(b"/" + b"Users/" not in path.read_bytes(), f"Личный путь: {name}")
        if name == "README.md":
            require(not re.search(rb"(?m)^\s*TELEGRAM_API_ID\s*=\s*[0-9]{5,}", path.read_bytes()),
                    "Проверьте TELEGRAM_API_ID в README")
        if path.suffix == ".py":
            compile(path.read_bytes(), name, "exec")


def stage(root, studio=False):
    root.mkdir(mode=0o700)
    _, dirs = layout(studio)
    for folder in sorted(dirs, key=lambda name: (len(Path(name).parts), name)):
        (root / folder).mkdir(mode=0o700)
    mappings = {name: name for name in FILES}
    if studio:
        mappings.update(STUDIO_SOURCE)
        (root / APP_PLIST).write_bytes(plistlib.dumps(APP_INFO))
    for name, origin in sorted(mappings.items()):
        source = ROOT / origin
        for parent in Path(origin).parents:
            require(stat.S_ISDIR((ROOT / parent).lstat().st_mode), "Ссылка в исходной папке")
        validate_file(source)
        target = root / name
        with source.open("rb") as src, target.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        target.chmod(0o700 if target.suffix in {".sh", ".command"} or name == APP_EXEC else 0o600)
    (root / ".env.example").write_text(TEMPLATE, encoding="utf-8")
    check(root)


def archive(root, dest, studio=False):
    files, dirs = layout(studio)
    entries = [root] + sorted(root / p for p in files | dirs)
    with zipfile.ZipFile(dest, "x", compression=zipfile.ZIP_DEFLATED) as z:
        for path in entries:
            z.write(path, path.relative_to(root.parent))
    with zipfile.ZipFile(dest) as z:
        require(z.testzip() is None and len(z.infolist()) == len(entries), "Ошибка проверки ZIP")


def pack(out, make_zip, studio=False):
    require(out.strip() and ".." not in Path(out).parts, "Укажите прямой путь без '..'")
    base = Path(out).absolute()
    require(base != Path(base.anchor), "Не используйте корень диска")
    for part in (*base.parents, base):
        require(not part.is_symlink(), "Ссылка в пути назначения")
    base = base.resolve()
    require(base != ROOT and (ROOT not in base.parents or base == ROOT / "dist"),
            "Внутри проекта разрешён только dist/")
    target, zipped = base / NAME, base / (NAME + ".zip")
    for path in (target, zipped):
        require(not os.path.lexists(path), "Поставка уже существует. Задайте другой --out")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Only the private staging tree is ever removed. mkdir and link publish
    # exclusively; never replace any existing user output, even on a retry.
    with tempfile.TemporaryDirectory(dir=base, prefix=".nova-stage-") as tmp:
        staged = Path(tmp) / NAME
        stage(staged, studio)
        if make_zip:
            tmp_zip = Path(tmp) / zipped.name
            archive(staged, tmp_zip, studio)
        shutil.copytree(staged, target)
        check(target)
        if make_zip:
            os.link(tmp_zip, zipped)
    print(f"Готово: {target} ({len(layout(studio)[0])} файлов)")
    if make_zip:
        print(f"ZIP проверен: {zipped}")
    print("Без моделей Vosk и окружения Python." + (" NOVA AI.app не подписано." if studio else ""))


def main():
    parser = argparse.ArgumentParser(description="Сборка и проверка NOVA AI (Python 3)")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("check", help="проверить чистую поставку")
    build = commands.add_parser("pack", help="собрать поставку")
    build.add_argument("--out", default=str(ROOT / "dist"), help="новое место поставки")
    build.add_argument("--zip", action="store_true", help="создать и проверить ZIP")
    build.add_argument("--studio", action="store_true", help="включить приложение NOVA Studio для Mac")
    args = parser.parse_args()
    if args.action == "check":
        check(ROOT)
        print("Состав поставки NOVA AI проверен.")
    else:
        pack(args.out, args.zip, args.studio)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (OSError, ValueError, SyntaxError, RuntimeError, zipfile.BadZipFile) as exc:
        # Never echo the offending line (which may contain private values).
        print("Ошибка поставки:", exc if isinstance(exc, ValueError) else type(exc).__name__,
              file=sys.stderr)
        sys.exit(1)
