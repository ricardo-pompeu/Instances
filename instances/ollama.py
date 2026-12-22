"""Comunicação local com o servidor Ollama, sem dependências da interface."""

import json
import threading
from collections.abc import Callable, Iterator
from gettext import gettext as _
from urllib.parse import urlsplit

import requests

from .config import OLLAMA_URL

_model_info_cache = {}
_thinking_options = {}
_model_locations = {}


def localidade_modelo(nome):
    if not nome:
        return ''
    return _model_locations.get(nome, _('Nuvem') if nome.rsplit(':', 1)[-1].endswith('cloud') else _('Não verificado'))


def valores_raciocinio(dados: dict, nome: str = '') -> list[bool | str]:
    """Usa os controles declarados pelo Ollama, com fallback para versões antigas."""
    metadata = dados.get('thinking')
    if isinstance(metadata, dict):
        valores = metadata.get('values', [])
        if not isinstance(valores, list):
            return []
        opcoes = []
        for value in valores:
            if (isinstance(value, bool) or isinstance(value, str) and value) and value not in opcoes:
                opcoes.append(value)
        return [] if opcoes in ([False], [True]) else opcoes
    if 'thinking' not in dados.get('capabilities', []):
        return []
    if nome.split(':')[0].lower() == 'gpt-oss':
        return ['low', 'medium', 'high']
    return [False, True]


def opcoes_raciocinio(nome: str | None) -> list[bool | str]:
    """Consulta apenas o cache preenchido pelo carregamento assíncrono de modelos."""
    return list(_thinking_options.get(nome, []))


class OllamaError(RuntimeError):
    """Falha no contrato HTTP ou nos dados retornados pelo servidor."""


def erro_da_resposta(resposta: requests.Response) -> str:
    """Converte um erro HTTP do Ollama em uma mensagem legivel."""
    try:
        detalhe = resposta.json().get("error")
    except (ValueError, AttributeError):
        detalhe = None

    if detalhe:
        return str(detalhe)
    return _("O servidor respondeu com HTTP %s") % resposta.status_code


def listar_modelos() -> list[str]:
    """Lista os modelos instalados que podem completar mensagens."""
    resposta = requests.get(f"{OLLAMA_URL}/api/tags", timeout=10)
    if not resposta.ok:
        raise OllamaError(erro_da_resposta(resposta))

    dados = resposta.json()
    if not isinstance(dados, dict) or not isinstance(dados.get("models"), list):
        raise OllamaError(_("O servidor retornou uma lista de modelos inválida"))

    modelos = []
    for item in dados["models"]:
        if not isinstance(item, dict):
            continue
        nome = item.get("name")
        capacidades = item.get("capabilities")
        dados_modelo = item
        if isinstance(nome, str) and nome and not capacidades:
            key = (nome, item.get('digest'))
            dados_modelo = _model_info_cache.get(key)
            if dados_modelo is None:
                detalhes = requests.post(f'{OLLAMA_URL}/api/show', json={'model': nome}, timeout=10)
                if not detalhes.ok:
                    raise OllamaError(erro_da_resposta(detalhes))
                dados_modelo = detalhes.json()
                if not isinstance(dados_modelo, dict):
                    raise OllamaError(_('O Ollama retornou dados inválidos para o modelo.'))
                if item.get('digest'):
                    _model_info_cache[key] = dados_modelo
            capacidades = dados_modelo.get('capabilities', [])
        if isinstance(nome, str) and nome:
            _thinking_options[nome] = valores_raciocinio(dados_modelo, nome)
            remote_host = item.get('remote_host') or dados_modelo.get('remote_host')
            remote = remote_host or item.get('remote_model') or dados_modelo.get('remote_model')
            try:
                cloud = bool(remote_host and urlsplit(str(remote_host)).hostname == 'ollama.com')
            except ValueError:
                cloud = False
            _model_locations[nome] = (_('Nuvem') if cloud or nome.rsplit(':', 1)[-1].endswith('cloud')
                                      else _('Remoto') if remote else _('Local'))
        if isinstance(nome, str) and nome and (
            not capacidades or "completion" in capacidades
        ):
            modelos.append(nome)
    return sorted(modelos, key=str.casefold)


def baixar_modelo(
    nome: str, progresso: Callable[[str, float | None], None], cancelar=None
) -> None:
    """Baixa um modelo pela API local e informa status e fração concluída."""
    with requests.post(
        f"{OLLAMA_URL}/api/pull",
        json={"name": nome, "stream": True},
        stream=True,
        timeout=(10, 300),
    ) as resposta:
        if not resposta.ok:
            raise OllamaError(erro_da_resposta(resposta))
        for linha in resposta.iter_lines(chunk_size=1024, decode_unicode=True):
            if cancelar is not None and cancelar.is_set():
                raise OllamaError(_('Download cancelado.'))
            if not linha:
                continue
            dados = json.loads(linha)
            if not isinstance(dados, dict):
                raise OllamaError(_("O servidor retornou progresso inválido"))
            if dados.get("error"):
                raise OllamaError(str(dados["error"]))
            total, concluido = dados.get("total"), dados.get("completed")
            fracao = None
            if (
                isinstance(total, (int, float)) and total > 0
                and isinstance(concluido, (int, float))
            ):
                fracao = max(0.0, min(1.0, concluido / total))
            progresso(str(dados.get("status", _("Baixando…"))), fracao)


class OllamaEmbeddings:
    """Seleciona um modelo compatível e usa /api/embed em lotes."""

    PADRAO = 'embeddinggemma'

    def preparar(self, preferido, progresso, cancelar):
        nome = (preferido or '').strip()
        if not nome:
            progresso(_('Procurando um modelo de embeddings…'))
            response = requests.get(f'{OLLAMA_URL}/api/tags', timeout=10)
            if not response.ok:
                raise OllamaError(erro_da_resposta(response))
            nomes = [m.get('name') for m in response.json().get('models', [])
                     if isinstance(m, dict) and isinstance(m.get('name'), str)]
            # Prefere modelos locais de embeddings já disponíveis.
            prioridade = ('embeddinggemma', 'qwen3-embedding', 'bge-m3', 'nomic-embed-text')
            nomes.sort(key=lambda n: (next((i for i, p in enumerate(prioridade)
                                           if n.split(':')[0].lower() == p), len(prioridade)), n))
            for candidato in nomes:
                if cancelar.is_set():
                    raise OllamaError(_('Indexação cancelada.'))
                dados = self._mostrar(candidato)
                if dados is not None and 'embedding' in dados.get('capabilities', []):
                    if not dados.get('remote_model'):
                        nome = candidato
                        break
            nome = nome or self.PADRAO
        if any(c.isspace() for c in nome) or len(nome) > 200:
            raise ValueError(_('Informe um nome de modelo válido ou deixe Automático.'))
        dados = self._mostrar(nome)
        if dados is None:
            progresso(_('Baixando o modelo de embeddings %s…') % nome)
            def progress(status, fraction):
                percent = f' {fraction:.0%}' if fraction is not None else ''
                progresso(_('Baixando %(modelo)s:%(percent)s %(status)s') % {
                    'modelo': nome, 'percent': percent, 'status': status})
            baixar_modelo(nome, progress, cancelar)
            dados = self._mostrar(nome)
        if dados is None or 'embedding' not in dados.get('capabilities', []):
            raise OllamaError(_('O modelo %s não gera embeddings. Escolha um modelo de embeddings.') % nome)
        return nome

    def _mostrar(self, nome):
        response = requests.post(f'{OLLAMA_URL}/api/show', json={'model': nome}, timeout=10)
        if response.status_code == 404:
            return None
        if not response.ok:
            raise OllamaError(erro_da_resposta(response))
        dados = response.json()
        if not isinstance(dados, dict):
            raise OllamaError(_('O Ollama retornou dados inválidos para o modelo.'))
        return dados

    def embed(self, modelo, textos, consulta=False):
        if modelo.split(':')[0].lower() == 'embeddinggemma':
            prefixo = 'task: search result | query: ' if consulta else 'title: none | text: '
            textos = [prefixo + texto for texto in textos]
        elif modelo.split(':')[0].lower() == 'nomic-embed-text':
            textos = [('search_query: ' if consulta else 'search_document: ') + t for t in textos]
        response = requests.post(
            f'{OLLAMA_URL}/api/embed',
            json={'model': modelo, 'input': textos, 'truncate': False}, timeout=(10, 120),
        )
        if not response.ok:
            raise OllamaError(erro_da_resposta(response))
        dados = response.json()
        vetores = dados.get('embeddings') if isinstance(dados, dict) else None
        if not isinstance(vetores, list) or len(vetores) != len(textos):
            raise OllamaError(_('O Ollama retornou embeddings inválidos.'))
        return vetores


class OllamaClient:
    """Mantém o estado da requisição de chat para permitir interrupção."""

    def __init__(self):
        self.cancelar = threading.Event()
        self.resposta_ativa = None
        self._close_requested = False

    def iniciar(self) -> None:
        self.cancelar.clear()
        self._close_requested = False

    def parar(self, worker: Callable[[Callable[[], None]], None] | None = None) -> None:
        """Captura a resposta atual antes de agendar seu fechamento."""
        self.cancelar.set()
        if self._close_requested:
            return
        self._close_requested = True
        resposta = self.resposta_ativa
        if resposta is None:
            return

        def close():
            try:
                resposta.close()
            except (OSError, AttributeError):
                # O leitor pode estar fechando o mesmo fluxo simultaneamente.
                pass

        if worker is None:
            close()
        else:
            worker(close)

    def iterar_resposta(
        self, modelo: str, mensagens: list[dict[str, str]], think: bool | str | None = None,
        activity=None,
    ) -> Iterator[str]:
        """Produz os fragmentos de texto recebidos da API de chat."""
        if self.cancelar.is_set():
            return
        payload = {"model": modelo, "messages": mensagens, "stream": True}
        if think is not None:
            if not isinstance(think, (bool, str)) or isinstance(think, str) and not think:
                raise ValueError(_('Opção de raciocínio inválida.'))
            payload['think'] = think
        try:
            with requests.post(
                f"{OLLAMA_URL}/api/chat",
                json=payload,
                stream=True,
                timeout=(10, 300),
            ) as resposta:
                self.resposta_ativa = resposta
                if self.cancelar.is_set():
                    return
                if not resposta.ok:
                    raise OllamaError(erro_da_resposta(resposta))

                for linha in resposta.iter_lines(chunk_size=1024, decode_unicode=True):
                    if self.cancelar.is_set():
                        return
                    if not linha:
                        continue
                    dados = json.loads(linha)
                    if not isinstance(dados, dict):
                        raise OllamaError(
                            _("O servidor retornou um fragmento inválido")
                        )
                    if dados.get("error"):
                        raise OllamaError(str(dados["error"]))
                    mensagem = dados.get("message")
                    if not isinstance(mensagem, dict):
                        raise OllamaError(
                            _("O servidor retornou uma mensagem inválida")
                        )
                    if activity is not None and mensagem.get('thinking'):
                        activity('thinking')
                    fragmento = mensagem.get("content", "")
                    if not isinstance(fragmento, str):
                        raise OllamaError(_("O servidor retornou texto inválido"))
                    if fragmento:
                        if activity is not None:
                            activity('answer')
                        yield fragmento
        except (requests.RequestException, OSError, AttributeError):
            # Fechar a resposta durante iter_lines pode levantar erros internos
            # do requests/urllib3; nesse caso o cancelamento já foi solicitado.
            if not self.cancelar.is_set():
                raise
        finally:
            self.resposta_ativa = None
