from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch
import array
import hashlib
import subprocess
import sys
import time
import wave

from instances.speech import Cancelled, SpeechBackend, download


class DownloadResponse:
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def raise_for_status(self): pass
    def iter_content(self, size): yield b'payload'


def audio_file(path, silent=False):
    with wave.open(str(path), 'wb') as output:
        output.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        output.writeframes(bytes(32000) if silent else array.array('h', [500, -500] * 8000).tobytes())


class SpeechTests(unittest.TestCase):
    def test_download_requires_matching_hash(self):
        with tempfile.TemporaryDirectory() as root, patch('instances.speech.requests.get', return_value=DownloadResponse()):
            target = Path(root) / 'model'
            with self.assertRaises(ValueError):
                download('https://example.com/model', target, threading.Event(), lambda _: None, 'invalid')
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

    def test_cancelled_download_stops_writing(self):
        cancel = threading.Event()
        cancel.set()
        with tempfile.TemporaryDirectory() as root, patch('instances.speech.requests.get', return_value=DownloadResponse()):
            target = Path(root) / 'model'
            with self.assertRaises(Cancelled):
                download('https://example.com/model', target, cancel, lambda _: None)
            self.assertEqual(target.read_bytes(), b'')

    def test_ready_and_cancellation_never_start_network_or_inference(self):
        with tempfile.TemporaryDirectory() as root, patch('instances.speech.requests.get') as get, patch('instances.speech.subprocess.Popen') as popen:
            backend = SpeechBackend(root)
            self.assertFalse(backend.ready('pt'))
            with self.assertRaises(ValueError):
                backend.transcribe('/unused', 'pt', threading.Event())
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(Cancelled):
                backend.transcribe('/unused', 'pt', cancel)
            get.assert_not_called()
            popen.assert_not_called()

    def test_prepare_verifies_integrity_and_installs_atomically(self):
        with tempfile.TemporaryDirectory() as root, patch('instances.speech.requests.get', return_value=DownloadResponse()), patch('instances.speech.MODEL_SIZE', 7), patch('instances.speech.MODEL_SHA256', hashlib.sha256(b'payload').hexdigest()):
            backend = SpeechBackend(Path(root) / 'speech', engine=sys.executable)
            backend.prepare('pt', threading.Event(), lambda _: None)
            self.assertEqual(backend.model_path('pt').read_bytes(), b'payload')
            self.assertEqual(stat.S_IMODE(backend.model_path('pt').stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(backend.root.stat().st_mode), 0o700)
            self.assertTrue(backend.ready('pt'))
            self.assertTrue(backend.ready('en'))
            self.assertFalse(list(backend.root.glob('.install-*')))

    def test_cancelled_prepare_preserves_existing_model(self):
        with tempfile.TemporaryDirectory() as root:
            backend = SpeechBackend(root, engine=sys.executable)
            backend.model_path('pt').write_bytes(b'existing')
            cancel = threading.Event()
            def stop(*args, **kwargs):
                cancel.set()
                raise Cancelled()
            with patch('instances.speech.download', side_effect=stop), self.assertRaises(Cancelled):
                backend.prepare('pt', cancel, lambda _: None)
            self.assertEqual(backend.model_path('pt').read_bytes(), b'existing')
            self.assertFalse(list(Path(root).glob('.install-*')))

    def test_silence_never_runs_native_inference(self):
        with tempfile.TemporaryDirectory() as root, patch.object(SpeechBackend, 'ready', return_value=True), patch('instances.speech.subprocess.Popen') as popen:
            audio = Path(root) / 'silent.wav'
            audio_file(audio, silent=True)
            self.assertEqual(SpeechBackend(root).transcribe(audio, 'pt', threading.Event()), '')
            popen.assert_not_called()

    def test_rejects_invalid_audio_format(self):
        with tempfile.TemporaryDirectory() as root, patch.object(SpeechBackend, 'ready', return_value=True), patch('instances.speech.subprocess.Popen') as popen:
            audio = Path(root) / 'wrong.wav'
            with wave.open(str(audio), 'wb') as output:
                output.setparams((2, 2, 44100, 0, 'NONE', 'not compressed'))
                output.writeframes(bytes(400))
            with self.assertRaises(ValueError):
                SpeechBackend(root).transcribe(audio, 'pt', threading.Event())
            popen.assert_not_called()

    def test_cancel_kills_inference_process(self):
        real_popen = subprocess.Popen
        processes = []
        def spawn(*args, **kwargs):
            process = real_popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                                 stdout=kwargs['stdout'], stderr=kwargs['stderr'])
            processes.append(process)
            return process
        cancel = threading.Event()
        timer = threading.Timer(.15, cancel.set)
        with tempfile.TemporaryDirectory() as root, patch.object(SpeechBackend, 'ready', return_value=True), patch('instances.speech.subprocess.Popen', side_effect=spawn):
            audio = Path(root) / 'test.wav'
            audio_file(audio)
            timer.start()
            try:
                start = time.monotonic()
                with self.assertRaises(Cancelled):
                    SpeechBackend(root).transcribe(audio, 'pt', cancel)
                self.assertLess(time.monotonic() - start, 2)
                self.assertIsNotNone(processes[0].poll())
            finally:
                timer.cancel()

    def test_language_persists_privately_and_invalid_config_falls_back(self):
        with tempfile.TemporaryDirectory() as root:
            backend = SpeechBackend(root)
            self.assertEqual(backend.language(), 'pt')
            backend.save_language('en')
            self.assertEqual(SpeechBackend(root).language(), 'en')
            path = Path(root) / 'settings.json'
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            with self.assertRaises(ValueError):
                backend.save_language('invalid')
            path.write_text('corrupted')
            self.assertEqual(backend.language(), 'pt')
