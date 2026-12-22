"""Segmentação incremental PCM16: pausas naturais, fila limitada e sobreposição."""
import array
import re
import sys

RATE = 16000
FRAME_BYTES = 640  # 20 ms, mono PCM16


class SpeechChunks:
    def __init__(self):
        self.pending = bytearray()
        self.audio = bytearray()
        self.voiced = False
        self.silence = 0
        self.overlap = False

    def feed(self, data, final=False):
        self.pending.extend(data)
        chunks = []
        while len(self.pending) >= FRAME_BYTES:
            frame = bytes(self.pending[:FRAME_BYTES])
            del self.pending[:FRAME_BYTES]
            values = array.array('h', frame)
            if sys.byteorder != 'little':
                values.byteswap()
            voice = sum(v * v for v in values) / len(values) >= 60 ** 2
            self.audio.extend(frame)
            if voice:
                self.voiced = True
                self.silence = 0
            else:
                self.silence += 1
            pause = self.silence >= 30 and len(self.audio) >= RATE * 2 * 2
            limit = len(self.audio) >= RATE * 2 * 6
            if pause or limit:
                if self.voiced:
                    chunks.append((bytes(self.audio), self.overlap))
                # Sobrepõe 400 ms apenas no corte por tempo, evitando perder
                # palavras contínuas. Em pausas, frases repetidas são legítimas.
                tail = self.audio[-int(RATE * 2 * .4):] if limit and not pause and self.voiced else bytearray()
                self.audio = bytearray(tail)
                self.overlap = bool(tail)
                self.voiced = False
                self.silence = 0
        if final:
            self.audio.extend(self.pending)
            self.pending.clear()
            if self.voiced and self.audio:
                chunks.append((bytes(self.audio), self.overlap))
            self.audio.clear()
            self.voiced = False
        return chunks


def new_words(previous, current, overlap):
    if not overlap or not previous:
        return current.strip()
    old, new = previous.split(), current.split()
    normalize = lambda word: re.sub(r'\W+', '', word).casefold()
    for count in range(min(12, len(old), len(new)), 0, -1):
        if ([normalize(w) for w in old[-count:]] == [normalize(w) for w in new[:count]]
                and all(normalize(w) for w in new[:count])):
            return ' '.join(new[count:])
    return current.strip()
