"""Banco vetorial SQLite isolado por conversa, com busca exata por cosseno."""

from collections import Counter
from contextlib import closing
from gettext import gettext as _
import math
from pathlib import Path
import sqlite3
import struct
import tempfile
import threading

from .rag import Documento, Trecho, tokens, MAX_DOCUMENTOS, MAX_TOTAL


def normalizar_vetor(vetor):
    if not isinstance(vetor, (list, tuple)) or not vetor or len(vetor) > 65536:
        raise ValueError(_('O modelo retornou um vetor inválido.'))
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not math.isfinite(v) for v in vetor):
        raise ValueError(_('O modelo retornou valores inválidos nos embeddings.'))
    norma = math.sqrt(math.fsum(v * v for v in vetor))
    if not math.isfinite(norma) or norma == 0:
        raise ValueError(_('O modelo retornou um embedding sem informação.'))
    return [v / norma for v in vetor]


class VectorDatabase:
    """Arquivo temporário real; cada operação abre sua própria conexão SQLite."""

    def __init__(self, modelo):
        self.modelo = modelo
        self._temp = tempfile.TemporaryDirectory(prefix='instances-vectors-')
        self.caminho = str(Path(self._temp.name) / 'rag.sqlite3')
        self._lock = threading.RLock()
        self._closed = False
        self._documents_cache = None
        self._references_lock = threading.Lock()
        self._references = 0
        self._close_requested = False
        self.revisao = 0
        with closing(self._conectar()) as db, db:
            db.executescript('''
                CREATE TABLE metadata (chave TEXT PRIMARY KEY, valor TEXT NOT NULL);
                CREATE TABLE documents (
                    path TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL
                );
                CREATE TABLE chunks (
                    id INTEGER PRIMARY KEY, path TEXT NOT NULL REFERENCES documents(path)
                    ON DELETE CASCADE, ordinal INTEGER NOT NULL, source TEXT NOT NULL,
                    text TEXT NOT NULL, vector BLOB NOT NULL,
                    UNIQUE(path, ordinal)
                );
            ''')
            db.execute('INSERT INTO metadata VALUES (?, ?)', ('model', modelo))
        Path(self.caminho).chmod(0o600)

    def _conectar(self):
        if self._closed:
            raise RuntimeError(_('O banco vetorial desta conversa foi fechado.'))
        db = sqlite3.connect(self.caminho)
        db.execute('PRAGMA foreign_keys = ON')
        db.execute('PRAGMA trusted_schema = OFF')
        return db

    def reter(self):
        """Impede a remoção do temporário enquanto o salvamento usa o índice."""
        with self._references_lock:
            if self._closed or self._close_requested:
                raise RuntimeError(_('O banco vetorial desta conversa foi fechado.'))
            self._references += 1
        return self

    def liberar(self):
        with self._references_lock:
            self._references -= 1
            fechar = self._references == 0 and self._close_requested
        if fechar:
            self._fechar()

    def serializar(self):
        with self._lock, closing(self._conectar()) as db:
            return db.serialize()

    @classmethod
    def restaurar(cls, modelo, dados):
        """Restaura somente tabelas de dados; não aceita views ou triggers."""
        indice = cls(modelo)
        try:
            with closing(sqlite3.connect(':memory:')) as source:
                source.deserialize(dados)
                source.execute('PRAGMA trusted_schema = OFF')
                objects = source.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
                if set(objects) != {('table', 'metadata'), ('table', 'documents'), ('table', 'chunks')}:
                    raise ValueError('Índice RAG inválido')
                if source.execute('PRAGMA quick_check').fetchone() != ('ok',):
                    raise ValueError('Índice RAG danificado')
                if source.execute("SELECT valor FROM metadata WHERE chave = 'model'").fetchone() != (modelo,):
                    raise ValueError('Modelo do índice RAG inválido')
                with closing(indice._conectar()) as target:
                    source.backup(target)
            documentos = indice.resumo_documentos()
            if (len(documentos) > MAX_DOCUMENTOS or
                    any(not isinstance(doc.tamanho, int) or doc.tamanho < 0 for doc in documentos) or
                    sum(doc.tamanho for doc in documentos) > MAX_TOTAL):
                raise ValueError('Documentos do índice RAG inválidos')
            return indice
        except Exception:
            indice.fechar()
            raise

    def copiar(self):
        copia = VectorDatabase(self.modelo)
        try:
            with self._lock, closing(self._conectar()) as source:
                with closing(copia._conectar()) as target:
                    source.backup(target)
                copia._documents_cache = self._documents_cache
                copia.revisao = self.revisao
            return copia
        except Exception:
            copia.fechar()
            raise

    def adicionar(self, documentos, embeddings, progresso, cancelar):
        """Grava tudo em uma transação; não altera o índice anterior da conversa."""
        total = sum(len(doc.trechos) for doc in documentos)
        feitos = 0
        with self._lock, closing(self._conectar()) as db, db:
            row = db.execute("SELECT valor FROM metadata WHERE chave = 'dimensions'").fetchone()
            dimensoes = int(row[0]) if row else None
            for doc in documentos:
                db.execute('INSERT INTO documents VALUES (?, ?, ?)',
                           (doc.caminho, doc.nome, doc.tamanho))
                for start in range(0, len(doc.trechos), 16):
                    if cancelar.is_set():
                        raise RuntimeError(_('Indexação cancelada.'))
                    lote = doc.trechos[start:start + 16]
                    vetores = embeddings.embed(self.modelo, [t.texto for t in lote])
                    if len(vetores) != len(lote):
                        raise ValueError(_('O modelo retornou uma quantidade incorreta de embeddings.'))
                    for offset, (trecho, vetor) in enumerate(zip(lote, vetores)):
                        vetor = normalizar_vetor(vetor)
                        if dimensoes is None:
                            dimensoes = len(vetor)
                            db.execute('INSERT INTO metadata VALUES (?, ?)',
                                       ('dimensions', str(dimensoes)))
                        if len(vetor) != dimensoes:
                            raise ValueError(_('As dimensões dos embeddings mudaram. Recrie o RAG da conversa.'))
                        db.execute('INSERT INTO chunks(path, ordinal, source, text, vector) VALUES (?, ?, ?, ?, ?)',
                                   (doc.caminho, start + offset, trecho.fonte, trecho.texto,
                                    struct.pack(f'<{dimensoes}f', *vetor)))
                    feitos += len(lote)
                    progresso(_('Criando embeddings: %(atual)s de %(total)s trechos')
                              % {'atual': feitos, 'total': total})
            if cancelar.is_set():
                raise RuntimeError(_('Indexação cancelada.'))
            self._documents_cache = None
            self.revisao += 1

    def buscar(self, vetor, limite=12):
        query = normalizar_vetor(vetor)
        with self._lock, closing(self._conectar()) as db:
            row = db.execute("SELECT valor FROM metadata WHERE chave = 'dimensions'").fetchone()
            if row is None:
                return []
            dimensoes = int(row[0])
            if len(query) != dimensoes:
                raise ValueError(_('O modelo de consulta difere do modelo usado para indexar os documentos.'))

            def cosine(blob):
                valores = struct.unpack(f'<{dimensoes}f', blob)
                return math.fsum(a * b for a, b in zip(query, valores))

            db.create_function('cosine', 1, cosine, deterministic=True)
            rows = db.execute('SELECT source, text FROM chunks ORDER BY cosine(vector) DESC, id LIMIT ?',
                              (limite,)).fetchall()
        return [Trecho(fonte, texto, Counter(tokens(texto))) for fonte, texto in rows]

    def documentos(self):
        with self._lock:
            if self._closed:
                raise RuntimeError(_('O banco vetorial desta conversa foi fechado.'))
            if self._documents_cache is not None:
                return list(self._documents_cache)
            with closing(self._conectar()) as db:
                documentos = self._ler_documentos(db)
            self._documents_cache = tuple(documentos)
            return documentos

    def resumo_documentos(self):
        """Metadados para a sidebar, sem tokenizar todos os textos na abertura."""
        with self._lock, closing(self._conectar()) as db:
            return [Documento(path, nome, (), tamanho) for path, nome, tamanho in db.execute(
                'SELECT path, name, size FROM documents ORDER BY rowid')]

    def _ler_documentos(self, db):
        docs = []
        for path, nome, tamanho in db.execute('SELECT path, name, size FROM documents ORDER BY rowid'):
            trechos = tuple(Trecho(fonte, texto, Counter(tokens(texto)))
                            for fonte, texto in db.execute(
                                'SELECT source, text FROM chunks WHERE path = ? ORDER BY ordinal', (path,)))
            docs.append(Documento(path, nome, trechos, tamanho))
        return docs

    def remover(self, caminho):
        with self._lock, closing(self._conectar()) as db, db:
            db.execute('DELETE FROM documents WHERE path = ?', (caminho,))
            self._documents_cache = None
            self.revisao += 1

    def fechar(self):
        with self._references_lock:
            self._close_requested = True
            if self._references:
                return
        self._fechar()

    def _fechar(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self._documents_cache = None
                self._temp.cleanup()
