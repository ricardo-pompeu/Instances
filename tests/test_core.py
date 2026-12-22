"""Verificações do estado das conversas e do contrato com o Ollama."""

import unittest
from unittest.mock import patch

from instances.conversations import Conversa, Mensagem
from instances.ollama import (OllamaClient, baixar_modelo, listar_modelos,
                              opcoes_raciocinio, valores_raciocinio, localidade_modelo)
from instances.service import garantir_servico_ollama


class ServiceTest(unittest.TestCase):
    def test_flatpak_desconectado_nao_tenta_iniciar_servico_no_host(self):
        with (
            patch('instances.service.in_flatpak', return_value=True),
            patch('instances.service.ollama_esta_disponivel', return_value=False),
            patch('instances.service.shutil.which') as which,
            patch('instances.service.subprocess.run') as run,
        ):
            connected, message = garantir_servico_ollama()
        self.assertFalse(connected)
        self.assertIn('Ollama', message)
        which.assert_not_called()
        run.assert_not_called()

    def test_servidor_conectado_nao_inicia_systemd(self):
        with (
            patch('instances.service.ollama_esta_disponivel', return_value=True),
            patch('instances.service.subprocess.run') as run,
        ):
            self.assertEqual(garantir_servico_ollama(), (True, 'Servidor conectado'))
        run.assert_not_called()


class RespostaFalsa:
    ok = True

    def __init__(self, dados=None, linhas=()):
        self.dados = dados
        self.linhas = linhas

    def json(self):
        return self.dados

    def iter_lines(self, **kwargs):
        return iter(self.linhas)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ConversasTest(unittest.TestCase):
    def test_conversas_tem_estado_independente(self):
        primeira = Conversa()
        segunda = Conversa()
        primeira.historico.append({"role": "user", "content": "Olá"})
        primeira.mensagens.append(Mensagem(usuario=True, texto="Olá"))
        primeira.nomear_pela_primeira_mensagem("Olá")

        self.assertEqual(primeira.titulo, "Olá")
        self.assertEqual(segunda.historico, [])
        primeira.rascunho = "texto não enviado"
        self.assertEqual(segunda.rascunho, "")
        primeira.limpar()
        self.assertEqual(primeira.titulo, "Nova conversa")
        self.assertEqual(primeira.mensagens, [])
        self.assertEqual(primeira.rascunho, "")


class OllamaTest(unittest.TestCase):
    def test_opcoes_de_raciocinio_respeitam_metadata_e_modelos_sem_suporte(self):
        self.assertEqual(valores_raciocinio({'thinking': {'values': [False, True]}}), [False, True])
        self.assertEqual(valores_raciocinio({'thinking': {'values': ['low', 'medium', 'high']}}),
                         ['low', 'medium', 'high'])
        self.assertEqual(valores_raciocinio({'thinking': {'values': [False]}}), [])
        self.assertEqual(valores_raciocinio({'capabilities': ['completion']}), [])
        self.assertEqual(valores_raciocinio({'capabilities': ['thinking']}, 'qwen3:4b'), [False, True])
        self.assertEqual(valores_raciocinio({'capabilities': ['thinking']}, 'gpt-oss:20b'),
                         ['low', 'medium', 'high'])

    def test_listagem_guarda_controles_sem_exigir_rede_na_interface(self):
        resposta = RespostaFalsa(dados={'models': [{'name': 'qwen-teste'}]})
        detalhes = RespostaFalsa(dados={'capabilities': ['completion', 'thinking'],
                                     'thinking': {'values': [False, True], 'default': True}})
        with (patch('instances.ollama.requests.get', return_value=resposta),
              patch('instances.ollama.requests.post', return_value=detalhes)):
            self.assertEqual(listar_modelos(), ['qwen-teste'])
        self.assertEqual(opcoes_raciocinio('qwen-teste'), [False, True])

    def test_localidade_distingue_local_nuvem_remoto_e_desconhecido(self):
        response = RespostaFalsa(dados={'models': [
            {'name': 'ui-local', 'capabilities': ['completion']},
            {'name': 'ui-cloud', 'capabilities': ['completion'], 'remote_host': 'https://ollama.com'},
            {'name': 'ui-remoto', 'capabilities': ['completion'], 'remote_host': 'http://servidor.local:11434'},
        ]})
        with patch('instances.ollama.requests.get', return_value=response):
            listar_modelos()
        self.assertEqual(localidade_modelo('ui-local'), 'Local')
        self.assertEqual(localidade_modelo('ui-cloud'), 'Nuvem')
        self.assertEqual(localidade_modelo('ui-remoto'), 'Remoto')
        self.assertEqual(localidade_modelo('ui-metadata-nao-carregado'), 'Não verificado')

    def test_think_false_true_e_niveis_sao_enviados_ao_ollama(self):
        for modo in (None, False, True, 'low'):
            with self.subTest(modo=modo):
                resposta = RespostaFalsa(linhas=[
                    '{"message":{"thinking":"raciocínio separado","content":""}}',
                    '{"message":{"content":"resposta final"}}',
                ])
                with patch('instances.ollama.requests.post', return_value=resposta) as post:
                    self.assertEqual(list(OllamaClient().iterar_resposta('qwen3', [], think=modo)),
                                     ['resposta final'])
                payload = post.call_args.kwargs['json']
                if modo is None:
                    self.assertNotIn('think', payload)
                else:
                    self.assertEqual(payload['think'], modo)
                    self.assertIs(type(payload['think']), type(modo))

    def test_lista_modelos_ordenados_e_filtra_modelos_sem_completion(self):
        resposta = RespostaFalsa(dados={"models": [
            {"name": "zeta:latest"},
            {"name": "embed", "capabilities": ["embedding"]},
            {"name": "Alfa", "capabilities": ["completion"]},
        ]})
        with (patch("instances.ollama.requests.get", return_value=resposta),
              patch("instances.ollama.requests.post", return_value=RespostaFalsa(dados={'capabilities': ['completion']}))):
            self.assertEqual(listar_modelos(), ["Alfa", "zeta:latest"])

    def test_fragmento_malformado_nao_passa_para_interface(self):
        resposta = RespostaFalsa(linhas=['{"message": null}'])
        cliente = OllamaClient()
        with patch("instances.ollama.requests.post", return_value=resposta):
            with self.assertRaisesRegex(RuntimeError, "mensagem inválida"):
                list(cliente.iterar_resposta("modelo", []))
        self.assertIsNone(cliente.resposta_ativa)

    def test_stream_entrega_fragmentos_e_libera_resposta(self):
        resposta = RespostaFalsa(linhas=[
            '{"message": {"content": "Olá"}}',
            '{"message": {"content": " mundo"}}',
        ])
        cliente = OllamaClient()
        with patch("instances.ollama.requests.post", return_value=resposta):
            self.assertEqual(
                list(cliente.iterar_resposta("modelo", [])), ["Olá", " mundo"]
            )
        self.assertIsNone(cliente.resposta_ativa)

    def test_stream_informa_atividade_sem_expor_raciocinio(self):
        resposta = RespostaFalsa(linhas=[
            '{"message":{"thinking":"conteúdo interno"}}',
            '{"message":{"content":"resposta"}}',
        ])
        fases = []
        with patch('instances.ollama.requests.post', return_value=resposta):
            texto = list(OllamaClient().iterar_resposta('modelo', [], activity=fases.append))
        self.assertEqual(texto, ['resposta'])
        self.assertEqual(fases, ['thinking', 'answer'])

    def test_download_informa_progresso(self):
        resposta = RespostaFalsa(linhas=[
            '{"status": "downloading", "total": 100, "completed": 40}',
            '{"status": "success"}',
        ])
        eventos = []
        with patch("instances.ollama.requests.post", return_value=resposta) as post:
            baixar_modelo("llama3.2:1b", lambda *args: eventos.append(args))
        self.assertEqual(post.call_args.kwargs["json"]["name"], "llama3.2:1b")
        self.assertEqual(eventos, [("downloading", 0.4), ("success", None)])

    def test_cancelar_fluxo_permite_nova_resposta(self):
        cliente = OllamaClient()

        class RespostaInterrompida(RespostaFalsa):
            def iter_lines(self, **kwargs):
                yield '{"message": {"content": "parcial"}}'
                raise AttributeError("'NoneType' object has no attribute 'read'")

            def close(self):
                pass

        respostas = [
            RespostaInterrompida(),
            RespostaFalsa(linhas=['{"message": {"content": "nova resposta"}}']),
        ]
        with patch("instances.ollama.requests.post", side_effect=respostas):
            fluxo = cliente.iterar_resposta("modelo", [])
            self.assertEqual(next(fluxo), "parcial")
            cliente.parar()
            self.assertEqual(list(fluxo), [])
            self.assertIsNone(cliente.resposta_ativa)

            cliente.iniciar()
            self.assertEqual(list(cliente.iterar_resposta("modelo", [])), ["nova resposta"])
            self.assertIsNone(cliente.resposta_ativa)

    def test_fechamento_agendado_nao_fecha_uma_nova_resposta(self):
        cliente = OllamaClient()
        fechadas = []

        class Resposta:
            def __init__(self, nome):
                self.nome = nome

            def close(self):
                fechadas.append(self.nome)

        cliente.resposta_ativa = Resposta('anterior')
        tarefas = []
        cliente.parar(tarefas.append)
        cliente.iniciar()
        cliente.resposta_ativa = Resposta('nova')
        tarefas.pop()()
        self.assertEqual(fechadas, ['anterior'])
        self.assertFalse(cliente.cancelar.is_set())


if __name__ == "__main__":
    unittest.main()
