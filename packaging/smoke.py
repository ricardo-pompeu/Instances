"""Verifica as dependências e a API Ollama no sandbox do pacote."""
import shutil
import subprocess

import gi
import pypdf
import requests

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Gst', '1.0')
from gi.repository import Adw, Gst, Gtk

Gst.init(None)
assert Gtk.get_major_version() == 4
assert Adw.get_major_version() == 1
assert Gst.ElementFactory.find('pulsesrc')
assert pypdf.PdfReader
assert shutil.which('whisper-cli')
subprocess.run(['whisper-cli', '--help'], capture_output=True, check=True)
response = requests.get('http://127.0.0.1:11434/api/tags', timeout=5)
response.raise_for_status()
assert isinstance(response.json()['models'], list)
print('GTK, Libadwaita, PulseAudio, PDF, Whisper e API Ollama: OK')

# Exercita o mesmo caminho que importa PDFs no RAG.
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

sys.path.insert(0, '/app/share/instances')
from instances.rag import carregar_documento

with TemporaryDirectory() as work:
    pdf = Path(work) / 'example.pdf'
    writer = pypdf.PdfWriter()
    page = writer.add_blank_page(width=300, height=200)
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({
            NameObject('/F1'): DictionaryObject({
                NameObject('/Type'): NameObject('/Font'),
                NameObject('/Subtype'): NameObject('/Type1'),
                NameObject('/BaseFont'): NameObject('/Helvetica'),
            }),
        }),
    })
    stream = DecodedStreamObject()
    stream.set_data(b'BT /F1 12 Tf 20 100 Td (Instances PDF) Tj ET')
    page[NameObject('/Contents')] = stream
    writer.write(pdf)
    assert any('Instances PDF' in chunk.texto for chunk in carregar_documento(str(pdf)).trechos)
print('Importação PDF no RAG: OK')
