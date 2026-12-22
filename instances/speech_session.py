"""Sessão de ditado independente de diálogos e da conversa selecionada."""
from gettext import gettext as _
from pathlib import Path
import tempfile
import threading
import time
import wave
import requests
from gi.repository import GLib
from .speech_stream import SpeechChunks, new_words
from .speech import Cancelled, MAX_SECONDS, MicrophoneRecorder, SpeechBackend, audio_runtime_directory


class SpeechSession:
    def __init__(self, insert, changed=lambda session: None, backend=None, recorder_factory=None, language=None):
        self.backend = backend or SpeechBackend()
        self.recorder_factory = recorder_factory or MicrophoneRecorder
        self.insert, self.changed = insert, changed
        self.language = language or self.backend.language()
        self.cancel = threading.Event()
        self.state = 'idle'
        self.closed = False
        self.recorder = self.temp = None
        self.timer = self.stop_timer = 0
        self.started = self._progress_time = 0
        self.message, self.error = '', False
        self.finished = threading.Event()
        self._streaming = False
        self._emitted = False

    def selected_language(self):
        return self.language

    def _refresh(self):
        self.changed(self)

    def _status(self, text, error=False):
        if not self.closed:
            self.message, self.error = text, error
            self.changed(self)

    def start(self):
        if not self.closed and self.state == 'idle':
            self._record()

    def finish(self):
        if not self.closed and self.state == 'recording':
            self._stop_recording()

    def _prepare(self):
        self.state = 'preparing'
        self._status(_('Baixando os arquivos necessários…'))
        self._refresh()
        language = self.selected_language()
        def progress(text):
            now = time.monotonic()
            if now - self._progress_time > 0.2:
                self._progress_time = now
                GLib.idle_add(self._status, text)
        def work():
            error = None
            try:
                self.backend.prepare(language, self.cancel, progress)
            except Cancelled:
                pass
            except Exception as exc:
                error = self._friendly_error(exc)
            GLib.idle_add(self._prepared, error)
        threading.Thread(target=work, daemon=True, name='speech-download').start()

    @staticmethod
    def _friendly_error(exc):
        if isinstance(exc, ValueError):
            return str(exc)
        if isinstance(exc, requests.RequestException):
            return _('Não foi possível baixar o modelo. Verifique a conexão e tente novamente.')
        if isinstance(exc, OSError):
            return _('Não foi possível acessar os arquivos do ditado. Verifique o espaço em disco e as permissões.')
        return _('Não foi possível baixar o modelo. Verifique a conexão e tente novamente.')

    def _prepared(self, error):
        if not self.closed:
            self.state = 'idle'
            self._status(error or _('Modelo de voz pronto.'), bool(error))
            self._refresh()

    def _record(self):
        try:
            self.temp = tempfile.TemporaryDirectory(prefix='instances-dictation-', dir=audio_runtime_directory())
            self.audio = Path(self.temp.name) / 'voice.wav'
            self.audio.touch(mode=0o600)
            self.recorder = self.recorder_factory(self.audio, self._recorded, self._record_error)
            self.state = 'recording'
            self.started = time.monotonic()
            self.recorder.start()
            # O backend pode reportar erro síncrono no start.
            if self.state != 'recording':
                return
            self._start_stream()
            self._tick()
            self.timer = GLib.timeout_add(1000, self._tick)
            self._refresh()
        except Exception as exc:
            self._record_error(str(exc) if isinstance(exc, ValueError) else
                               _('Não foi possível iniciar o microfone. Verifique o suporte a GStreamer e áudio.'))

    def _tick(self):
        if self.closed or self.state != 'recording':
            self.timer = 0
            return False
        seconds = int(time.monotonic() - self.started)
        self._status(_('Gravando · %02d:%02d') % (seconds // 60, seconds % 60))
        if seconds >= MAX_SECONDS:
            self.timer = 0
            self._stop_recording()
            return False
        return True

    def _clear_timer(self):
        for name in ('timer', 'stop_timer'):
            value = getattr(self, name)
            if value:
                GLib.source_remove(value)
                setattr(self, name, 0)

    def _stop_recording(self):
        self.state = 'stopping'
        self._clear_timer()
        self._status(_('Concluindo gravação…'))
        self._refresh()
        self.stop_timer = GLib.timeout_add_seconds(5, self._stop_timeout)
        self.recorder.stop()

    def _stop_timeout(self):
        self.stop_timer = 0
        self._record_error(_('O microfone não concluiu a gravação. Tente novamente.'))
        return False

    def _recorded(self):
        if self.closed:
            return
        self._clear_timer()
        self.state = 'transcribing'
        self.finished.set()
        self._status(_('Concluindo ditado…'))
        self._refresh()

    def _start_stream(self):
        recorder, temp = self.recorder, self.temp
        self._streaming = True
        def work():
            chunks = SpeechChunks()
            offset = 0
            previous = ''
            error = None
            try:
                while not self.cancel.is_set():
                    final = self.finished.is_set()
                    data = recorder.read_pcm(offset)
                    offset += len(data)
                    for pcm, overlap in chunks.feed(data, final=final):
                        if self.cancel.is_set():
                            raise Cancelled()
                        path = Path(temp.name) / 'chunk.wav'
                        path.touch(mode=0o600, exist_ok=True)
                        with wave.open(str(path), 'wb') as output:
                            output.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
                            output.writeframes(pcm)
                        path.chmod(0o600)
                        text = self.backend.transcribe(path, self.language, self.cancel)
                        path.unlink(missing_ok=True)
                        text = new_words(previous, text, overlap)
                        if text:
                            previous = (previous + ' ' + text).strip()
                            GLib.idle_add(self._partial, text)
                    if final:
                        break
                    self.cancel.wait(.1)
            except Cancelled:
                pass
            except Exception as exc:
                error = str(exc) if isinstance(exc, ValueError) else _('Não foi possível transcrever o áudio. Tente novamente.')
            finally:
                temp.cleanup()
                recorder.clear_pcm()
            GLib.idle_add(self._stream_done, error)
        threading.Thread(target=work, daemon=True, name='speech-stream').start()

    def _partial(self, text):
        if not self.closed and not self.cancel.is_set():
            self._emitted = True
            self.insert(text)

    def _stream_done(self, error):
        self._streaming = False
        self.temp = None
        if self.closed:
            return
        if error or not self._emitted:
            self.error = True
            self.message = error or _('Nenhuma fala reconhecida. Verifique o microfone e tente novamente.')
        self.close()

    def _record_error(self, text):
        if not self.closed:
            self.error = True
            self.message = text
            self.close()

    def close(self):
        self.closed = True
        self.cancel.set()
        self.finished.set()
        self._clear_timer()
        if self.recorder:
            self.recorder.close()
            self.recorder = None
        if self.temp and not self._streaming:
            self.temp.cleanup()
            self.temp = None
        self.state = 'idle'
        self.changed(self)
