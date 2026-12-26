"""One explicitly chosen speech provider per session; no silent cloud failover."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field

import requests

import config
from core.secure_write import secure_write_json
from voice import state

VOICE_STATUS = Path(__file__).resolve().parents[1] / "logs" / "nova_ai-voice.json"
MAX_BYTES = 6 * 1024 * 1024
MAX_CHARS = 1400
HTTP_BUDGET = 25.0
VOICE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


@dataclass(frozen=True)
class VoiceConfig:
    provider: str
    key: str = field(default="", repr=False)
    voice_id: str = ""
    model: str = ""


class VoiceError(Exception):
    """Fixed diagnostic codes only; never log raw provider errors or speech."""


def select_voice() -> VoiceConfig:
    provider = config.TTS_PROVIDER
    eleven = VoiceConfig("elevenlabs", config.ELEVENLABS_API_KEY, config.ELEVENLABS_VOICE_ID,
                         config.ELEVENLABS_MODEL_ID)
    fish = VoiceConfig("fish", config.FISH_API_KEY, config.FISH_VOICE_ID, config.FISH_MODEL)
    if provider == "auto":  # Compatibility with existing installations.
        return next((v for v in (fish, eleven) if v.key and VOICE_ID.fullmatch(v.voice_id)),
                    VoiceConfig("off"))
    if provider == "elevenlabs":
        return eleven
    if provider == "fish":
        return fish
    return VoiceConfig(provider if provider in {"off", "system"} else "off")


def speech_text(text: str) -> str:
    """Remove presentation markup without breaking paragraphs/prosody."""
    text = re.sub(r"```[^\n]*\n.*?```", " Фрагмент кода на экране. ", text, flags=re.S)
    text = re.sub(r"!?\[([^\]]+)\]\([^\n)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "ссылка на экране", text)
    text = re.sub(r"(?m)^[ \t]*(?:#{1,6}|[-*]) +", "", text)
    text = text.translate(str.maketrans("", "", "`*_"))
    paragraphs = [" ".join(p.split()) for p in re.split(r"\n[ \t]*\n", text)]
    text = "\n\n".join(p for p in paragraphs if p)
    if len(text) <= MAX_CHARS:
        return text
    limit = MAX_CHARS - 29
    complete = list(re.finditer(r"[.!?…](?=\s)", text[:limit]))
    if complete and complete[-1].end() > limit // 2:
        text = text[:complete[-1].end()]
    else:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",.:;")
        text += "…"
    return text + " Продолжение на экране."


def request_voice(voice: VoiceConfig, text: str):
    """Return one streamed response. Redirects never forward text or credentials."""
    headers = {"Accept": "audio/mpeg"}
    if voice.provider == "elevenlabs":
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice.voice_id}/stream"
        headers["xi-api-key"] = voice.key
        payload = {
            "text": text, "model_id": voice.model,
            "voice_settings": {
                "stability": config.ELEVENLABS_STABILITY,
                "similarity_boost": config.ELEVENLABS_SIMILARITY,
                "style": config.ELEVENLABS_STYLE,
                "use_speaker_boost": config.ELEVENLABS_SPEAKER_BOOST,
            },
        }
        if voice.model.startswith(("eleven_flash_v2_5", "eleven_turbo_v2_5")):
            payload["language_code"] = "ru"
        # Opt out of history where supported by the configured account/API.
        # The provider still receives the explicitly enabled speech text.
        if config.NOVA_TTS_ZERO_RETENTION:
            url += "?enable_logging=false"
    else:
        url = "https://api.fish.audio/v1/tts"
        headers.update({"Authorization": f"Bearer {voice.key}", "model": voice.model})
        payload = {"text": text, "reference_id": voice.voice_id, "format": "mp3",
                   "normalize": True, "mp3_bitrate": 128, "sample_rate": 44100}
    return requests.post(url, headers=headers, json=payload, stream=True,
                         allow_redirects=False, timeout=(3.0, 7.0))


def player() -> list[str] | None:
    if sys.platform == "darwin" and (path := shutil.which("afplay")):
        return [path]
    if sys.platform != "darwin" and (path := shutil.which("ffplay")):
        return [path, "-nodisp", "-autoexit", "-loglevel", "error", "-i"]
    return None


def capability(voice: VoiceConfig, command: list[str] | None) -> str:
    if voice.provider == "off":
        return "disabled"
    if voice.provider == "system":
        return "" if sys.platform == "darwin" and shutil.which("say") else "system_unavailable"
    if not voice.key:
        return "missing_key"
    if not VOICE_ID.fullmatch(voice.voice_id):
        return "missing_voice"
    if not command:
        return "no_player"
    return ""


def voice_readiness() -> tuple[bool, str]:
    voice = select_voice()
    issue = capability(voice, player())
    if not issue:
        return True, f"{voice.provider}: доступна проверка голоса"
    messages = {
        "disabled": "выключен: ответы выводятся текстом",
        "missing_key": "не задан ключ выбранного сервиса",
        "missing_voice": "не выбран голос",
        "no_player": "не найден аудиопроигрыватель",
        "system_unavailable": "системный голос доступен только на macOS",
    }
    return False, messages[issue]


class ManagedTTS:
    """Latest-message worker: one active request, one replaceable queued answer."""

    def __init__(self, voice: VoiceConfig, *, status_path: Path = VOICE_STATUS, requester=request_voice,
                 command: list[str] | None = None, printer=print):
        self.voice, self.path, self.requester = voice, status_path, requester
        self.command = player() if command is None else command
        self.printer = printer
        self._cv = threading.Condition()
        self._pending: tuple[int, str] | None = None
        self._thread: threading.Thread | None = None
        self._process = None
        self._epoch = 0
        self._retry_after = 0.0
        self._issue = capability(self.voice, self.command)
        self._report("idle" if not self._issue else "muted" if voice.provider == "off" else "unavailable",
                     self._issue)

    def preview_available(self) -> bool:
        with self._cv:
            return not self._issue and time.monotonic() >= self._retry_after and not state.is_silent()

    def studio_status(self):
        with self._cv:
            return dict(getattr(self,"_studio_status",{}))

    def _report(self, status: str, reason: str = "") -> None:
        self._studio_status={"state":status,"reason":reason}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            secure_write_json(self.path, {"provider": self.voice.provider, "state": status,
                                         "reason": reason, "updated_at": time.time()}, fsync=False)
        except (OSError, ValueError):
            logging.debug("NOVA voice status unavailable")

    def _cancel_locked(self) -> None:
        self._epoch += 1
        self._pending = None
        proc = self._process
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        self._process = None
        state.stop_speaking()

    def stop(self) -> None:
        with self._cv:
            self._cancel_locked()
            self._report("muted" if self.voice.provider == "off" or state.is_silent()
                         else "unavailable" if self._issue else "idle", self._issue)

    def speak(self, text: str) -> None:
        if not text:
            return
        self.printer(f"NOVA AI: {text}")
        spoken = speech_text(text)
        with self._cv:
            self._cancel_locked()
            if state.is_silent() or self.voice.provider == "off":
                self._report("muted", self._issue)
            elif self._issue:
                self._report("unavailable", self._issue)
            elif not spoken:
                self._report("idle")
            elif time.monotonic() < self._retry_after:
                self._report("unavailable", "cooldown")
            else:
                self._pending = (self._epoch, spoken)
                self._report("synthesizing")
                if self._thread is None:
                    self._thread = threading.Thread(target=self._work, name="nova-tts", daemon=True)
                    self._thread.start()

    def _active(self, epoch: int) -> bool:
        with self._cv:
            return self._epoch == epoch and not state.is_silent()

    def _work(self) -> None:
        while True:
            with self._cv:
                if self._pending is None:
                    self._thread = None
                    return
                epoch, text = self._pending
                self._pending = None
            reason = ""
            try:
                if self.voice.provider == "system":
                    self._play(["say", "--", text], epoch, text)
                else:
                    self._synthesize(epoch, text)
            except VoiceError as error:
                reason = error.args[0]
            except (OSError, ValueError, requests.RequestException, subprocess.SubprocessError):
                reason = "service_or_audio_error"
            except Exception:
                reason = "voice_error"
            with self._cv:
                if epoch == self._epoch:
                    if state.is_silent():
                        self._report("muted")
                    elif reason:
                        self._retry_after = time.monotonic() + 15
                        self._report("unavailable", reason)
                        logging.warning("NOVA voice unavailable (%s, %s)", self.voice.provider, reason)
                    else:
                        self._report("idle")
                    self._process = None
                    state.stop_speaking()

    def _synthesize(self, epoch: int, text: str) -> None:
        if not self._active(epoch):
            return
        start = time.monotonic()
        with self.requester(self.voice, text) as response:
            if not self._active(epoch):
                return
            if response.status_code != 200:
                reason = "provider_auth" if response.status_code in {401, 403} else (
                    "provider_quota" if response.status_code in {402, 429} else "provider_error")
                raise VoiceError(reason)
            if not response.headers.get("Content-Type", "").lower().startswith("audio/"):
                raise VoiceError("not_audio")
            with tempfile.TemporaryDirectory(prefix="nova-speech-") as directory:
                filename = Path(directory) / "reply.mp3"
                size = 0
                with filename.open("wb") as stream:
                    for part in response.iter_content(chunk_size=16384):
                        if not self._active(epoch):
                            return
                        if time.monotonic() - start > HTTP_BUDGET:
                            raise VoiceError("provider_timeout")
                        size += len(part)
                        if size > MAX_BYTES:
                            raise VoiceError("response_too_large")
                        stream.write(part)
                if size == 0:
                    raise VoiceError("empty_audio")
                self._play([*self.command, os.fspath(filename)], epoch, text)

    def _play(self, command: list[str], epoch: int, text: str) -> None:
        with self._cv:
            if self._epoch != epoch or state.is_silent():
                return
            proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._process = proc
            state.start_speaking(text)
            self._report("speaking")
        try:
            while True:
                try:
                    code = proc.wait(timeout=0.15)
                    if code and self._active(epoch):
                        raise VoiceError("playback_failed")
                    return
                except subprocess.TimeoutExpired:
                    if self._active(epoch):
                        continue
                    proc.terminate()
                    try:
                        proc.wait(timeout=0.35)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    return
        finally:
            with self._cv:
                if self._process is proc:
                    self._process = None
                    state.stop_speaking()
