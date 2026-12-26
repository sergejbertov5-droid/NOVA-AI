"""One-shot local Russian dictation. Never falls back to remote recognition."""
from threading import Lock
import math
import time

def buffer_level(buf):
    """A bounded visual RMS metric from an active float PCM buffer, not audio storage."""
    try:
        length=min(int(buf.frameLength()),2048)
        if length<=0 or int(buf.stride())!=1:return None
        channels=buf.floatChannelData()
        if not channels:return None
        values=channels[0].as_tuple(length)
        if not values:return None
        rms=math.sqrt(sum(float(x)**2 for x in values)/len(values))
        return min(1.0, max(0.0, rms*5.0)) if math.isfinite(rms) else None
    except (AttributeError,TypeError,ValueError,OverflowError,IndexError):return None



class Dictation:
    def __init__(self, recognizer, engine_factory, request_factory, emit):
        self.recognizer = recognizer
        self.engine_factory = engine_factory
        self.request_factory = request_factory
        self.emit = emit
        self.engine = self.task = None
        self.generation = 0
        self.lock = Lock()
        self.audio_lock = Lock()
        self.latest = ""
        self.last_level_at = 0.0

    def supported(self):
        return bool(self.recognizer and self.recognizer.supportsOnDeviceRecognition()
                    and self.recognizer.isAvailable())

    def start(self):
        self.stop()
        if not self.supported():
            self.emit({"type": "speech_end", "notice": "Локальное распознавание русского не доступно на этом Mac."})
            return
        req = self.request_factory()
        req.setRequiresOnDeviceRecognition_(True)
        req.setShouldReportPartialResults_(True)
        self.engine = self.engine_factory()
        node = self.engine.inputNode()
        self.generation += 1
        token = self.generation

        def result(value, error):
            with self.lock:
                if token != self.generation:
                    return
                if value:
                    self.latest = str(value.bestTranscription().formattedString())
                if error or (value and value.isFinal()):
                    self.emit({"type": "speech_result", "token": token})

        def record(buf, when):
            now=time.monotonic()
            # Invalidate before any PCM append, and serialize stop with in-flight appends.
            with self.audio_lock:
                with self.lock:
                    if token!=self.generation:return
                    sample_level=now-self.last_level_at>=0.1
                    if sample_level:self.last_level_at=now
                req.appendAudioPCMBuffer_(buf)
                if sample_level:
                    level=buffer_level(buf)
                    if level is not None:
                        self.emit({"type":"mic_level","level":level,"token":token})

        try:
            fmt = node.outputFormatForBus_(0)
            if not fmt.channelCount() or not fmt.sampleRate():
                raise RuntimeError("no microphone")
            node.installTapOnBus_bufferSize_format_block_(0, 2048, fmt, record)
            self.task = self.recognizer.recognitionTaskWithRequest_resultHandler_(req, result)
            self.engine.prepare()
            ok, _ = self.engine.startAndReturnError_(None)
            if not ok:
                raise RuntimeError("microphone unavailable")
        except Exception:
            self.stop()
            self.emit({"type": "speech_end", "notice": "Микрофон недоступен. Проверьте разрешения macOS."})
            return
        self.emit({"type": "state", "phase": "listening", "notice": "Говорите. Чтобы закончить, нажмите кнопку ещё раз."})

    def stop(self, keep=False):
        with self.audio_lock:
            with self.lock:
                self.generation += 1
                text, self.latest = self.latest, ""
        if self.engine:
            self.engine.stop()
            try:
                self.engine.inputNode().removeTapOnBus_(0)
            except Exception:
                pass
            self.engine = None
        if self.task:
            self.task.cancel()
            self.task = None
        if keep:
            self.emit({"type": "speech_end", "text": text,
                       "notice": "Текст готов. Проверьте его и нажмите «Отправить»." if text
                       else "Речь не распознана. Попробуйте ещё раз или напишите сообщение."})


def native(emit):
    from AVFoundation import AVAudioEngine, AVCaptureDevice, AVMediaTypeAudio
    from Foundation import NSLocale
    from Speech import SFSpeechRecognizer, SFSpeechAudioBufferRecognitionRequest

    recognizer = SFSpeechRecognizer.alloc().initWithLocale_(NSLocale.localeWithLocaleIdentifier_("ru-RU"))
    controller = Dictation(recognizer, lambda: AVAudioEngine.alloc().init(),
                          lambda: SFSpeechAudioBufferRecognitionRequest.alloc().init(), emit)

    def request_access(token):
        # Every request carries its own token. Cancelled or stale OS permission
        # callbacks must not restart microphone capture after a later action.
        def microphone(granted):
            emit({"type": "speech_permission", "granted": bool(granted), "token": token})

        def speech(status):
            if int(status) != 3:
                microphone(False)
                return
            AVCaptureDevice.requestAccessForMediaType_completionHandler_(AVMediaTypeAudio, microphone)

        SFSpeechRecognizer.requestAuthorization_(speech)

    return controller, request_access
