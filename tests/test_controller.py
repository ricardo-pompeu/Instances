"""Regressões de estado e ciclo de vida sem criar widgets GTK."""

import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from instances.controller import InstancesController
from test_rag import documento_falso
from rag_fakes import FakeEmbeddings
from instances.vector_db import VectorDatabase


class FakeClient:
    def __init__(self):
        self.cancelar = threading.Event()
        self.interrupt_first = True
        self.requests = []
        self.thinking_requests = []

    def iniciar(self):
        self.cancelar.clear()

    def parar(self, worker=None):
        self.cancelar.set()

    def iterar_resposta(self, model, messages, think=None, activity=None):
        self.requests.append(messages)
        self.thinking_requests.append(think)
        if self.interrupt_first:
            self.interrupt_first = False
            yield 'parcial'
            self.cancelar.set()
            raise AttributeError("'NoneType' object has no attribute 'read'")
        yield 'nova resposta'


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.jobs = []
        self.callbacks = []
        self.client = FakeClient()
        self.embeddings = FakeEmbeddings()
        self.controller = InstancesController(
            client=self.client, worker=self.jobs.append,
            dispatch=self.callbacks.append,
            embeddings=self.embeddings,
        )
        self.addCleanup(self.controller.fechar)
        self.controller.servico_ativo = True
        self.controller.modelos = ['modelo']
        self.conversa = self.controller.nova_conversa('modelo')

    def drain(self):
        while self.callbacks:
            self.callbacks.pop(0)()

    def run_job(self):
        self.jobs.pop(0)()
        self.drain()

    def indexar(self, doc, conversa=None):
        target = conversa if conversa is not None else self.conversa
        with patch('instances.controller.carregar_documento', return_value=doc):
            self.controller.adicionar_documentos([doc.caminho], target)
            self.run_job()

    def test_cancelamento_preserva_pergunta_e_permite_continuar(self):
        self.controller.gerar('primeira pergunta', 'modelo')
        self.run_job()
        self.assertFalse(self.controller.gerando)
        self.assertIn('Geração interrompida.', self.conversa.mensagens[-1].texto)
        self.assertEqual(self.conversa.historico, [
            {'role': 'user', 'content': 'primeira pergunta'},
        ])
        self.controller.gerar('segunda pergunta', 'modelo')
        self.run_job()
        self.assertEqual(self.client.requests[-1], [
            {'role': 'user', 'content': 'primeira pergunta'},
            {'role': 'user', 'content': 'segunda pergunta'},
        ])
        self.assertEqual(self.conversa.ultima_resposta, 'nova resposta')
        self.assertFalse(self.controller.gerando)

    def test_fechar_descarta_callbacks_pendentes(self):
        signals = []
        self.controller.connect('message-updated', lambda *_: signals.append(True))
        self.controller.gerar('pergunta', 'modelo')
        self.jobs.pop(0)()
        self.controller.fechar()
        self.drain()
        self.assertEqual(signals, [])
        self.assertEqual(self.conversa.mensagens[-1].texto, 'Gerando resposta…')

    def test_rag_adiciona_contexto_transitorio_e_fontes_na_resposta(self):
        self.client.interrupt_first = False
        self.indexar(documento_falso())
        self.controller.gerar('Qual o prazo de entrega?', 'modelo')
        self.run_job()
        request = self.client.requests[-1]
        self.assertEqual(request[0]['role'], 'system')
        self.assertIn('15 dias', request[0]['content'])
        self.assertIn('guia.txt', self.conversa.mensagens[-1].fontes)
        self.assertIn('guia.txt', self.conversa.ultima_resposta)
        self.assertEqual([m['role'] for m in self.conversa.historico], ['user', 'assistant'])
        doc = self.conversa.documentos[0]
        self.controller.remover_documento(self.conversa, doc)
        self.controller.gerar('Outra pergunta', 'modelo')
        self.run_job()
        self.assertTrue(all(m['role'] != 'system' for m in self.client.requests[-1]))

    def test_rag_explique_o_texto_envia_anexo_ao_modelo(self):
        self.client.interrupt_first = False
        self.indexar(documento_falso())
        self.controller.gerar('explique o texto', 'modelo')
        self.run_job()
        request = self.client.requests[-1]
        self.assertEqual(request[0]['role'], 'system')
        self.assertIn('15 dias', request[0]['content'])
        self.assertIn('guia.txt', self.conversa.mensagens[-1].fontes)
        self.assertNotIn('nenhum trecho relevante', self.conversa.mensagens[-1].fontes)

    def test_raciocinio_e_por_conversa_e_snapshot_na_geracao(self):
        self.client.interrupt_first = False
        self.conversa.raciocinio = False
        self.controller.gerar('Resposta direta', 'modelo')
        self.conversa.raciocinio = True
        self.run_job()
        self.assertIs(self.client.thinking_requests[-1], False)
        outra = self.controller.nova_conversa('modelo')
        self.assertIsNone(outra.raciocinio)
        outra.raciocinio = 'low'
        self.controller.gerar('Outra resposta', 'modelo')
        self.run_job()
        self.assertEqual(self.client.thinking_requests[-1], 'low')

    def test_rag_tambem_respeita_raciocinio_desativado(self):
        self.client.interrupt_first = False
        self.indexar(documento_falso())
        self.conversa.raciocinio = False
        self.controller.gerar('Qual o prazo?', 'modelo')
        self.run_job()
        self.assertIs(self.client.thinking_requests[-1], False)
        self.assertEqual(self.client.requests[-1][0]['role'], 'system')

    def test_importacao_atomica_duplicatas_e_conversas_independentes(self):
        doc = documento_falso()
        with patch('instances.controller.carregar_documento', return_value=doc):
            self.controller.adicionar_documentos(['/tmp/guia.txt', '/tmp/guia.txt'])
            self.assertTrue(self.controller.indexando)
            with self.assertRaises(RuntimeError):
                self.controller.gerar('pergunta', 'modelo')
            outra = self.controller.nova_conversa()
            self.assertIs(self.controller.conversa_atual, outra)
            self.controller.selecionar(self.conversa)
            self.run_job()
        self.assertFalse(self.controller.indexando)
        self.assertEqual(self.conversa.documentos, [doc])
        with patch('instances.controller.carregar_documento', side_effect=ValueError('arquivo inválido')):
            self.controller.adicionar_documentos(['/tmp/invalido.pdf'])
            self.run_job()
        self.assertEqual(self.conversa.documentos, [doc])
        outra = self.controller.nova_conversa()
        self.assertEqual(outra.documentos, [])

    def test_fechar_descarta_importacao_pendente(self):
        with patch('instances.controller.carregar_documento', return_value=documento_falso()):
            self.controller.adicionar_documentos(['/tmp/guia.txt'])
            self.jobs.pop(0)()
        self.controller.fechar()
        self.drain()
        self.assertEqual(self.conversa.documentos, [])

    def test_incremental_reutiliza_vetores_e_falha_preserva_banco_anterior(self):
        self.indexar(documento_falso())
        anterior = self.conversa.indice
        anterior_path = anterior.caminho
        self.indexar(documento_falso('outro.txt', 'Outro conteúdo.'))
        self.assertEqual(sum(len(call[1]) for call in self.embeddings.calls), 2)
        self.assertFalse(Path(anterior_path).exists())
        atual = self.conversa.indice
        with patch.object(self.embeddings, 'embed', return_value=[[1, 0]]):
            self.indexar(documento_falso('falha.txt', 'Dimensões diferentes.'))
        self.assertIs(self.conversa.indice, atual)
        self.assertEqual(len(atual.documentos()), 2)
        self.assertTrue(Path(atual.caminho).exists())
        self.assertIn('dimensões', self.controller.rag_error)
        self.assertFalse(self.controller.indexando)

    def test_excluir_uma_conversa_remove_apenas_seu_banco(self):
        self.indexar(documento_falso())
        primeiro_path = self.conversa.indice.caminho
        outra = self.controller.nova_conversa()
        self.indexar(documento_falso('outro.txt'), outra)
        segundo_path = outra.indice.caminho
        self.controller.excluir_conversa(self.conversa)
        self.assertFalse(Path(primeiro_path).exists())
        self.assertTrue(Path(segundo_path).exists())
        self.assertEqual(outra.indice.documentos()[0].nome, 'outro.txt')

    def test_banco_pronto_pendente_e_descartado_ao_fechar(self):
        criados = []
        def criar(modelo):
            indice = VectorDatabase(modelo)
            criados.append(indice)
            return indice
        with (patch('instances.controller.carregar_documento', return_value=documento_falso()),
              patch('instances.controller.VectorDatabase', side_effect=criar)):
            self.controller.adicionar_documentos(['/tmp/guia.txt'])
            self.jobs.pop(0)()
        path = criados[0].caminho
        self.assertTrue(Path(path).exists())
        self.controller.fechar()
        self.drain()
        self.assertFalse(Path(path).exists())

    def test_callback_antigo_nao_atualiza_nova_geracao(self):
        self.controller.gerar('pergunta', 'modelo')
        generation = self.controller._generation
        resposta = self.conversa.mensagens[-1]
        self.run_job()
        self.controller.gerar('outra pergunta', 'modelo')
        anterior = resposta.texto
        self.controller._fragment(generation, resposta, 'atrasado', False)
        self.assertEqual(resposta.texto, anterior)

    def test_erro_inesperado_libera_estado_da_geracao(self):
        self.client.interrupt_first = False
        with patch.object(self.client, 'iterar_resposta', side_effect=OSError('falha')):
            self.controller.gerar('pergunta', 'modelo')
            with self.assertLogs('instances.controller', level='ERROR'):
                self.run_job()
        self.assertFalse(self.controller.gerando)
        self.assertIn('falha', self.conversa.mensagens[-1].texto)

    def test_falha_preserva_parcial_e_retry_nao_duplica_pergunta(self):
        def fail(*args, **kwargs):
            yield 'Texto parcial importante'
            raise OSError('falha de rede')
        with patch.object(self.client, 'iterar_resposta', fail):
            self.controller.gerar('pergunta original', 'modelo')
            with self.assertLogs('instances.controller', level='ERROR'):
                self.run_job()
        failed = self.conversa.mensagens[-1]
        self.assertTrue(failed.erro)
        self.assertIn('Texto parcial importante', failed.texto)
        self.assertEqual(failed.pergunta, 'pergunta original')
        self.client.interrupt_first = False
        self.controller.gerar(failed.pergunta, 'modelo', repetir=failed)
        self.run_job()
        self.assertEqual(sum(m.usuario for m in self.conversa.mensagens), 1)
        self.assertEqual(self.conversa.historico, [{'role': 'user', 'content': 'pergunta original'},
                                                  {'role': 'assistant', 'content': 'nova resposta'}])
        self.assertIn(failed, self.conversa.mensagens)

    def test_cancelar_indexacao_preserva_indice_e_permite_nova_importacao(self):
        self.indexar(documento_falso())
        anterior = self.conversa.indice
        with patch('instances.controller.carregar_documento', return_value=documento_falso()):
            self.controller.adicionar_documentos(['/tmp/outro.txt'])
            self.controller.cancelar_indexacao(self.conversa)
            self.run_job()
        self.assertIs(self.conversa.indice, anterior)
        self.assertTrue(self.conversa.documentos)
        self.assertFalse(self.controller.indexando)
        self.indexar(documento_falso())
        self.assertFalse(self.controller.rag_error)

    def test_renomear_valida_e_preserva_titulo_completo(self):
        title = 'Título longo ' * 15
        self.controller.renomear_conversa(self.conversa, title)
        self.assertEqual(self.conversa.titulo, title.strip())
        with self.assertRaises(ValueError):
            self.controller.renomear_conversa(self.conversa, '  ')

    def test_download_invalido_nao_inicia_operacao(self):
        with self.assertRaises(ValueError):
            self.controller.baixar('nome com espaços')
        self.assertFalse(self.controller.baixando)
        self.assertEqual(self.jobs, [])

    def test_excluir_conversas_iguais_remove_apenas_a_escolhida(self):
        outra = self.controller.nova_conversa('modelo')
        self.assertEqual(outra, self.conversa)
        self.controller.excluir_conversa(self.conversa)
        self.assertEqual(len(self.controller.conversas), 1)
        self.assertIs(self.controller.conversas[0], outra)
        self.assertIs(self.controller.conversa_atual, outra)

    def test_excluir_atual_seleciona_vizinha_e_ultima_libera_selecao(self):
        outra = self.controller.nova_conversa('modelo')
        self.controller.excluir_conversa(outra)
        self.assertIs(self.controller.conversa_atual, self.conversa)
        self.controller.excluir_conversa(self.conversa)
        self.assertIsNone(self.controller.conversa_atual)
        self.assertEqual(self.controller.conversas, [])

    def test_excluir_durante_geracao_preserva_conversa(self):
        self.controller.gerar('pergunta', 'modelo')
        with self.assertRaises(RuntimeError):
            self.controller.excluir_conversa(self.conversa)
        self.assertIs(self.controller.conversa_atual, self.conversa)
        self.assertEqual(len(self.controller.conversas), 1)

    def test_download_publica_fracao_e_limpa_estado_ao_falhar(self):
        self.controller.baixando = True
        self.controller._download_progress('modelo', 'baixando', 0.4)
        self.assertEqual(self.controller.download_fraction, 0.4)
        self.assertIn('40%', self.controller.download_status)
        notices = []
        self.controller.connect('notice', lambda _c, text: notices.append(text))
        self.controller._download_finished('modelo', 'sem espaço')
        self.assertFalse(self.controller.baixando)
        self.assertIsNone(self.controller.download_fraction)
        self.assertEqual(self.controller.download_status, '')
        self.assertIn('sem espaço', notices[0])

    def test_callback_download_descartado_apos_encerramento(self):
        self.controller._later(self.controller._download_progress,
                               'modelo', 'baixando', 0.5)
        self.controller.fechar()
        self.drain()
        self.assertEqual(self.controller.download_status, '')
        self.assertIsNone(self.controller.download_fraction)

    def test_parar_solicita_cancelamento_sem_esperar_worker(self):
        self.controller.gerar('pergunta', 'modelo')
        self.controller.parar()
        self.assertTrue(self.client.cancelar.is_set())
        self.assertFalse(self.controller.gerando)
        self.assertFalse(self.controller.interrompendo)
        self.assertIn('Geração interrompida', self.conversa.mensagens[-1].texto)

    def test_navegar_e_criar_durante_geracao_preserva_resposta_na_origem(self):
        self.client.interrupt_first = False
        self.controller.gerar('pergunta original', 'modelo')
        outra = self.controller.nova_conversa('modelo')
        outra.rascunho = 'rascunho novo'
        self.assertIs(self.controller.conversa_gerando, self.conversa)
        self.controller.selecionar(self.conversa)
        self.controller.selecionar(outra)
        self.run_job()
        self.assertIs(self.controller.conversa_atual, outra)
        self.assertEqual(outra.mensagens, [])
        self.assertEqual(outra.rascunho, 'rascunho novo')
        self.assertEqual(self.conversa.ultima_resposta, 'nova resposta')
        self.assertIsNone(self.controller.conversa_gerando)

    def test_geracao_de_outra_conversa_nao_bloqueia_exclusao_inativa(self):
        self.controller.gerar('pergunta', 'modelo')
        outra = self.controller.nova_conversa()
        self.controller.excluir_conversa(outra)
        self.assertIs(self.controller.conversa_atual, self.conversa)
        self.assertTrue(self.controller.gerando)

    def test_rajada_de_fragmentos_tem_fila_limitada_e_nao_perde_texto(self):
        self.client.interrupt_first = False
        updates = []
        self.controller.connect('message-updated', lambda _c, message: updates.append(message.texto))
        with patch.object(self.client, 'iterar_resposta', return_value=iter(['abc'] * 20_000)):
            self.controller.gerar('pergunta', 'modelo')
            self.jobs.pop(0)()
        self.assertLessEqual(len(self.callbacks), 8)
        self.drain()
        self.assertEqual(self.conversa.ultima_resposta, 'abc' * 20_000)
        self.assertLessEqual(len(updates), 2)

    def test_cancelamento_libera_interface_e_descarta_callbacks_antigos(self):
        self.controller.gerar('primeira', 'modelo')
        antiga = self.conversa.mensagens[-1]
        self.controller._fragment(self.controller._generation, antiga, 'parcial', True)
        self.controller.parar()
        self.assertFalse(self.controller.gerando)
        self.assertEqual(antiga.texto, 'parcial\n\nGeração interrompida.')
        self.client.interrupt_first = False
        self.controller.gerar('segunda', 'modelo')
        # O worker antigo ainda não iniciou: deve encerrar sem fazer a requisição.
        self.run_job()
        self.assertTrue(self.controller.gerando)
        self.run_job()
        self.assertEqual(antiga.texto, 'parcial\n\nGeração interrompida.')
        self.assertEqual(len(self.client.requests), 1)
        self.assertEqual(self.conversa.ultima_resposta, 'nova resposta')

    def test_limite_de_workers_cancelados_nao_bloqueia_navegacao(self):
        for _ in range(2):
            self.controller.gerar('pergunta', 'modelo')
            self.controller.parar()
        self.assertTrue(self.controller.aguardando_encerramento)
        outra = self.controller.nova_conversa('modelo')
        with self.assertRaisesRegex(RuntimeError, 'encerramento'):
            self.controller.gerar('pergunta', 'modelo')
        self.run_job()
        self.assertFalse(self.controller.aguardando_encerramento)
        self.assertIs(self.controller.conversa_atual, outra)

    def test_cancelamento_nao_afeta_cliente_da_proxima_geracao(self):
        clients = [FakeClient(), FakeClient()]
        for client in clients:
            client.interrupt_first = False
        self.controller._client_factory = iter(clients).__next__
        self.controller.gerar('primeira', 'modelo')
        self.controller.parar()
        self.controller.gerar('segunda', 'modelo')
        self.assertTrue(clients[0].cancelar.is_set())
        self.assertFalse(clients[1].cancelar.is_set())
        self.run_job()
        self.assertTrue(self.controller.gerando)
        self.run_job()
        self.assertFalse(clients[1].cancelar.is_set())
        self.assertEqual(clients[0].requests, [])
        self.assertEqual(len(clients[1].requests), 1)
        self.assertEqual(self.conversa.ultima_resposta, 'nova resposta')

    def test_erro_em_segundo_plano_libera_controles_e_preserva_rascunho(self):
        with patch.object(self.client, 'iterar_resposta', side_effect=OSError('falha')):
            self.controller.gerar('pergunta', 'modelo')
            outra = self.controller.nova_conversa('modelo')
            outra.rascunho = 'continuar escrevendo'
            with self.assertLogs('instances.controller', level='ERROR'):
                self.run_job()
        self.assertFalse(self.controller.gerando)
        self.assertIsNone(self.controller.conversa_gerando)
        self.assertIs(self.controller.conversa_atual, outra)
        self.assertEqual(outra.rascunho, 'continuar escrevendo')
        self.assertEqual(outra.mensagens, [])
        self.assertIn('falha', self.conversa.mensagens[-1].texto)

    def test_fases_de_atividade_distinguem_raciocinio_da_resposta(self):
        self.controller.gerar('pergunta', 'modelo')
        job = self.controller._active_generation
        self.controller._phase(job, 'thinking')
        self.drain()
        self.assertIn('raciocinando', self.controller.geracao_status)
        self.controller._phase(job, 'answer')
        self.drain()
        self.assertIn('Recebendo', self.controller.geracao_status)
