"""Ditado local: instalação explícita, captura limitada e inferência em subprocesso."""

from gettext import gettext as _
import hashlib
import os
from pathlib import Path
import stat
import shutil
import subprocess
import sys
import tempfile
import time
import threading

import requests

from .storage import data_directory

MODELS = {'pt': ('Português', 57), 'en': ('Inglês', 57), 'es': ('Espanhol', 57)}
MODEL_NAME = 'ggml-base-q5_1.bin'
MODEL_SIZE = 59707625
MODEL_SHA256 = '422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898'
MODEL_URL = 'https://huggingface.co/ggerganov/whisper.cpp/resolve/main/' + MODEL_NAME
MAX_SECONDS = 120


class Cancelled(Exception):
    pass


def check_cancel(cancel):
    if cancel.is_set():
        raise Cancelled()


def private_directory(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError(_('Diretório de ditado inseguro.'))
    path.chmod(0o700)
    return path


def audio_runtime_directory():
    value = os.environ.get('XDG_RUNTIME_DIR', '')
    if value and Path(value).is_absolute():
        path = Path(value)
        try:
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700:
                return path
        except OSError:
            pass
    return None


def download(url, path, cancel, progress, expected=None):
    digest = hashlib.sha256()
    size = 0
    # A única rede desta funcionalidade é o download solicitado pelo usuário.
    with requests.get(url, stream=True, timeout=(15, 20)) as response:
        response.raise_for_status()
        with path.open('xb') as output:
            path.chmod(0o600)
            for chunk in response.iter_content(128 * 1024):
                check_cancel(cancel)
                size += len(chunk)
                if size > 100 * 1024 * 1024:
                    raise ValueError(_('Download de ditado excedeu o limite.'))
                output.write(chunk)
                digest.update(chunk)
                progress(size)
    check_cancel(cancel)
    if expected and digest.hexdigest() != expected:
        raise ValueError(_('O motor de ditado falhou na verificação de integridade.'))
    return digest.hexdigest()


class SpeechBackend:
    def __init__(self, root=None, engine=None):
        from .config import DATA_DIR
        self.root = Path(root) if root else data_directory() / 'speech'
        candidates = [Path(DATA_DIR) / 'speech/whisper-cli',
                      Path(__file__).resolve().parent.parent / '.local-build/whisper/build/bin/whisper-cli']
        try:
            flags = Path('/proc/cpuinfo').read_text().split('flags', 1)[1].split('\n', 1)[0].split()
            if {'avx', 'avx2', 'f16c', 'fma', 'bmi2'}.issubset(flags):
                candidates = [Path(DATA_DIR) / 'speech/whisper-cli-avx2',
                              Path(__file__).resolve().parent.parent / '.local-build/whisper/build-avx2/bin/whisper-cli', *candidates]
        except (OSError, IndexError):
            pass
        system = shutil.which('whisper-cli')
        if system:
            candidates.append(Path(system))
        self.engine = Path(engine) if engine else next((p for p in candidates if p.is_file()), candidates[0])

    def language(self):
        try:
            path = self.root / 'settings.json'
            if path.stat().st_size <= 256:
                import json
                value = json.loads(path.read_text()).get('language')
                if value in MODELS:
                    return value
        except (OSError, ValueError, AttributeError):
            pass
        return 'pt'

    def save_language(self, language):
        import json
        if language not in MODELS:
            raise ValueError(_('Idioma de ditado inválido.'))
        private_directory(self.root)
        fd, name = tempfile.mkstemp(prefix='.settings-', dir=self.root)
        try:
            with os.fdopen(fd, 'w') as output:
                json.dump({'language': language}, output)
            Path(name).replace(self.root / 'settings.json')
        finally:
            Path(name).unlink(missing_ok=True)

    def model_path(self, language):
        if language not in MODELS:
            raise ValueError(_('Idioma de ditado inválido.'))
        return self.root / MODEL_NAME

    def ready(self, language):
        model = self.model_path(language)
        try:
            return self.engine.is_file() and os.access(self.engine, os.X_OK) and model.is_file() and model.stat().st_size == MODEL_SIZE
        except OSError:
            return False

    def prepare(self, language, cancel, progress):
        check_cancel(cancel)
        if not self.engine.is_file() or not os.access(self.engine, os.X_OK):
            raise ValueError(_('O motor Whisper.cpp não está instalado. Reinstale o Instâncias com suporte a ditado.'))
        import fcntl
        root = private_directory(self.root)
        fd = os.open(root / 'install.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError(_('Outra instalação de ditado está em andamento.')) from None
            if self.ready(language):
                return
            with tempfile.TemporaryDirectory(prefix='.install-', dir=root) as temp:
                target = Path(temp) / MODEL_NAME
                progress(_('Baixando modelo Whisper…'))
                download(MODEL_URL, target, cancel,
                         lambda n: progress(_('Modelo: %.1f de 57 MB') % (n / 1048576)), MODEL_SHA256)
                if target.stat().st_size != MODEL_SIZE:
                    raise ValueError(_('Modelo de voz incompleto.'))
                check_cancel(cancel)
                target.replace(self.model_path(language))

    def transcribe(self, audio, language, cancel):
        import array
        import wave
        check_cancel(cancel)
        if not self.ready(language):
            raise ValueError(_('Baixe o modelo de voz antes de gravar.'))
        # Rejeita formato/duração inesperados e evita alucinações sobre silêncio.
        with wave.open(str(audio), 'rb') as source:
            if ((source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 16000)
                    or source.getnframes() > 16000 * (MAX_SECONDS + 2)):
                raise ValueError(_('Formato ou duração de áudio inválidos.'))
            energy, samples = 0, 0
            while data := source.readframes(16000):
                check_cancel(cancel)
                values = array.array('h', data)
                if sys.byteorder != 'little':
                    values.byteswap()
                energy += sum(value * value for value in values)
                samples += len(values)
        if not samples or energy / samples < 64:
            return ''
        # Processo separado libera memória ao terminar e é cancelável mesmo
        # durante a inferência nativa. A aplicação continua responsiva.
        with tempfile.TemporaryDirectory(prefix='instances-transcript-') as directory:
            output = Path(directory) / 'result'
            command = [str(self.engine), '-m', str(self.model_path(language)), '-f', str(audio),
                       '-l', language, '-t', str(min(4, max(1, (os.cpu_count() or 2) - 1))),
                       '-ng', '-nt', '-np', '-otxt', '-of', str(output)]
            with tempfile.TemporaryFile() as errors:
                process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=errors,
                                           env=dict(os.environ, OMP_NUM_THREADS='4', OPENBLAS_NUM_THREADS='1'))
                try:
                    deadline = time.monotonic() + 180
                    while process.poll() is None:
                        check_cancel(cancel)
                        if time.monotonic() > deadline:
                            raise ValueError(_('A transcrição demorou demais. Tente uma gravação menor.'))
                        cancel.wait(.1)
                    check_cancel(cancel)
                    result = output.with_suffix('.txt')
                    if process.returncode or not result.is_file():
                        raise ValueError(_('Não foi possível reconhecer o áudio. Verifique o modelo de voz e tente novamente.'))
                    if result.stat().st_size > 64000:
                        raise ValueError(_('Resultado de transcrição inválido.'))
                    text = result.read_text(encoding='utf-8').strip()
                    return '' if text in ('[BLANK_AUDIO]', '[Silence]', '[silence]') else text
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait()


class MicrophoneRecorder:
    """Captura somente após ação explícita, no microfone padrão PulseAudio/PipeWire."""
    def __init__(self, path, finished, error, source_name='pulsesrc'):
        import gi
        gi.require_version('Gst', '1.0')
        from gi.repository import Gst
        self.Gst = Gst
        Gst.init(None)
        required = [source_name, 'audioconvert', 'audioresample', 'capsfilter', 'tee', 'queue', 'wavenc', 'filesink', 'appsink']
        if any(not Gst.ElementFactory.find(name) for name in required):
            raise ValueError(_('Instale GStreamer com suporte a áudio PulseAudio e WAV para usar o microfone.'))
        self.pipeline = Gst.Pipeline.new(None)
        self.finished, self.error = finished, error
        self.closed = False
        self._pcm = bytearray()
        self._pcm_lock = threading.Lock()
        source, convert, resample, caps, tee, queue, encoder, sink, appsink = [Gst.ElementFactory.make(name) for name in required]
        if source_name == 'pulsesrc':
            source.set_property('client-name', 'Instâncias — ditado')
        self.source = source
        caps.set_property('caps', Gst.Caps.from_string('audio/x-raw,format=S16LE,rate=16000,channels=1'))
        sink.set_property('location', str(path))
        appsink.set_property('emit-signals', True)
        appsink.set_property('sync', False)
        appsink.set_property('max-buffers', 8)
        appsink.connect('new-sample', self._sample)
        for element in (source, convert, resample, caps, tee, queue, encoder, sink, appsink):
            self.pipeline.add(element)
        for left, right in ((source, convert), (convert, resample), (resample, caps),
                            (caps, tee), (tee, queue), (queue, encoder), (encoder, sink), (tee, appsink)):
            if not left.link(right):
                raise ValueError(_('Não foi possível preparar o microfone.'))
        self.bus = self.pipeline.get_bus()
        self.bus.add_signal_watch()
        self.handler = self.bus.connect('message', self._message)

    def _sample(self, sink):
        sample = sink.emit('pull-sample')
        if sample is None:
            return self.Gst.FlowReturn.EOS
        buffer = sample.get_buffer()
        data = buffer.extract_dup(0, buffer.get_size())
        with self._pcm_lock:
            remaining = (MAX_SECONDS + 2) * 32000 - len(self._pcm)
            if remaining > 0:
                self._pcm.extend(data[:remaining])
        return self.Gst.FlowReturn.OK

    def read_pcm(self, offset):
        with self._pcm_lock:
            return bytes(self._pcm[offset:])

    def clear_pcm(self):
        with self._pcm_lock:
            self._pcm.clear()

    def start(self):
        if self.pipeline.set_state(self.Gst.State.PLAYING) == self.Gst.StateChangeReturn.FAILURE:
            self.close()
            raise ValueError(_('Não foi possível acessar o microfone. Verifique as permissões e o dispositivo de entrada.'))

    def stop(self):
        if not self.closed:
            self.pipeline.send_event(self.Gst.Event.new_eos())

    def _message(self, _bus, message):
        if self.closed:
            return
        if message.type == self.Gst.MessageType.ERROR:
            self.close()
            self.error(_('Não foi possível gravar. Verifique o microfone e as permissões de áudio.'))
        elif message.type == self.Gst.MessageType.EOS:
            self.close()
            self.finished()

    def close(self):
        if not self.closed:
            self.closed = True
            self.pipeline.set_state(self.Gst.State.NULL)
            self.bus.disconnect(self.handler)
            self.bus.remove_signal_watch()
