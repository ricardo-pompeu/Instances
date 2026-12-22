"""Teste opcional com Ollama real; usa apenas documentos fictícios.

No automático pode baixar o modelo de embeddings se não houver um instalado.
"""

import argparse
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import threading

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from instances.ollama import OllamaEmbeddings
from instances.rag import carregar_documento, contexto_rag
from instances.vector_db import VectorDatabase


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', default=None)
    args = parser.parse_args()
    last_bucket = None
    last_status = None

    def progress(text):
        nonlocal last_bucket, last_status
        match = re.search(r'(\d+)%', text)
        if match:
            bucket = int(match.group(1)) // 10
            if bucket == last_bucket:
                return
            last_bucket = bucket
        elif text == last_status:
            return
        last_status = text
        print(text, flush=True)

    embeddings = OllamaEmbeddings()
    cancel = threading.Event()
    modelo = embeddings.preparar(args.model, progress, cancel)
    print(f'Modelo: {modelo}', flush=True)
    store = VectorDatabase(modelo)
    try:
        with tempfile.TemporaryDirectory(prefix='instances-rag-test-') as folder:
            path = Path(folder)
            (path / 'trabalho.txt').write_text(
                'A empresa permite teletrabalho três dias por semana. '
                'O funcionário deve combinar os dias com a chefia.', encoding='utf-8')
            (path / 'horta.txt').write_text(
                'A horta deve ser regada pela manhã. Adube o solo a cada mês.', encoding='utf-8')
            documentos = [carregar_documento(str(path / nome))
                          for nome in ('horta.txt', 'trabalho.txt')]
            store.adicionar(documentos, embeddings, progress, cancel)
        consulta = 'Posso trabalhar de casa?'
        vetor = embeddings.embed(modelo, [consulta], consulta=True)[0]
        results = store.buscar(vetor)
        assert results and 'trabalho.txt' in results[0].fonte, results
        contexto, fontes = contexto_rag(store.documentos(), consulta, semanticos=results)
        assert 'teletrabalho' in contexto
        assert 'trabalho.txt' in fontes
        with sqlite3.connect(store.caminho) as db:
            count = db.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]
        print(f'OK: {count} vetores gravados; consulta semântica recuperou {results[0].fonte}', flush=True)
    finally:
        store.fechar()


if __name__ == '__main__':
    main()
