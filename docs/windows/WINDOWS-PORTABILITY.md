# NOVA AI — Windows: план переноса, не готовая Windows-сборка

Состояние: проверено по исходному коду macOS Studio, Windows-ноутбук не подключён. Ни EXE, ни микрофон, ни WebView2, ни модели на Windows не запускались. Не переносите .env, пароли, ключи, локальные журналы, защищённые заметки или индекс памяти.

## Матрица
| Компонент | Состояние / действие Windows |
|---|---|
| nova_studio.html, JSON wire, TaskRegistry, Dialogue, Preferences, transfer format | Python/HTML общие. Нужен изолированный Windows UI host и тестирование. |
| nova_studio.py, WKWebView, AppKit, Foundation, native NSOpenPanel/NSSavePanel, NSStatusBar | Только macOS. Нужен WebView2 Windows с локальным UI и отдельным allowlist bridge, без доступа WebView к произвольной ФС. |
| nova_studio_speech.py, macOS speech framework / recognizer | Только macOS. Нужен Windows Speech API либо безопасная диктовка ОС, включаемая человеком. Не переносить macOS privacy permission. |
| nova_media_decode.py PDFKit и Quartz/ImageIO | Только macOS. На Windows отдельный проверенный локальный декодер PDF и изображений; строгие пределы, без автоматического OCR/сетевого доступа. |
| voice/managed_tts.py system say/afplay | Нужен Windows audio player/TTS adapter и тест отмены. Облачные провайдеры не проверены и не запускаются автоматически. |
| nova_studio_actions.py Launch Services, fixed system apps | Нужен отдельный Windows allowlist для приложений/документов с тем же preview/confirm/token. Никаких shell-строк. |
| nova_studio_archive.py / nova_studio_transfer.py | Формат JSON v1 общий; POSIX no-follow/UID/permissions/dirfd не переносить буквально. Нужна реализация Windows ACL, безопасный exclusive create, проверка reparse points, atomic replace. |
| Claude Code | Windows CLI путь/аутентификация отличаются. Текущая автоматическая функция только macOS, изолированный bare API-key mode. Ручной интерактивный запуск остаётся с default permissions после отдельной проверки. |
| NOVA AI.app / launcher | macOS bundle. Для Windows нужен совершенно отдельный signed installer/portable build после functional/security review. |

## Следующие проверяемые этапы
1. На подключенном Windows-ноутбуке запустить windows-preflight.ps1 вручную из PowerShell; он только читает версию Windows, Python и наличие Edge WebView2, не устанавливает ничего и не читает ключи.
2. Создать Windows UI host (предпочтительно WebView2) с неизменённым графитовым HTML. Не поднимать публичный HTTP-сервер. Если используется loopback, bind только 127.0.0.1, случайный токен каждой сессии, точный origin/Host, CSRF guard, отключить внешнюю навигацию, явный native picker, без путей в JS. Не включать agent tools по умолчанию.
3. Подключить только локальный mock worker и проверить протокол; native диктовка/озвучка/модели тестируются пользователем по отдельным кнопкам. Сперва не запускать внешний API.
4. Реализовать ACL/reparse-point проверки и перенос формата JSON v1; импорт только с preview/opt-in и backup, без API ключей. Прогнать synthetic тесты; проверить cancel, stale token, sandboxed file chooser.
5. Сравнить native UI на реальном Windows, измерить startup/animation и память, собрать portable package только после фактического запуска. Сохранить macOS исходники и независимый Windows launcher; не менять VPN/Telegram или права ОС автоматически.
