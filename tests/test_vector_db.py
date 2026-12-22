"""Persistência, busca vetorial e isolamento real dos bancos por conversa."""

from collections import Counter
from pathlib import Path
import sqlite3
import threading
import unittest
from unittest.mock import Mock

from instances.rag import Documento, Trecho, contexto_rag, tokens
from instances.vector_db import VectorDatabase
from rag_fakes import FakeEmbeddings


def doc(nome, texto):
    return Documento('/tmp/' + nome, nome,
                     (Trecho(nome + ' — trecho 1', texto, Counter(tokens(texto))),), len(texto))


class VectorDatabaseTest(unittest.TestCase):
    def store(self, modelo='fake-embedding'):
        store = VectorDatabase(modelo)
        self.addCleanup(store.fechar)
        return store

    def adicionar(self, store, docs, embeddings=None):
        store.adicionar(docs, embeddings or FakeEmbeddings(), lambda *_: None, threading.Event())

    def test_banco_real_armazena_textos_vetores_e_modelo(self):
        store = self.store()
        self.adicionar(store, [doc('guia.txt', 'Teletrabalho disponível.')])
        with sqlite3.connect(store.caminho) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM chunks').fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT valor FROM metadata WHERE chave='model'").fetchone()[0],
                             'fake-embedding')
            self.assertIsInstance(db.execute('SELECT vector FROM chunks').fetchone()[0], bytes)
        self.assertEqual(store.documentos()[0].nome, 'guia.txt')

    def test_busca_semantica_encontra_termos_diferentes(self):
        store = self.store()
        docs = [doc('horta.txt', 'Regar plantas de manhã.'),
                doc('trabalho.txt', 'O funcionário pode exercer teletrabalho.')]
        embeddings = FakeEmbeddings()
        self.adicionar(store, docs, embeddings)
        vetor = embeddings.embed(store.modelo, ['Posso trabalhar de casa?'], consulta=True)[0]
        encontrados = store.buscar(vetor)
        self.assertIn('teletrabalho', encontrados[0].texto)
        contexto, fontes = contexto_rag(store.documentos(), 'Posso trabalhar de casa?',
                                       semanticos=encontrados)
        self.assertIn('teletrabalho', contexto)
        self.assertIn('trabalho.txt', fontes)

    def test_dois_bancos_nao_compartilham_documentos(self):
        first, second = self.store(), self.store()
        self.adicionar(first, [doc('sigilo.txt', 'Prazo secreto de 15 dias.')])
        self.assertNotEqual(first.caminho, second.caminho)
        self.assertEqual(second.buscar([1, 0, 0]), [])
        self.assertEqual(second.documentos(), [])
        second.fechar()
        self.assertTrue(Path(first.caminho).exists())

    def test_copia_incremental_preserva_vetores_e_remocao_limpa_trechos(self):
        original = self.store()
        self.adicionar(original, [doc('um.txt', 'Prazo de 15 dias.')])
        clone = original.copiar()
        self.addCleanup(clone.fechar)
        self.adicionar(clone, [doc('dois.txt', 'Plantas verdes.')])
        clone.remover('/tmp/um.txt')
        self.assertEqual([d.nome for d in clone.documentos()], ['dois.txt'])
        self.assertEqual([d.nome for d in original.documentos()], ['um.txt'])
        clone.fechar()
        self.assertFalse(Path(clone.caminho).exists())

    def test_embeddings_invalidos_e_dimensoes_incompativeis_nao_cometem_transacao(self):
        store = self.store()
        self.adicionar(store, [doc('um.txt', 'Prazo de 15 dias.')])
        for vectors in ([[1, 2]], [[float('nan'), 0, 0]], [[0, 0, 0]], [], [[True, 0, 1]]):
            with self.subTest(vectors=vectors):
                embedder = Mock()
                embedder.embed.return_value = vectors
                with self.assertRaises(ValueError):
                    self.adicionar(store, [doc('erro.txt', 'Inválido')], embedder)
                self.assertEqual(len(store.documentos()), 1)
        with self.assertRaises(ValueError):
            store.buscar([1, 2])

    def test_cancelamento_nao_grava_documento_parcial(self):
        store = self.store()
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(RuntimeError):
            store.adicionar([doc('erro.txt', 'Texto')], FakeEmbeddings(), lambda *_: None, cancel)
        self.assertEqual(store.documentos(), [])

    def test_cache_de_textos_e_invalidado_ao_adicionar_e_remover(self):
        store = self.store()
        self.adicionar(store, [doc('um.txt', 'Prazo de entrega.')])
        primeiro = store.documentos()[0]
        self.assertIs(store.documentos()[0], primeiro)
        self.adicionar(store, [doc('dois.txt', 'Plantas.')])
        self.assertEqual(len(store.documentos()), 2)
        store.remover('/tmp/um.txt')
        self.assertEqual([d.nome for d in store.documentos()], ['dois.txt'])
