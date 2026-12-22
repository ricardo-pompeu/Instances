"""Valida streaming real com amostra pública, sem abrir um microfone."""
from pathlib import Path
import sys
import tempfile
import time
import wave
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gi
gi.require_version('Gst', '1.0')
from gi.repository import Gst, GLib
from instances.speech import SpeechBackend, MicrophoneRecorder
from instances.speech_session import SpeechSession
Gst.init(None)
fixture = Path('.local-build/whisper/whisper.cpp-1.9.5/samples/jfk.wav')
with wave.open(str(fixture), 'rb') as source:
    assert source.getframerate() == 16000
    audio = source.readframes(source.getnframes()) * 2

class FeedRecorder(MicrophoneRecorder):
    def __init__(self, path, finished, error):
        super().__init__(path, finished, error, source_name='appsrc')
        self.source.set_property('caps', Gst.Caps.from_string('audio/x-raw,format=S16LE,rate=16000,channels=1,layout=interleaved'))
        self.source.set_property('format', Gst.Format.TIME)
        self.source.set_property('is-live', True)
        self.offset = 0
        self.feed_timer = 0
    def start(self):
        super().start()
        self.feed_timer = GLib.timeout_add(250, self.feed)
    def feed(self):
        if self.closed:
            self.feed_timer = 0
            return False
        data = audio[self.offset:self.offset + 8000]
        if not data:
            self.feed_timer = 0
            self.source.emit('end-of-stream')
            return False
        buffer = Gst.Buffer.new_allocate(None, len(data), None)
        buffer.fill(0, data)
        buffer.pts = self.offset * Gst.SECOND // 32000
        buffer.duration = len(data) * Gst.SECOND // 32000
        self.offset += len(data)
        self.source.emit('push-buffer', buffer)
        return True
    def close(self):
        if self.feed_timer:
            GLib.source_remove(self.feed_timer)
            self.feed_timer = 0
        super().close()

def make_recorder(*args):
    try:
        return FeedRecorder(*args)
    except Exception:
        import traceback
        traceback.print_exc()
        raise

results = []
start = time.monotonic()
session = SpeechSession(lambda text: results.append((session.state, text)),
                        backend=SpeechBackend('.local-build/whisper-model-test'),
                        recorder_factory=make_recorder, language='en')
session.start()
context = GLib.MainContext.default()
deadline = start + 120
try:
    while not session.closed and time.monotonic() < deadline:
        while context.pending(): context.iteration(False)
        time.sleep(.01)
    assert session.closed and not session.error, session.message
    assert any(state == 'recording' for state, text in results), results
    assert 'country' in ' '.join(text for state, text in results).lower(), results
    print('Streaming Whisper real: texto recebido durante a gravação; finalização e limpeza: OK')
    print('Trechos:', len(results))
finally:
    session.close()
