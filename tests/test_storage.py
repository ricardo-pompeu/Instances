"""Persistência real em diretórios descartáveis, sem acessar dados do usuário."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from instances.conversations import Conversa, Mensagem
from instances.controller import InstancesController
from instances.storage import LocalStore, SaveWorker, data_directory, deserialize, release, serialize, snapshot
from instances.vector_db import VectorDatabase
from rag_fakes import FakeEmbeddings
from test_rag import documento_falso


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / 'private'
        self.store = LocalStore(self.directory)
        self.addCleanup(self.store.close)

    def save(self, conversas, ativa=None, gerando=None):
        state = snapshot(conversas, ativa, gerando)
        try:
            self.store.save(state)
        finally:
            release(state)

    def index(self, name='guia.txt'):
        index = VectorDatabase('fake-embedding')
        self.addCleanup(index.fechar)
        doc = documento_falso()
        if name != 'guia.txt':
            from dataclasses import replace
            doc = replace(doc, caminho='/tmp/' + name, nome=name)
        index.adicionar([doc], FakeEmbeddings(), lambda *_: None, threading.Event())
        return index

    def loaded(self):
        conversas, ativa = self.store.load()
        for conversa in conversas:
            if conversa.indice:
                self.addCleanup(conversa.indice.fechar)
        return conversas, ativa

    def test_roundtrip_conversas_rascunhos_modelos_e_selecao(self):
        primeira = Conversa(titulo='Privado <&>', modelo='modelo', raciocinio=False,
                            rascunho='rascunho\ncom acentos: ação')
        primeira.mensagens = [Mensagem(True, 'pergunta'), Mensagem(False, 'resposta', 'fontes')]
        primeira.historico = [{'role': 'user', 'content': 'pergunta'}, {'role': 'assistant', 'content': 'resposta'}]
        primeira.ultima_resposta = 'resposta\n\nfontes'
        segunda = Conversa(titulo=primeira.titulo)
        self.save([segunda, primeira], primeira)
        self.store.close()
        self.store = LocalStore(self.directory)
        self.addCleanup(self.store.close)
        result, active = self.loaded()
        self.assertEqual([c.identificador for c in result], [segunda.identificador, primeira.identificador])
        self.assertEqual(result[1], primeira)
        self.assertIs(active, result[1])
        self.assertNotEqual(result[0].identificador, result[1].identificador)

    def test_rag_persiste_sem_reler_original_e_fica_isolado(self):
        first, second = Conversa(), Conversa()
        first.indice, second.indice = self.index(), self.index('outro.md')
        first.documentos = first.indice.documentos()
        second.documentos = second.indice.documentos()
        self.save([first, second], second)
        first.indice.fechar()
        second.indice.fechar()
        with patch('instances.rag.carregar_documento', side_effect=AssertionError('Não deve reler arquivos')):
            result, active = self.loaded()
        self.assertEqual([d.nome for d in result[0].documentos], ['guia.txt'])
        self.assertEqual([d.nome for d in result[1].documentos], ['outro.md'])
        self.assertIsNone(result[0].indice._documents_cache)
        self.assertIn('15 dias', result[0].indice.buscar([1., 0., 0.])[0].texto)
        self.assertIs(active, result[1])

    def test_remover_documento_e_excluir_conversa_remove_dados_persistidos(self):
        first, second = Conversa(), Conversa()
        first.indice, second.indice = self.index(), self.index('outro.md')
        self.save([first, second], first)
        for doc in first.indice.documentos():
            first.indice.remover(doc.caminho)
        self.save([first], first)
        result, _ = self.loaded()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].documentos, [])
        with closing(self.store._connect()) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM rag WHERE id = ?', (second.identificador,)).fetchone()[0], 0)
            self.assertEqual(db.execute('PRAGMA secure_delete').fetchone()[0], 1)

    def test_indice_sem_mudancas_nao_serializa_novamente(self):
        conversa = Conversa()
        conversa.indice = self.index()
        self.save([conversa], conversa)
        conversa.rascunho = 'alteração sem modificar documentos'
        with patch.object(conversa.indice, 'serializar', side_effect=AssertionError('Cópia desnecessária')):
            self.save([conversa], conversa)

    def test_autosave_serializa_apenas_conversas_alteradas(self):
        first, second = Conversa(), Conversa()
        self.save([first, second], first)
        first.rascunho = 'novo rascunho'
        with patch('instances.storage.json.dumps', wraps=json.dumps) as dumps:
            self.save([first, second], first)
        self.assertEqual(dumps.call_count, 1)
        with patch('instances.storage.json.dumps', side_effect=AssertionError('Estado sem alterações')):
            self.save([first, second], second)
        self.assertEqual(self.loaded()[1].identificador, second.identificador)

    def test_versao_futura_e_payload_invalido_preservam_banco(self):
        conversa = Conversa(titulo='não descartar')
        self.save([conversa], conversa)
        with closing(self.store._connect()) as db, db:
            db.execute("UPDATE conversations SET payload = '{}' WHERE id = ?", (conversa.identificador,))
        with self.assertRaises(KeyError):
            self.store.load()
        with closing(self.store._connect()) as db, db:
            self.assertEqual(db.execute('SELECT count(*) FROM conversations').fetchone()[0], 1)
            db.execute('PRAGMA user_version = 999')
        self.store.close()
        with self.assertRaises(ValueError):
            LocalStore(self.directory)
        with closing(sqlite3.connect(self.directory / 'conversations.sqlite3')) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 999)

    def test_falha_de_escrita_reverte_transacao(self):
        conversa = Conversa(titulo='estado anterior')
        self.save([conversa], conversa)
        conversa.titulo = 'alteração não confirmada'
        conversa.indice = self.index()
        with patch.object(conversa.indice, 'serializar', side_effect=OSError('disco cheio')):
            with self.assertRaises(OSError):
                self.save([conversa], conversa)
        result, _ = self.loaded()
        self.assertEqual(result[0].titulo, 'estado anterior')
        self.assertEqual(result[0].documentos, [])

    def test_permissoes_privadas_e_lock_de_segunda_instancia(self):
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.directory / 'session.lock').stat().st_mode & 0o777, 0o600)
        with self.assertRaises(BlockingIOError):
            LocalStore(self.directory)

    def test_recusa_symlinks_e_hardlinks_sem_alterar_destino(self):
        target = Path(self.temp.name) / 'target'
        target.write_text('conteúdo que deve ser preservado')
        for name in ('conversations.sqlite3', 'session.lock', 'conversations.sqlite3-journal'):
            directory = Path(self.temp.name) / name.replace('.', '_')
            directory.mkdir()
            (directory / name).symlink_to(target)
            with self.assertRaises(OSError):
                LocalStore(directory)
        directory = Path(self.temp.name) / 'hardlink'
        directory.mkdir()
        os.link(target, directory / 'conversations.sqlite3')
        with self.assertRaises(ValueError):
            LocalStore(directory)
        link = Path(self.temp.name) / 'linked-dir'
        link.symlink_to(self.directory)
        with self.assertRaises(OSError):
            LocalStore(link)
        self.assertEqual(target.read_text(), 'conteúdo que deve ser preservado')

    def test_recusa_banco_corrompido_sem_sobrescrever(self):
        directory = Path(self.temp.name) / 'corrupted'
        directory.mkdir()
        path = directory / 'conversations.sqlite3'
        path.write_bytes(b'arquivo invalido privado')
        with self.assertRaises(sqlite3.DatabaseError):
            LocalStore(directory)
        self.assertEqual(path.read_bytes(), b'arquivo invalido privado')

    def test_json_invalido_e_indice_com_trigger_sao_recusados(self):
        conversa = Conversa()
        data = serialize(conversa)
        data['historico'] = [{'role': 'system', 'content': 'não executar'}]
        with self.assertRaises(ValueError):
            deserialize(conversa.identificador, json.dumps(data))
        index = self.index()
        with closing(index._conectar()) as db, db:
            db.execute('CREATE TRIGGER surpresa AFTER DELETE ON documents BEGIN DELETE FROM chunks; END')
        with self.assertRaises(ValueError):
            VectorDatabase.restaurar(index.modelo, index.serializar())

    def test_geracao_interrompida_nao_reabre_com_placeholder_infinito(self):
        conversa = Conversa(mensagens=[Mensagem(True, 'pergunta'), Mensagem(False, 'parcial')],
                            historico=[{'role': 'user', 'content': 'pergunta'}])
        self.save([conversa], conversa, conversa)
        result, _ = self.loaded()
        self.assertIn('parcial', result[0].mensagens[-1].texto)
        self.assertIn('interrompida', result[0].mensagens[-1].texto)
        self.assertEqual(result[0].historico, conversa.historico)

    def test_estado_de_erro_e_pergunta_para_retry_sao_restaurados(self):
        conversa = Conversa(mensagens=[Mensagem(False, 'Texto parcial e erro', erro=True, pergunta='Pergunta original')],
                            historico=[{'role': 'user', 'content': 'Pergunta original'}])
        self.save([conversa], conversa)
        restored, _ = self.loaded()
        self.assertTrue(restored[0].mensagens[-1].erro)
        self.assertEqual(restored[0].mensagens[-1].pergunta, 'Pergunta original')

    def test_snapshot_mantem_indice_vivo_ate_worker_terminar(self):
        conversa = Conversa()
        conversa.indice = self.index()
        path = Path(conversa.indice.caminho)
        state = snapshot([conversa], conversa)
        conversa.indice.fechar()
        self.assertTrue(path.exists())
        self.store.save(state)
        release(state)
        self.assertFalse(path.exists())

    def test_xdg_absoluto_e_fallback_para_relativo(self):
        with patch.dict(os.environ, {'XDG_DATA_HOME': '/tmp/xdg-private'}):
            self.assertEqual(data_directory().parent, Path('/tmp/xdg-private'))
        with patch.dict(os.environ, {'XDG_DATA_HOME': 'relativo'}):
            self.assertEqual(data_directory().parent, Path.home() / '.local/share')


class SaveWorkerTest(unittest.TestCase):
    def test_fila_limitada_preserva_estado_mais_recente_e_propaga_erro(self):
        entered, proceed, done = threading.Event(), threading.Event(), threading.Event()
        writes, errors = [], []
        class Store:
            def save(self, state):
                writes.append(state[1])
                if state[1] == 'primeiro':
                    entered.set()
                    proceed.wait(3)
                    raise OSError('segredo que não deve aparecer no erro')
            def close(self):
                pass
        def completed(error, callbacks):
            errors.append(error)
            for callback in callbacks:
                callback(error)
        worker = SaveWorker(Store(), completed)
        try:
            worker.submit(([], 'primeiro'))
            self.assertTrue(entered.wait(2))
            for i in range(100):
                worker.submit(([], str(i)))
            worker.submit(([], 'ultimo'), lambda error: done.set())
            proceed.set()
            self.assertTrue(done.wait(3))
            self.assertEqual(writes, ['primeiro', 'ultimo'])
            self.assertIn('Não foi possível', errors[0])
            self.assertNotIn('segredo', errors[0])
            self.assertIsNone(errors[-1])
        finally:
            proceed.set()
            worker.close()
            worker.thread.join(3)
        self.assertFalse(worker.thread.is_alive())


class PersistenceControllerTest(unittest.TestCase):
    def test_restore_em_background_preserva_rascunho_digitado_na_abertura(self):
        with tempfile.TemporaryDirectory() as directory:
            store = LocalStore(directory)
            saved = Conversa(titulo='anterior')
            state = snapshot([saved], saved)
            store.save(state)
            release(state)
            store.close()
            jobs, callbacks = [], []
            controller = InstancesController(persist=True, store_directory=directory,
                                             worker=jobs.append, dispatch=callbacks.append)
            try:
                current = controller.nova_conversa()
                current.rascunho = 'digitado antes da restauração terminar'
                jobs.pop(0)()
                while callbacks:
                    callbacks.pop(0)()
                self.assertIs(controller.conversa_atual, current)
                self.assertEqual(controller.conversas[-1].identificador, saved.identificador)
                self.assertTrue(controller.storage_available)
                finished = []
                controller.salvar_agora(lambda error: finished.append(error))
                deadline = time.monotonic() + 3
                while not finished and time.monotonic() < deadline:
                    while callbacks:
                        callbacks.pop(0)()
                    time.sleep(.005)
                self.assertEqual(finished, [''])
            finally:
                controller.fechar()
                if controller._save_writer:
                    controller._save_writer.thread.join(3)
            store = LocalStore(directory)
            try:
                result, active = store.load()
                self.assertEqual(active.rascunho, current.rascunho)
                self.assertEqual(len(result), 2)
            finally:
                store.close()
