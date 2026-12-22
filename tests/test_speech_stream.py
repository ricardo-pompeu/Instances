import array
import unittest
from instances.speech_stream import SpeechChunks, new_words


def voice(seconds):
    return array.array('h', [1000, -1000] * int(8000 * seconds)).tobytes()


class StreamTests(unittest.TestCase):
    def test_emits_before_end_at_pause(self):
        chunks = SpeechChunks()
        self.assertFalse(chunks.feed(voice(2)))
        result = chunks.feed(bytes(32000))
        self.assertEqual(len(result), 1)
        self.assertFalse(result[0][1])
        self.assertFalse(chunks.feed(b'', final=True))

    def test_partial_buffers_preserve_samples(self):
        chunks = SpeechChunks()
        data = voice(1)
        self.assertFalse(chunks.feed(data[:100]))
        self.assertFalse(chunks.feed(data[100:]))
        result = chunks.feed(b'', final=True)
        self.assertEqual(result[0][0], data)

    def test_continuous_speech_has_bounded_chunks_and_overlap(self):
        chunks = SpeechChunks()
        result = chunks.feed(voice(14), final=True)
        self.assertEqual(len(result), 3)
        self.assertEqual([part[1] for part in result], [False, True, True])
        self.assertTrue(all(len(part[0]) <= 6 * 32000 for part in result))

    def test_silence_does_not_launch_inference(self):
        self.assertFalse(SpeechChunks().feed(bytes(32000 * 120), final=True))

    def test_overlap_deduplicates_words_without_losing_new_text(self):
        self.assertEqual(new_words('um teste de streaming.', 'de streaming, local e privado', True), 'local e privado')
        self.assertEqual(new_words('Sim', 'sim novamente', False), 'sim novamente')
        self.assertEqual(new_words('Olá', 'outra frase', True), 'outra frase')
        self.assertEqual(new_words('Olá mundo', 'Olá mundo', True), '')
