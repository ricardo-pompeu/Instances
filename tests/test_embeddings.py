"""Contrato da API de embeddings e seleção automática, sem acessar a rede."""

import threading
import unittest
from unittest.mock import Mock, patch

from instances.ollama import OllamaEmbeddings, OllamaError, listar_modelos


def response(dados, status=200):
    obj = Mock(ok=status == 200, status_code=status)
    obj.json.return_value = dados
    return obj


class EmbeddingsTest(unittest.TestCase):
    def test_automatico_prefere_modelo_de_embeddings_instalado(self):
        with (patch('instances.ollama.requests.get', return_value=response({'models': [
                {'name': 'chat'}, {'name': 'nomic-embed-text:latest'}, {'name': 'embeddinggemma:latest'}]})),
              patch('instances.ollama.requests.post', return_value=response({'capabilities': ['embedding']})),
              patch('instances.ollama.baixar_modelo') as pull):
            nome = OllamaEmbeddings().preparar(None, lambda *_: None, threading.Event())
        self.assertEqual(nome, 'embeddinggemma:latest')
        pull.assert_not_called()

    def test_automatico_baixa_padrao_quando_nao_ha_modelo_compativel(self):
        with (patch('instances.ollama.requests.get', return_value=response({'models': []})),
              patch('instances.ollama.requests.post', side_effect=[
                  response({'error': 'not found'}, 404), response({'capabilities': ['embedding']})]),
              patch('instances.ollama.baixar_modelo') as pull):
            nome = OllamaEmbeddings().preparar(None, lambda *_: None, threading.Event())
        self.assertEqual(nome, 'embeddinggemma')
        self.assertEqual(pull.call_args.args[0], nome)

    def test_modelo_manual_precisa_suportar_embeddings(self):
        with patch('instances.ollama.requests.post', return_value=response({'capabilities': ['completion']})):
            with self.assertRaisesRegex(OllamaError, 'não gera embeddings'):
                OllamaEmbeddings().preparar('chat', lambda *_: None, threading.Event())

    def test_api_lotes_prefixos_e_truncamento_desativado(self):
        with patch('instances.ollama.requests.post', return_value=response({'embeddings': [[1, 0], [0, 1]]})) as post:
            vectors = OllamaEmbeddings().embed('embeddinggemma', ['um', 'dois'])
        self.assertEqual(len(vectors), 2)
        self.assertEqual(post.call_args.args[0].split('/')[-1], 'embed')
        self.assertEqual(post.call_args.kwargs['json'], {
            'model': 'embeddinggemma', 'input': ['title: none | text: um', 'title: none | text: dois'],
            'truncate': False})
        with patch('instances.ollama.requests.post', return_value=response({'embeddings': [[1, 0]]})) as post:
            OllamaEmbeddings().embed('embeddinggemma', ['pergunta'], consulta=True)
        self.assertEqual(post.call_args.kwargs['json']['input'], ['task: search result | query: pergunta'])

    def test_resposta_com_quantidade_incorreta_nao_vira_indice(self):
        with patch('instances.ollama.requests.post', return_value=response({'embeddings': []})):
            with self.assertRaises(OllamaError):
                OllamaEmbeddings().embed('embeddinggemma', ['texto'])

    def test_modelo_de_embeddings_nao_aparece_no_seletor_de_chat(self):
        with (patch('instances.ollama.requests.get', return_value=response({'models': [
                {'name': 'chat-model'}, {'name': 'embeddinggemma'}]})),
              patch('instances.ollama.requests.post', side_effect=[
                  response({'capabilities': ['completion']}), response({'capabilities': ['embedding']})])):
            self.assertEqual(listar_modelos(), ['chat-model'])
