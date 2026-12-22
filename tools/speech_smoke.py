"""Teste real com voz sintética; não acessa nem grava o microfone."""
import argparse
from pathlib import Path
import subprocess
import sys
import threading
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from instances.speech import SpeechBackend

parser = argparse.ArgumentParser()
parser.add_argument('--download', action='store_true')
parser.add_argument('--root', default='.local-build/whisper-model-test')
args = parser.parse_args()
backend = SpeechBackend(args.root)
cancel = threading.Event()
last = ['']
def progress(message):
    # Evita log de cada chunk.
    message = message.split(':')[0]
    if message != last[0]:
        print(message, flush=True)
        last[0] = message
if not backend.ready('pt'):
    if not args.download:
        raise SystemExit('Execute com --download para baixar modelo oficial.')
    backend.prepare('pt', cancel, progress)
import tempfile
with tempfile.TemporaryDirectory(prefix='instances-speech-test-') as temp:
    audio = Path(temp) / 'sample.wav'
    native = Path(temp) / 'native.wav'
    subprocess.run(['espeak-ng', '-v', 'pt-br', '-s', '170', '-w', str(native),
                    'Olá. Bom dia. Tudo bem? Hoje vamos conversar sobre inteligência artificial.'], check=True)
    # Reamostragem GStreamer local, sem abrir dispositivo de áudio.
    import gi
    gi.require_version('Gst', '1.0')
    from gi.repository import Gst
    Gst.init(None)
    pipeline = Gst.parse_launch('filesrc name=input ! wavparse ! audioconvert ! audioresample ! audio/x-raw,format=S16LE,rate=16000,channels=1 ! wavenc ! filesink name=output')
    pipeline.get_by_name('input').set_property('location', str(native))
    pipeline.get_by_name('output').set_property('location', str(audio))
    pipeline.set_state(Gst.State.PLAYING)
    message = pipeline.get_bus().timed_pop_filtered(15 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
    pipeline.set_state(Gst.State.NULL)
    assert message and message.type == Gst.MessageType.EOS
    text = backend.transcribe(audio, 'pt', cancel)
    assert text and any(word in text for word in ('bem', 'inteligência', 'artificial')), text
    print('Transcrição real, local, de fala sintética:', text)
    silent = Path(temp) / 'silence.wav'
    with wave.open(str(silent), 'wb') as output:
        output.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        output.writeframes(bytes(32000))
    assert not backend.transcribe(silent, 'pt', cancel)
    print('Silêncio não gera mensagem: OK')
