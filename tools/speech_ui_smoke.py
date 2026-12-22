"""Exercita captura e cancelamento sem abrir um microfone real."""
import os
from pathlib import Path
import sys
import tempfile
import time
import threading
import array
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, GLib, Gtk, Pango
if not Gtk.init_check():
    raise SystemExit(77)
from instances.ui.speech_dialog import SpeechSettingsDialog
from instances.speech_session import SpeechSession

Adw.init()
Gtk.Settings.get_default().set_property('gtk-enable-animations', False)
scale = float(os.environ.get('INSTANCES_TEST_FONT_SCALE', '1'))
if scale != 1:
    font = Pango.FontDescription.from_string(Gtk.Settings.get_default().get_property('gtk-font-name'))
    font.set_size(round(font.get_size() * scale))
    Gtk.Settings.get_default().set_property('gtk-font-name', font.to_string())
def drain(until=lambda: False):
    deadline = time.monotonic() + 3
    context = GLib.MainContext.default()
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if until(): return
        time.sleep(.01)

class FakeBackend:
    installed = True
    saved_language = 'pt'
    def language(self): return self.saved_language
    def save_language(self, language): self.saved_language = language
    def ready(self, language): return self.installed
    def prepare(self, language, cancel, progress): self.installed = True
    def transcribe(self, audio, language, cancel):
        assert Path(audio).is_file()
        return 'texto ditado'

class FakeRecorder:
    instances = []
    def __init__(self, audio, done, error):
        self.audio, self.done, self.error = audio, done, error
        self.closed = False
        self.pcm = bytearray(array.array('h', [500, -500] * 16000).tobytes() + bytes(22400))
        self.instances.append(self)
    def read_pcm(self, offset): return bytes(self.pcm[offset:])
    def clear_pcm(self): self.pcm.clear()
    def start(self): pass
    def stop(self):
        self.closed = True
        self.done()
    def close(self): self.closed = True

# Pipeline real GStreamer, com tom sintético no lugar do microfone.
from instances.speech import MicrophoneRecorder
import wave
with tempfile.TemporaryDirectory() as directory:
    path = Path(directory) / 'tone.wav'
    path.touch(mode=0o600)
    completed, errors = [], []
    recorder = MicrophoneRecorder(path, lambda: completed.append(True), errors.append,
                                  source_name='audiotestsrc')
    recorder.source.set_property('is-live', True)
    recorder.start()
    drain(lambda: path.stat().st_size > 1000)
    recorder.stop()
    drain(lambda: bool(completed or errors))
    assert completed and not errors, errors
    with wave.open(str(path), 'rb') as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 16000)
        assert audio.getnframes() > 0
    assert recorder.closed

texts = []
session = SpeechSession(texts.append, backend=FakeBackend(), recorder_factory=FakeRecorder)
session.start()
assert session.state == 'recording'
audio = FakeRecorder.instances[-1].audio
assert audio.is_file() and (audio.stat().st_mode & 0o777) == 0o600
drain(lambda: session._emitted)
assert session.state == 'recording' and texts == ['texto ditado']
session.finish()
drain(lambda: session.closed)
assert texts == ['texto ditado'] and not audio.exists()
# Cancelar não insere texto e desliga a captura imediatamente.
session = SpeechSession(texts.append, backend=FakeBackend(), recorder_factory=FakeRecorder)
session.start()
recorder = FakeRecorder.instances[-1]
session.close()
drain(lambda: not recorder.audio.exists())
assert recorder.closed and not recorder.audio.exists()
assert texts == ['texto ditado']
class SlowBackend(FakeBackend):
    entered = threading.Event()
    stopped = threading.Event()
    def transcribe(self, audio, language, cancel):
        self.entered.set()
        cancel.wait(3)
        self.stopped.set()
        from instances.speech import Cancelled
        raise Cancelled()
slow = SlowBackend()
session = SpeechSession(texts.append, backend=slow, recorder_factory=FakeRecorder)
session.start()
audio = FakeRecorder.instances[-1].audio
session.finish()
drain(lambda: slow.entered.is_set())
session.close()
drain(lambda: slow.stopped.is_set() and not audio.exists())
assert not audio.exists() and texts == ['texto ditado']
class SilentBackend(FakeBackend):
    def transcribe(self, *args): return ''
session = SpeechSession(texts.append, backend=SilentBackend(), recorder_factory=FakeRecorder)
session.start()
session.finish()
drain(lambda: session.state == 'idle')
assert 'Nenhuma fala' in session.message and texts == ['texto ditado']
session.close()
# Integração real com o compositor: clique inicia sem diálogo.
from instances.application import InstancesApplication
from instances.controller import InstancesController
from instances.ui.window import InstancesWindow
from gi.repository import Gio
class OfflineController(InstancesController):
    def verificar(self): pass
app = InstancesApplication()
app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
app.register(None)
controller = OfflineController()
window = InstancesWindow(app, controller)
controller.servico_ativo = True
controller.modelos = ['llama3.2:1b']
controller.emit('models-changed')
controller.emit('changed')
window.set_default_size(390, 360)
window.present()
drain()
def positions():
    return tuple((widget.get_allocation().x, widget.get_width())
                 for widget in (window.model_button, window.botao_ditado, window.composer_action))
original_positions = positions()
backend = FakeBackend()
def factory(insert, changed, **kwargs):
    return SpeechSession(insert, changed, backend=kwargs.get('backend', backend), language=kwargs.get('language'), recorder_factory=FakeRecorder)
with patch('instances.ui.window.SpeechBackend', return_value=backend), patch('instances.ui.window.SpeechSession', factory):
    window.prompt.get_buffer().set_text('rascunho')
    assert app.get_accels_for_action('win.ditar')
    window.activate_action('win.ditar', None)
    assert window.get_visible_dialog() is None
    assert window._speech_session.state == 'recording'
    assert window.botao_ditado.get_icon_name() == 'window-close-symbolic'
    assert window.botao_ditado.get_sensitive()
    assert window.composer_action.get_visible_child() is window.botao_enviar
    assert window.botao_enviar.get_action_name() == 'win.finalizar-ditado'
    assert window.botao_enviar.get_sensitive()
    assert window.model_button.get_visible()
    assert not window.model_button.get_sensitive()
    assert 'Gravando' in window.estado_geracao.get_text()
    drain()
    assert positions() == original_positions
    assert window.modelo_resumo.get_text() == 'llama3.2:1b'
    window.activate_action('win.finalizar-ditado', None)
    assert window.botao_ditado.get_icon_name() == 'window-close-symbolic'
    assert window.botao_ditado.get_sensitive()
    assert not window.botao_enviar.get_sensitive()
    drain(lambda: window._speech_session.closed)
    assert window._prompt_text() == 'rascunho texto ditado'
    assert window.model_button.get_visible()
    assert window.composer_action.get_visible_child() is window.botao_enviar
    assert not controller.conversa_atual.mensagens
    window.botao_ditado.emit('clicked')
    recorder = FakeRecorder.instances[-1]
    window.botao_ditado.emit('clicked')
    drain(lambda: not recorder.audio.exists())
    assert recorder.closed and not recorder.audio.exists()
    assert window._prompt_text() == 'rascunho texto ditado'
    window.botao_ditado.emit('clicked')
    recorder = FakeRecorder.instances[-1]
    window.nova_conversa()
    drain(lambda: not recorder.audio.exists())
    assert recorder.closed and not recorder.audio.exists()
    assert not window._speech_active()
# Configuração separada nunca abre o microfone.
count = len(FakeRecorder.instances)
backend.installed = False
dialog = SpeechSettingsDialog(backend)
dialog.present(window)
drain(lambda: dialog.get_mapped())
assert dialog.get_width() <= window.get_width()
dialog.language.set_selected(1)
assert backend.saved_language == 'en'
dialog.primary.emit('clicked')
drain(lambda: dialog.session.state == 'idle')
assert backend.installed and len(FakeRecorder.instances) == count
dialog.close()
drain(lambda: dialog.closed)
window.close()
print('Ditado direto: gravação sem diálogo, transcrição, cancelamento, troca de conversa e configurações: OK')
