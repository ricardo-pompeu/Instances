"""Estado da aplicação e operações assíncronas, sem referências a widgets."""

import logging
import threading
import time
from pathlib import Path
from dataclasses import dataclass, field
from gettext import gettext as _, ngettext
from typing import Callable

from gi.repository import GLib, GObject

from .conversations import Conversa, Mensagem
from .ollama import OllamaClient, OllamaEmbeddings, baixar_modelo, listar_modelos
from .rag import MAX_DOCUMENTOS, MAX_TOTAL, carregar_documento, contexto_rag, pedido_geral
from .service import garantir_servico_ollama
from .vector_db import VectorDatabase
from .storage import LocalStore, SaveWorker, snapshot
from .local_api import ConversationAPI, PORT, digest_key, new_key, validate_origins

LOGGER = logging.getLogger(__name__)


@dataclass(eq=False)
class Generation:
    numero: int
    conversa: Conversa
    resposta: Mensagem
    client: object
    cancel: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    lock: object = field(default_factory=threading.Lock)
    pending: list[str] = field(default_factory=list)
    flush_pending: bool = False
    received: bool = False
    fase: str = ''


def start_worker(callback: Callable[[], None]) -> None:
    """Executa uma operação fora da thread principal."""
    threading.Thread(target=callback, daemon=True).start()


class InstancesController(GObject.Object):
    """Coordena a sessão; emite sinais apenas na thread principal."""

    __gsignals__ = {
        'changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'models-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'message-added': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'message-updated': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'notice': (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        'conversations-loaded': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'storage-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, client=None, dispatch=None, worker=None, embeddings=None,
                 schedule=None, client_factory=None, persist=False, store_directory=None,
                 api_port=PORT, api_client_factory=None):
        super().__init__()
        self.client = client if client is not None else OllamaClient()
        self._client_factory = client_factory or (OllamaClient if client is None else lambda: self.client)
        self.embeddings = embeddings if embeddings is not None else OllamaEmbeddings()
        self._dispatch = dispatch if dispatch is not None else GLib.idle_add
        self._worker = worker if worker is not None else start_worker
        self._schedule = schedule or (dispatch if dispatch is not None else
                                      lambda callback: GLib.timeout_add(75, callback))
        self._active_generation = None
        self._retired_generations = []
        self.conversa_gerando = None
        self.geracao_inicio = 0.0
        self.geracao_status = ''
        self.conversas: list[Conversa] = []
        self.conversa_atual: Conversa | None = None
        self.modelos: list[str] = []
        self.servico_ativo = False
        self.verificando = False
        self.carregando_modelos = False
        self.gerando = False
        self.indexando = False
        self.indexando_conversa = None
        self.rag_status = ''
        self.rag_error = ''
        self.rag_error_conversa = None
        self._rag_cancel = threading.Event()
        self.interrompendo = False
        self.baixando = False
        self.status = _("Verificando o serviço…")
        self.download_status = ""
        self.download_fraction: float | None = None
        self._closed = False
        self._generation = 0
        self._refresh_pending = False
        self.persistencia_ativa = persist
        self.carregando_conversas = persist
        self.storage_error = ''
        self.storage_available = False
        self._save_timer = 0
        self._save_writer = None
        self._load_waiters = []
        self.conversa_api = None
        self.api_error = ''
        self.api_keys = {}
        self.api = ConversationAPI(self, api_port, api_client_factory or OllamaClient)
        if persist:
            for signal in ('changed', 'message-updated'):
                self.connect(signal, lambda *_: self.salvar())
            self._worker(lambda: self._load_storage(store_directory))

    def _load_storage(self, directory):
        store = None
        try:
            store = LocalStore(directory)
            conversas, ativa = store.load()
            error = ''
        except Exception:
            if store:
                store.close()
            store, conversas, ativa = None, [], None
            error = _('Não foi possível abrir o armazenamento local. Os dados existentes foram preservados; novas alterações não estão sendo salvas.')

        def discard():
            for conversa in conversas:
                if conversa.indice:
                    conversa.indice.fechar()
            if store:
                store.close()
        self._later(self._storage_loaded, store, conversas, ativa, error, discard=discard)

    def _storage_loaded(self, store, conversas, ativa, error):
        self.carregando_conversas = False
        self.storage_error = error
        self.storage_available = store is not None
        if store:
            untouched = len(self.conversas) == 1 and not (
                self.conversas[0].mensagens or self.conversas[0].rascunho or self.conversas[0].documentos
                or self.indexando_conversa is self.conversas[0])
            if untouched and conversas:
                self.conversas, self.conversa_atual = conversas, ativa
            else:
                self.conversas.extend(conversas)
                if self.conversa_atual is None:
                    self.conversa_atual = ativa
            self._save_writer = SaveWorker(store, lambda error, callbacks:
                                          self._later(self._storage_finished, error, callbacks))
        self.emit('conversations-loaded')
        if any(c.api_enabled for c in self.conversas):
            try:
                self.api.start()
            except ValueError as exc:
                self.api_error = str(exc)
                self.emit('notice', self.api_error)
        self.emit('storage-changed')
        self._notify()
        for callback in self._load_waiters:
            self.salvar_agora(callback)
        self._load_waiters.clear()

    def _storage_finished(self, error, callbacks):
        self.storage_error = _(error) if error else ''
        self.storage_available = not bool(error)
        # Atualiza a UI sem disparar outro salvamento do mesmo estado.
        self.emit('storage-changed')
        for callback in callbacks:
            callback(self.storage_error)

    def salvar(self):
        if self._save_writer and not self._closed and not self._save_timer:
            self._save_timer = GLib.timeout_add(1000, self._autosave)

    @property
    def pode_salvar(self):
        return self._save_writer is not None and not self._closed

    def _autosave(self):
        self._save_timer = 0
        if not self._closed:
            self.salvar_agora()
        return False

    def salvar_agora(self, callback=None):
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._save_timer = 0
        if self.carregando_conversas:
            if callback:
                self._load_waiters.append(callback)
            return
        if not self._save_writer:
            if callback:
                callback(self.storage_error)
            return
        self._save_writer.submit(snapshot(self.conversas, self.conversa_atual, self.conversa_gerando), callback)

    def _notify(self) -> None:
        self.emit('changed')

    def _later(self, callback, *args, discard=None) -> None:
        if self._closed:
            if discard is not None:
                discard()
            return
        def deliver():
            if not self._closed:
                callback(*args)
            elif discard is not None:
                discard()
            return False
        self._dispatch(deliver)

    def nova_conversa(self, modelo: str | None = None) -> Conversa:
        if self._closed:
            raise RuntimeError(_('O aplicativo está encerrando'))
        conversa = Conversa(modelo=modelo)
        self.conversas.insert(0, conversa)
        self.conversa_atual = conversa
        self.salvar()
        return conversa

    def selecionar(self, conversa: Conversa) -> None:
        if not self._closed and any(item is conversa for item in self.conversas):
            self.conversa_atual = conversa
            self.salvar()

    def conversa_ocupada(self, conversa) -> bool:
        return conversa is not None and (
            conversa is self.conversa_gerando or conversa is self.indexando_conversa
            or conversa is self.conversa_api)

    def configurar_api(self, conversa, enabled, origins, renovar=False):
        if self._closed or not any(c is conversa for c in self.conversas):
            raise ValueError(_('Conversa indisponível.'))
        origins = validate_origins(origins)
        if enabled:
            if not conversa.modelo:
                raise ValueError(_('Selecione um modelo para esta conversa antes de ativar a API.'))
            self.api.start()
        self.api_error = ''
        if renovar or (enabled and not conversa.api_digest):
            key = new_key()
            conversa.api_digest = digest_key(key)
            self.api_keys[conversa.identificador] = key
            self.api.cancel(conversa)
        if not enabled:
            self.api.cancel(conversa)
        elif (self.api.active and self.api.active['conversation'] is conversa
              and self.api.active['origin'] and self.api.active['origin'] not in origins):
            self.api.cancel(conversa)
        conversa.api_enabled = bool(enabled)
        conversa.api_origins = origins
        self.salvar_agora()
        self._notify()
        return self.api_keys.get(conversa.identificador, '')

    @property
    def aguardando_encerramento(self) -> bool:
        return (sum(not job.done.is_set() for job in self._retired_generations)
                + sum(not job['done'].is_set() for job in self.api.retired)) >= 2

    def excluir_conversa(self, conversa: Conversa) -> None:
        if conversa is self.conversa_api:
            raise RuntimeError(_('Aguarde o término da chamada à API antes de excluir esta conversa.'))
        if conversa is self.indexando_conversa:
            raise RuntimeError(_('Aguarde a leitura dos documentos'))
        if conversa is self.conversa_gerando:
            raise RuntimeError(_("Interrompa a geração antes de excluir uma conversa"))
        index = next((i for i, item in enumerate(self.conversas)
                      if item is conversa), None)
        if index is None:
            return
        self.conversas.pop(index)
        self.api_keys.pop(conversa.identificador, None)
        if conversa.indice is not None:
            self._liberar_indice(conversa.indice, conversa)
            conversa.indice = None
        if self.conversa_atual is conversa:
            self.conversa_atual = (
                self.conversas[min(index, len(self.conversas) - 1)]
                if self.conversas else None
            )
        self.salvar_agora()

    def _liberar_indice(self, indice, conversa):
        # Um worker cancelado pode ainda estar terminando uma consulta SQLite.
        if any(job.conversa is conversa and not job.done.is_set()
               for job in self._retired_generations):
            self._worker(indice.fechar)
        else:
            indice.fechar()

    def adicionar_documentos(self, caminhos: list[str], conversa=None, modelo_embeddings=None) -> None:
        conversa = conversa if conversa is not None else self.conversa_atual
        if (self._closed or self.conversa_ocupada(conversa) or self.indexando
                or not any(item is conversa for item in self.conversas)):
            raise RuntimeError(_('Aguarde a operação atual antes de adicionar documentos'))
        if not caminhos:
            return
        self._rag_cancel = threading.Event()
        cancel = self._rag_cancel
        existentes = list(conversa.documentos)
        anterior = conversa.indice
        if anterior is not None and modelo_embeddings and modelo_embeddings.strip() != anterior.modelo:
            raise ValueError(_('Remova os documentos antes de trocar o modelo de embeddings.'))
        self.indexando = True
        self.indexando_conversa = conversa
        self.rag_status = _('Lendo documentos…')
        self.rag_error = ''
        self.rag_error_conversa = None
        self._notify()

        def run():
            indice = None
            try:
                documentos = list(existentes)
                for caminho in caminhos:
                    if cancel.is_set():
                        raise RuntimeError(_('Indexação cancelada.'))
                    self._later(self._rag_progress, _('Lendo “%s”…') % Path(caminho).name)
                    doc = carregar_documento(caminho)
                    if any(item.caminho == doc.caminho for item in documentos):
                        continue
                    documentos.append(doc)
                    if len(documentos) > MAX_DOCUMENTOS:
                        raise ValueError(_('Use no máximo 20 documentos por conversa.'))
                    if sum(item.tamanho for item in documentos) > MAX_TOTAL:
                        raise ValueError(_('Os documentos excedem o limite de 2 milhões de caracteres.'))
                novos = [doc for doc in documentos if not any(
                    old.caminho == doc.caminho for old in existentes)] if anterior else documentos
                if novos:
                    progress = lambda text: self._later(self._rag_progress, text)
                    modelo = anterior.modelo if anterior else self.embeddings.preparar(
                        modelo_embeddings, progress, cancel)
                    indice = anterior.copiar() if anterior else VectorDatabase(modelo)
                    indice.adicionar(novos, self.embeddings, progress, cancel)
                    indice.documentos()  # Prepara a recuperação lexical fora da interface.
                else:
                    indice = anterior
                if cancel.is_set():
                    raise RuntimeError(_('Indexação cancelada. Os documentos anteriores foram preservados.'))
                erro = None
            except Exception as exc:
                if indice is not None and indice is not anterior:
                    indice.fechar()
                indice = None
                documentos, erro = existentes, str(exc)
            self._later(self._documentos_carregados, conversa, documentos, erro, indice,
                        discard=indice.fechar if indice is not None else None)
        self._worker(run)

    def cancelar_indexacao(self, conversa):
        if self.indexando and self.indexando_conversa is conversa:
            self._rag_cancel.set()
            self.rag_status = _('Cancelando indexação…')
            self._notify()

    def renomear_conversa(self, conversa, titulo):
        titulo = titulo.strip()
        if not titulo or len(titulo) > 500:
            raise ValueError(_('Use um título de 1 a 500 caracteres.'))
        if not any(c is conversa for c in self.conversas):
            raise ValueError(_('Conversa indisponível.'))
        conversa.titulo = titulo
        self._notify()

    def _rag_progress(self, status):
        if self.indexando and not self._rag_cancel.is_set():
            self.rag_status = status
            self._notify()

    def _documentos_carregados(self, conversa, documentos, erro, indice) -> None:
        self.indexando = False
        self.indexando_conversa = None
        self.rag_status = ''
        self.rag_error = erro or ''
        self.rag_error_conversa = conversa if erro else None
        if not erro and any(item is conversa for item in self.conversas):
            anterior = conversa.indice
            conversa.documentos = documentos
            conversa.indice = indice
            conversa.modelo_embeddings = indice.modelo if indice is not None else None
            if anterior is not None and anterior is not indice:
                anterior.fechar()
        elif indice is not None:
            indice.fechar()
        self.emit('notice', _('Não foi possível adicionar os documentos: %s') % erro
                  if erro else _('Documentos prontos para consulta'))
        self._notify()

    def remover_documento(self, conversa, documento) -> None:
        if self._closed or self.conversa_ocupada(conversa):
            raise RuntimeError(_('Aguarde a operação atual antes de remover documentos'))
        if not any(item is conversa for item in self.conversas):
            return
        if not any(doc is documento for doc in conversa.documentos):
            return
        if self.rag_error_conversa is conversa:
            self.rag_error = ''
            self.rag_error_conversa = None
        if conversa.indice is not None:
            conversa.indice.remover(documento.caminho)
        conversa.documentos = [doc for doc in conversa.documentos if doc is not documento]
        if not conversa.documentos and conversa.indice is not None:
            conversa.indice.fechar()
            conversa.indice = None
            conversa.modelo_embeddings = None
        self._notify()

    def verificar(self) -> None:
        if self._closed or self.verificando:
            return
        self.verificando = True
        self.status = _("Verificando conexão com o Ollama…")
        self._notify()

        def run():
            try:
                ativo, mensagem = garantir_servico_ollama()
            except Exception as exc:
                LOGGER.exception("Falha ao verificar o serviço")
                ativo, mensagem = False, str(exc)
            self._later(self._servico_verificado, ativo, mensagem)
        self._worker(run)

    def _servico_verificado(self, ativo: bool, mensagem: str) -> None:
        self.verificando = False
        self.servico_ativo = ativo
        self.status = mensagem
        if ativo:
            self.buscar_modelos()
        else:
            self.modelos = []
            self.emit('models-changed')
            self.emit('notice', mensagem)
        self._notify()

    def buscar_modelos(self) -> None:
        if self._closed or self.carregando_modelos:
            return
        if self.gerando:
            self._refresh_pending = True
            return
        if not self.servico_ativo:
            self.verificar()
            return
        self.carregando_modelos = True
        self.status = _("Carregando modelos instalados…")
        self._notify()

        def run():
            try:
                modelos, erro = listar_modelos(), None
            except Exception as exc:
                LOGGER.exception("Falha ao listar modelos")
                modelos, erro = [], str(exc)
            self._later(self._modelos_carregados, modelos, erro)
        self._worker(run)

    def _modelos_carregados(self, modelos: list[str], erro: str | None) -> None:
        self.carregando_modelos = False
        self.modelos = modelos
        if erro:
            self.status = _("Falha ao carregar os modelos")
            self.emit('notice', _("Não foi possível listar os modelos: %s") % erro)
        else:
            self.status = ngettext(
                "Conectado • %s modelo disponível",
                "Conectado • %s modelos disponíveis", len(modelos),
            ) % len(modelos)
        self.emit('models-changed')
        self._notify()

    def baixar(self, nome: str) -> None:
        nome = nome.strip()
        if not nome or any(char.isspace() for char in nome):
            raise ValueError(_("Digite um nome de modelo válido"))
        if self._closed or self.baixando or not self.servico_ativo:
            raise RuntimeError(_("O servidor deve estar conectado e livre para baixar"))
        self.baixando = True
        self.download_fraction = None
        self.download_status = _("Baixando %s…") % nome
        self._notify()

        def run():
            try:
                baixar_modelo(nome, lambda status, fraction: self._later(
                    self._download_progress, nome, status, fraction
                ))
                erro = None
            except Exception as exc:
                LOGGER.exception("Falha no download")
                erro = str(exc)
            self._later(self._download_finished, nome, erro)
        self._worker(run)

    def _download_progress(self, nome, status, fraction) -> None:
        self.download_fraction = fraction
        percent = f" • {fraction:.0%}" if fraction is not None else ""
        self.download_status = f"{nome}: {status}{percent}"
        self._notify()

    def _download_finished(self, nome, erro) -> None:
        self.baixando = False
        self.download_fraction = None
        self.download_status = ""
        if erro:
            self.emit('notice', _("Não foi possível baixar %(nome)s: %(erro)s") % {
                'nome': nome, 'erro': erro,
            })
        else:
            self.emit('notice', _("Modelo %s baixado") % nome)
            self.buscar_modelos()
        self._notify()

    def gerar(self, texto: str, modelo: str, repetir=None) -> None:
        if self._closed:
            return
        if self.carregando_conversas:
            raise RuntimeError(_('Aguarde a abertura das conversas locais.'))
        if self.conversa_api is not None:
            raise RuntimeError(_('Há uma resposta em andamento pela API. Aguarde sua conclusão.'))
        if self.gerando:
            raise RuntimeError(_('Há uma resposta em andamento. Interrompa-a antes de enviar outra mensagem.'))
        if self.aguardando_encerramento:
            raise RuntimeError(_('Aguarde o encerramento das solicitações anteriores. Você pode continuar navegando.'))
        if self.conversa_atual is self.indexando_conversa and self.indexando:
            raise RuntimeError(_('Aguarde a leitura dos documentos antes de enviar'))
        if (
            not self.servico_ativo or self.carregando_modelos
            or modelo not in self.modelos
        ):
            raise RuntimeError(_("Selecione um modelo disponível antes de enviar"))
        if not texto.strip():
            raise ValueError(_("Digite uma mensagem antes de enviar"))
        conversa = self.conversa_atual
        if conversa is None:
            raise RuntimeError(_("Selecione uma conversa"))
        if repetir is not None and (not conversa.mensagens or conversa.mensagens[-1] is not repetir
                or not repetir.erro or not conversa.historico
                or texto.strip() != repetir.pergunta
                or conversa.historico[-1] != {'role': 'user', 'content': repetir.pergunta}):
            raise RuntimeError(_('A conversa mudou. Reenvie a pergunta para tentar novamente.'))
        pergunta = Mensagem(usuario=True, texto=texto.strip())
        resposta = Mensagem(usuario=False, texto=_("Gerando resposta…"))
        resposta.pergunta = pergunta.texto
        conversa.modelo = modelo
        conversa.nomear_pela_primeira_mensagem(pergunta.texto)
        if repetir is None:
            conversa.historico.append({'role': 'user', 'content': pergunta.texto})
            conversa.mensagens.append(pergunta)
        conversa.mensagens.append(resposta)
        conversa.ultima_resposta = ""
        mensagens = [dict(item) for item in conversa.historico]
        documentos = list(conversa.documentos)
        indice = conversa.indice
        raciocinio = conversa.raciocinio
        self._generation += 1
        generation = self._generation
        client = self._client_factory()
        self.client = client
        job = Generation(generation, conversa, resposta, client)
        self._active_generation = job
        self.conversa_gerando = conversa
        self.geracao_inicio = time.monotonic()
        self.geracao_status = _('Preparando a resposta…')
        self.gerando = True
        self.interrompendo = False
        client.iniciar()
        if repetir is None:
            self.emit('message-added', pergunta)
        self.emit('message-added', resposta)
        self._notify()

        def run():
            partes = []
            erro = None
            try:
                if job.cancel.is_set():
                    return
                if documentos:
                    self._phase(job, 'search')
                    if indice is None:
                        raise RuntimeError(_('Adicione novamente os documentos para criar o banco vetorial desta conversa.'))
                    documentos_indexados = indice.documentos()
                    semanticos = None
                    if not pedido_geral(pergunta.texto):
                        if job.cancel.is_set():
                            raise RuntimeError(_('Consulta interrompida.'))
                        vetor = self.embeddings.embed(indice.modelo, [pergunta.texto], consulta=True)[0]
                        if job.cancel.is_set():
                            return
                        semanticos = indice.buscar(vetor)
                    contexto, fontes = contexto_rag(documentos_indexados, pergunta.texto,
                                                   semanticos=semanticos)
                    mensagens.insert(0, {'role': 'system', 'content': contexto})
                    self._later(self._fontes_recuperadas, generation, resposta, fontes)
                if job.cancel.is_set():
                    return
                self._phase(job, 'waiting')
                for fragmento in client.iterar_resposta(
                        modelo, mensagens, think=raciocinio,
                        activity=lambda fase: self._phase(job, fase)):
                    if job.cancel.is_set():
                        break
                    partes.append(fragmento)
                    self._phase(job, 'answer')
                    self._fragment(generation, resposta, fragmento, len(partes) == 1)
            except Exception as exc:
                if not job.cancel.is_set() and not client.cancelar.is_set():
                    LOGGER.exception("Falha na geração")
                    erro = str(exc)
            finally:
                self._later(self._finished, generation, conversa, resposta,
                            ''.join(partes), erro, job.cancel.is_set() or client.cancelar.is_set())
                job.done.set()
                self._later(self._worker_terminated, job)
        self._worker(run)

    def _worker_terminated(self, job):
        if job in self._retired_generations:
            self._retired_generations.remove(job)
            self._notify()

    def _phase(self, job, fase):
        with job.lock:
            if job.fase == fase or job.cancel.is_set():
                return
            job.fase = fase
        self._later(self._set_phase, job, fase)

    def _set_phase(self, job, fase):
        if self._active_generation is not job:
            return
        self.geracao_status = {
            'search': _('Consultando documentos…'),
            'waiting': _('Aguardando o modelo…'),
            'thinking': _('Modelo raciocinando…'),
            'answer': _('Recebendo resposta…'),
        }.get(fase, _('Preparando a resposta…'))
        self._notify()

    def _fontes_recuperadas(self, generation, resposta, fontes) -> None:
        if generation == self._generation:
            resposta.fontes = fontes
            self.emit('message-updated', resposta)

    def _fragment(self, generation, resposta, fragmento, primeiro) -> None:
        job = self._active_generation
        if job is None or generation != job.numero or job.cancel.is_set():
            return
        with job.lock:
            job.pending.append(fragmento)
            if job.flush_pending:
                return
            job.flush_pending = True
        self._schedule(lambda: self._flush(job))

    def _flush(self, job):
        with job.lock:
            fragmento = ''.join(job.pending)
            job.pending.clear()
            job.flush_pending = False
        if self._active_generation is not job or self._closed or not fragmento:
            return False
        job.resposta.texto = job.resposta.texto + fragmento if job.received else fragmento
        job.received = True
        self.emit('message-updated', job.resposta)
        return False

    def _finished(self, generation, conversa, resposta, texto, erro, cancelado) -> None:
        job = self._active_generation
        if job is None or generation != job.numero:
            return
        self._flush(job)
        self._active_generation = None
        self.conversa_gerando = None
        self.geracao_status = ''
        self.gerando = False
        self.interrompendo = False
        if cancelado:
            prefix = texto + '\n\n' if texto else ''
            resposta.texto = prefix + _("Geração interrompida.")
            self.status = _("Geração interrompida")
        elif erro:
            resposta.erro = True
            resposta.texto = (texto + '\n\n' if texto else '') + _("Não foi possível concluir a resposta.\n\n%s") % erro
            self.status = _("Falha durante a geração")
            self.emit('notice', _("Erro do Ollama: %s") % erro)
        elif texto:
            resposta.texto = texto
            conversa.historico.append({'role': 'assistant', 'content': texto})
            conversa.ultima_resposta = resposta.texto_com_fontes()
            self.status = _("Conectado • resposta concluída")
        else:
            resposta.texto = _("O modelo terminou sem retornar texto.")
            resposta.erro = True
            self.status = _('O modelo não retornou uma resposta')
        self.emit('message-updated', resposta)
        self._notify()
        if self._refresh_pending:
            self._refresh_pending = False
            self.buscar_modelos()

    def parar(self) -> None:
        job = self._active_generation
        if job is None:
            if self.conversa_api is not None:
                self.api.cancel()
            elif self.indexando:
                self.cancelar_indexacao(self.indexando_conversa)
            return
        job.cancel.set()
        job.client.cancelar.set()
        self._flush(job)
        texto = job.resposta.texto if job.received else ''
        self._generation += 1
        self._active_generation = None
        self.conversa_gerando = None
        self.gerando = False
        self.interrompendo = False
        self.geracao_status = ''
        job.resposta.texto = (texto + '\n\n' if texto else '') + _('Geração interrompida.')
        if not job.done.is_set():
            self._retired_generations.append(job)
        job.client.parar(self._worker)
        self.status = _('Geração interrompida')
        self.emit('message-updated', job.resposta)
        self._notify()
        if self._refresh_pending:
            self._refresh_pending = False
            self.buscar_modelos()

    def fechar(self) -> None:
        """Invalida callbacks pendentes e solicita o término da geração."""
        if self._closed:
            return
        self._closed = True
        self.api.close()
        self.api_keys.clear()
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._save_timer = 0
        if self._save_writer:
            self._save_writer.close()
        self._rag_cancel.set()
        self._generation += 1
        jobs = list(self._retired_generations)
        if self._active_generation is not None:
            jobs.append(self._active_generation)
            if not self._active_generation.done.is_set():
                self._retired_generations.append(self._active_generation)
        self._active_generation = None
        self.conversa_gerando = None
        for job in jobs:
            job.cancel.set()
            job.client.cancelar.set()
            job.client.parar(self._worker)
        for conversa in self.conversas:
            if conversa.indice is not None:
                self._liberar_indice(conversa.indice, conversa)
