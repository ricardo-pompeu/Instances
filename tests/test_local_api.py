"""Contrato, isolamento e HTTP loopback da API; nunca usa modelos reais."""

import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import GLib

from instances.controller import InstancesController
from instances.local_api import APIError, digest_key, validate_origins
from instances.storage import LocalStore, release, snapshot, serialize, deserialize
from instances.vector_db import VectorDatabase
from rag_fakes import FakeEmbeddings
from test_rag import documento_falso


class Client:
    def __init__(self):
        self.cancelar = threading.Event()
        self.requests = []
        self.thinks = []

    def iniciar(self):
        self.cancelar.clear()

    def parar(self, worker=None):
        self.cancelar.set()

    def iterar_resposta(self, model, messages, think=None):
        self.requests.append(messages)
        self.thinks.append(think)
        yield 'Resposta de teste'


class APITest(unittest.TestCase):
    def setUp(self):
        self.clients = []
        def factory():
            client = Client()
            self.clients.append(client)
            return client
        self.controller = InstancesController(api_port=0, api_client_factory=factory,
                                             embeddings=FakeEmbeddings())
        self.addCleanup(self.controller.fechar)
        self.controller.servico_ativo = True
        self.controller.modelos = ['modelo']
        self.conversa = self.controller.nova_conversa('modelo')

    def configure(self, conversa=None, enabled=True, origins=None, renovar=False):
        with patch.object(self.controller.api, 'start'):
            return self.controller.configurar_api(conversa or self.conversa, enabled, origins or [], renovar)

    def test_chave_privativa_por_conversa_e_persistencia_somente_do_hash(self):
        key = self.configure()
        other = self.controller.nova_conversa('modelo')
        other_key = self.configure(other)
        self.assertNotEqual(key, other_key)
        self.assertEqual(digest_key(key), self.conversa.api_digest)
        data = json.dumps(serialize(self.conversa))
        self.assertNotIn(key, data)
        restored = deserialize(self.conversa.identificador, data)
        self.assertTrue(restored.api_enabled)
        self.assertEqual(restored.api_digest, digest_key(key))
        with self.assertRaises(APIError) as ctx:
            self.controller.api.acquire(other.identificador, key)
        self.assertEqual(ctx.exception.status, 401)

    def test_renovar_revoga_chave_e_desativar_impede_acesso(self):
        old = self.configure()
        new = self.configure(renovar=True)
        self.assertNotEqual(old, new)
        with self.assertRaises(APIError):
            self.controller.api.acquire(self.conversa.identificador, old)
        self.configure(enabled=False)
        with self.assertRaises(APIError):
            self.controller.api.acquire(self.conversa.identificador, new)

    def test_origens_explicitas_sem_curinga_null_ou_caminhos(self):
        self.assertEqual(validate_origins(['http://localhost:3000', 'https://example.com']),
                         ['http://localhost:3000', 'https://example.com'])
        for invalid in ('*', 'null', 'file:///tmp/site', 'http://localhost:3000/',
                        'https://user:pass@example.com', 'https://example.com/path',
                        'http://localhost:0', 'http://localhost\x00', 'https://example.com?query'):
            with self.subTest(origin=invalid), self.assertRaises(ValueError):
                validate_origins([invalid])

    def test_inferencia_usa_contexto_rag_e_think_sem_mutar_chat(self):
        key = self.configure()
        self.conversa.historico = [{'role': 'user', 'content': 'contexto original'}]
        self.conversa.raciocinio = False
        self.conversa.rascunho = 'não perder'
        index = VectorDatabase('fake')
        index.adicionar([documento_falso()], FakeEmbeddings(), lambda *_: None, threading.Event())
        self.conversa.indice = index
        self.conversa.documentos = index.documentos()
        job = self.controller.api.acquire(self.conversa.identificador, key)
        try:
            with self.assertRaises(RuntimeError):
                self.controller.gerar('outra pergunta', 'modelo')
            with self.assertRaises(RuntimeError):
                self.controller.excluir_conversa(self.conversa)
            result = self.controller.api.generate(job, 'Qual o prazo?')
            self.assertIn('15 dias', self.clients[-1].requests[0][0]['content'])
            self.assertIs(self.clients[-1].thinks[0], False)
            self.assertEqual(result['response'], 'Resposta de teste')
            self.assertIn('guia.txt', result['sources'])
            self.assertEqual(self.conversa.historico, [{'role': 'user', 'content': 'contexto original'}])
            self.assertFalse(self.conversa.mensagens)
            self.assertEqual(self.conversa.rascunho, 'não perder')
        finally:
            job['index'].liberar()
            self.controller.api.finished(job)

    def test_chamada_concorrente_retorna_429(self):
        key = self.configure()
        job = self.controller.api.acquire(self.conversa.identificador, key)
        try:
            with self.assertRaises(APIError) as ctx:
                self.controller.api.acquire(self.conversa.identificador, key)
            self.assertEqual(ctx.exception.status, 429)
        finally:
            self.controller.api.finished(job)

    def test_desativar_cancela_chamada_em_andamento(self):
        key = self.configure()
        job = self.controller.api.acquire(self.conversa.identificador, key)
        self.configure(enabled=False)
        self.assertTrue(job['client'].cancelar.is_set())
        self.assertIsNone(self.controller.conversa_api)
        with self.assertRaises(APIError):
            self.controller.api.check_valid(job)
        self.controller.api.finished(job)

    def test_cancelamentos_api_tem_limite_compartilhado_com_interface(self):
        key = self.configure()
        jobs = []
        for _ in range(2):
            jobs.append(self.controller.api.acquire(self.conversa.identificador, key))
            self.controller.parar()
        self.assertTrue(self.controller.aguardando_encerramento)
        with self.assertRaises(APIError) as ctx:
            self.controller.api.acquire(self.conversa.identificador, key)
        self.assertEqual(ctx.exception.status, 429)
        self.controller.api.finished(jobs.pop())
        self.assertFalse(self.controller.aguardando_encerramento)
        self.controller.api.finished(jobs.pop())

    def test_retirar_origem_cancela_resposta_antes_de_entregar(self):
        origin = 'http://localhost:3000'
        key = self.configure(origins=[origin])
        job = self.controller.api.acquire(self.conversa.identificador, key, origin)
        self.configure(origins=[])
        self.assertTrue(job['client'].cancelar.is_set())
        with self.assertRaises(APIError):
            self.controller.api.check_valid(job)
        self.controller.api.finished(job)

    def test_excluir_conversa_remove_autorizacao(self):
        key = self.configure()
        self.controller.excluir_conversa(self.conversa)
        self.assertNotIn(self.conversa.identificador, self.controller.api_keys)
        with self.assertRaises(APIError) as ctx:
            self.controller.api.acquire(self.conversa.identificador, key)
        self.assertEqual(ctx.exception.status, 401)


@unittest.skipUnless(os.environ.get('INSTANCES_TEST_HTTP') == '1', 'Teste HTTP loopback opcional')
class HTTPTest(APITest):
    def setUp(self):
        super().setUp()
        self.key = self.controller.configurar_api(self.conversa, True, ['http://localhost:3000'])
        self.port = self.controller.api.port
        self.path = '/v1/conversations/' + self.conversa.identificador + '/chat'

    def request(self, method='POST', path=None, data=None, headers=None):
        result, error = [], []
        def run():
            connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=8)
            try:
                base = {'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json'}
                base.update(headers or {})
                body = json.dumps({'message': 'Olá'} if data is None else data).encode()
                connection.request(method, path or self.path, body=body, headers=base)
                response = connection.getresponse()
                result.append((response.status, dict(response.getheaders()), response.read()))
            except Exception as exc:
                error.append(exc)
            finally:
                connection.close()
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        context = GLib.MainContext.default()
        while thread.is_alive() and time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            time.sleep(.002)
        thread.join(.1)
        while context.pending():
            context.iteration(False)
        if error:
            raise error[0]
        self.assertFalse(thread.is_alive())
        return result[0]

    def test_http_resposta_autenticada_loopback_e_sem_cache(self):
        status, headers, body = self.request()
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)['response'], 'Resposta de teste')
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(self.controller.api.server.server_address[0], '127.0.0.1')
        self.assertIsNone(self.controller.conversa_api)

    def test_http_chave_continua_valida_apos_restaurar_armazenamento(self):
        with tempfile.TemporaryDirectory() as directory:
            store = LocalStore(directory)
            state = snapshot([self.conversa], self.conversa)
            try:
                store.save(state)
            finally:
                release(state)
                store.close()
            restored = InstancesController(persist=True, store_directory=directory,
                                           api_port=0, api_client_factory=Client)
            original, original_port = self.controller, self.port
            try:
                context = GLib.MainContext.default()
                deadline = time.monotonic() + 5
                while restored.carregando_conversas and time.monotonic() < deadline:
                    while context.pending():
                        context.iteration(False)
                    time.sleep(.002)
                self.assertTrue(restored.storage_available)
                self.assertIsNotNone(restored.api.server)
                self.assertEqual(restored.api_keys, {})
                restored.servico_ativo = True
                restored.modelos = ['modelo']
                self.controller, self.port = restored, restored.api.port
                self.assertEqual(self.request()[0], 200)
            finally:
                self.controller, self.port = original, original_port
                restored.fechar()
                if restored._save_writer:
                    restored._save_writer.thread.join(3)

    def test_http_auth_isolamento_e_host(self):
        for headers in ({'Authorization': ''}, {'Authorization': 'Bearer inválido'}):
            self.assertEqual(self.request(headers=headers)[0], 401)
        other = self.controller.nova_conversa('modelo')
        self.controller.configurar_api(other, True, [])
        self.assertEqual(self.request(path='/v1/conversations/' + other.identificador + '/chat')[0], 401)
        self.assertEqual(self.request(headers={'Host': 'malicioso.example'})[0], 403)
        self.assertEqual(self.request(path=self.path + '?key=' + self.key)[0], 404)

    def test_http_cors_preflight_e_origem_nao_autorizada(self):
        self.assertEqual(self.request(headers={'Origin': 'https://malicioso.example'})[0], 403)
        status, headers, _ = self.request(method='OPTIONS', headers={
            'Origin': 'http://localhost:3000', 'Access-Control-Request-Method': 'POST',
            'Access-Control-Request-Headers': 'authorization,content-type'})
        self.assertEqual(status, 204)
        self.assertEqual(headers['Access-Control-Allow-Origin'], 'http://localhost:3000')
        self.assertEqual(self.request(headers={'Origin': 'http://localhost:3000', 'Authorization': ''})[0], 401)
        self.assertEqual(self.request(headers={'Origin': 'http://localhost:3000'})[0], 200)

    def test_http_limites_e_formato_sem_override_de_modelo(self):
        self.assertEqual(self.request(data={'message': 'x', 'model': 'outro'})[0], 400)
        self.assertEqual(self.request(data={'message': 'x' * 16001})[0], 400)
        self.assertEqual(self.request(headers={'Content-Type': 'text/plain'})[0], 415)
        self.assertEqual(self.request(data={'message': 'x' * 70000})[0], 413)
        self.assertEqual(self.request(method='GET')[0], 405)
        self.controller.gerando = True
        self.assertEqual(self.request()[0], 429)
        self.controller.gerando = False

    def test_http_falha_do_modelo_nao_expoe_dados(self):
        with patch.object(Client, 'iterar_resposta', side_effect=ValueError('segredo /home/user/documento.pdf')):
            status, _, body = self.request()
        self.assertEqual(status, 502)
        self.assertNotIn(b'segredo', body)
        self.assertIsNone(self.controller.conversa_api)

    def test_http_revogacao_e_limite_de_resposta(self):
        old = self.key
        self.key = self.controller.configurar_api(self.conversa, True, [], renovar=True)
        self.assertEqual(self.request(headers={'Authorization': 'Bearer ' + old})[0], 401)
        with patch('instances.local_api.MAX_OUTPUT', 2):
            self.assertEqual(self.request()[0], 502)
        self.assertIsNone(self.controller.conversa_api)
        self.controller.configurar_api(self.conversa, False, [])
        self.assertEqual(self.request()[0], 401)
