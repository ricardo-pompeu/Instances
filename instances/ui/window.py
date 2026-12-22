"""Interface adaptável: widgets nativos, ações e estado da conversa."""

from gettext import gettext as _
import time

from ..config import APP_ID, VERSION
from ..controller import InstancesController
from ..ollama import opcoes_raciocinio, localidade_modelo
from ..service import in_flatpak
from ..resources import load_styles, template, welcome_icon
from gi.repository import Adw, Gio, GLib, Gtk, Pango

from .download_dialog import DownloadDialog
from .rag_dialog import RagDialog, document_file_dialog
from .sidebar import ConversationSidebar
from .api_dialog import ApiDialog
from .response import ResponseView
from .speech_dialog import SpeechSettingsDialog
from ..speech_session import SpeechSession
from ..speech import SpeechBackend


@template('window')
class InstancesWindow(Adw.ApplicationWindow):
    """A interface apresenta o estado; o controlador executa as operações."""

    __gtype_name__ = 'InstancesWindow'
    toast_overlay = Gtk.Template.Child()
    divisao = Gtk.Template.Child()
    titulo_conversa = Gtk.Template.Child()
    botao_mostrar_sidebar = Gtk.Template.Child()
    menu_button = Gtk.Template.Child()
    banner_conexao = Gtk.Template.Child()
    banner_armazenamento = Gtk.Template.Child()
    download_box = Gtk.Template.Child()
    download_status = Gtk.Template.Child()
    download_progress = Gtk.Template.Child()
    model_button = Gtk.Template.Child()
    modelo_resumo = Gtk.Template.Child()
    prompt_placeholder = Gtk.Template.Child()
    spinner_geracao = Gtk.Template.Child()
    estado_geracao = Gtk.Template.Child()
    pilha_conversa = Gtk.Template.Child()
    pagina_vazia = Gtk.Template.Child()
    sugestoes = Gtk.Template.Child()
    scroll_conversa = Gtk.Template.Child()
    caixa_mensagens = Gtk.Template.Child()
    prompt = Gtk.Template.Child()
    botao_parar = Gtk.Template.Child()
    composer_action = Gtk.Template.Child()
    botao_enviar = Gtk.Template.Child()
    botao_ditado = Gtk.Template.Child()
    botao_documentos = Gtk.Template.Child()
    botao_ver_resposta = Gtk.Template.Child()

    def __init__(self, app, controller=None):
        super().__init__(application=app)
        self.controller = controller if controller is not None else InstancesController(persist=True)
        self._labels = {}
        self._source_labels = {}
        self._retry_buttons = {}
        self._closed = False
        self._speech_session = None
        self._speech_settings_dialog = None
        self._speech_conversa = None
        self._speech_notice = None
        self._document_picker = None
        self._close_save_pending = False
        self._close_save_ready = False
        self._activity_timer_id = 0
        self._updating_models = False
        self._updating_thinking = False
        self._thinking_values = [None]
        self._loading_draft = False
        self._scroll_pending = False
        self._download_pulse_id = 0
        self._follow_output = True
        load_styles(self.get_display())
        self.pagina_vazia.set_paintable(welcome_icon())
        self._actions()
        self.sidebar = ConversationSidebar()
        self.divisao.set_sidebar(self.sidebar)
        self.sidebar.connect('selected', self._selecionar)
        self.sidebar.connect('delete-requested', self._confirmar_excluir)
        self.sidebar.connect('rag-requested', self._rag_da_conversa)
        self.sidebar.connect('rename-requested', self._renomear)
        self.sidebar.connect('api-requested', lambda _s, c: ApiDialog(self.controller, self._toast, c).present(self))
        self.sidebar.connect('copy-requested', lambda _s, c: self._copiar_texto(c.ultima_resposta))
        self.sidebar.connect('clear-requested', lambda _s, c: self._confirmar_limpar(conversa=c))
        self.model_dialog = Adw.PreferencesDialog(title=_('Modelo'), content_width=480)
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(title=_('Configuração desta conversa'))
        self.combo = Adw.ComboRow(title=_('Modelo'), enable_search=True, use_markup=False)
        self.spinner_servico = Gtk.Spinner()
        self.combo.add_prefix(self.spinner_servico)
        self.raciocinio = Adw.ComboRow(title=_('Raciocínio'), use_markup=False)
        self.thinking_default = Adw.SwitchRow(title=_('Usar padrão do modelo'))
        self.thinking_switch = Adw.SwitchRow(title=_('Raciocínio'), subtitle=_('Pensar antes de responder'))
        self.thinking_default.connect('notify::active', self._thinking_switch_changed)
        self.thinking_switch.connect('notify::active', self._thinking_switch_changed)
        self.modelo_localidade = Adw.ActionRow(title=_('Execução'))
        group.add(self.combo)
        group.add(self.thinking_default)
        group.add(self.thinking_switch)
        group.add(self.raciocinio)
        group.add(self.modelo_localidade)
        page.add(group)
        self.model_dialog.add(page)
        self.model_button.connect('clicked', lambda *_: self.model_dialog.present(self))
        self.botao_ditado.connect('clicked', self._mic_clicked)
        self.combo.connect('notify::selected', self._modelo_alterado)
        self.raciocinio.connect('notify::selected', self._raciocinio_alterado)
        self.divisao.connect('notify::show-sidebar', self._sidebar_changed)
        self.divisao.connect('notify::collapsed', self._sidebar_changed)
        self.prompt.get_buffer().connect('changed', self._prompt_changed)
        self.banner_armazenamento.connect('button-clicked', lambda *_: self.controller.salvar_agora())
        adjustment = self.scroll_conversa.get_vadjustment()
        adjustment.connect('value-changed', self._scroll_changed)
        self.connect('close-request', self._close)
        self._suggestions()
        for widget, title in ((self.model_button, _('Modelo e raciocínio')),
                              (self.botao_enviar, _('Enviar mensagem')),
                              (self.botao_ditado, _('Ditar mensagem')),
                              (self.botao_parar, _('Interromper resposta')),
                              (self.botao_mostrar_sidebar, _('Mostrar ou ocultar conversas')),
                              (self.menu_button, _('Menu principal'))):
            widget.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self._handlers = [
            self.controller.connect('changed', self._changed),
            self.controller.connect('models-changed', self._modelos),
            self.controller.connect('message-added', self._message_added),
            self.controller.connect('message-updated', self._message_updated),
            self.controller.connect('notice', lambda _c, text: self._toast(text)),
            self.controller.connect('conversations-loaded', self._conversations_loaded),
            self.controller.connect('storage-changed', self._storage_changed),
        ]
        if self.controller.conversas:
            self._conversations_loaded()
        else:
            self.nova_conversa()
        self._storage_changed()
        self._sidebar_changed()
        self.controller.verificar()

    def _ollama_help(self, *_args) -> None:
        dialog = Adw.AlertDialog(
            heading=_('Conectar ao Ollama'),
            body=_('Instale o Ollama separadamente seguindo o guia oficial. '
                   'Inicie o serviço no computador e volte aqui para reconectar.'),
        )
        dialog.add_response('close', _('Fechar'))
        dialog.add_response('guide', _('Abrir guia de instalação'))
        dialog.add_response('retry', _('Reconectar'))
        dialog.set_default_response('guide')
        dialog.set_close_response('close')
        dialog.connect('response::guide', lambda *_:
                       Gtk.UriLauncher.new('https://ollama.com/download/linux').launch(
                           self, None, self._ollama_guide_opened))
        dialog.connect('response::retry', lambda *_: self.controller.verificar())
        dialog.present(self)

    def _ollama_guide_opened(self, launcher, result):
        try:
            launcher.launch_finish(result)
        except GLib.Error:
            self._toast(_('Abra ollama.com/download/linux no navegador.'))

    def _actions(self) -> None:
        callbacks = {
            'nova-conversa': self.nova_conversa,
            'enviar': self.executar_modelo,
            'parar': self._parar,
            'configurar-ditado': self._configurar_ditado,
            'ditar': self._ditado,
            'finalizar-ditado': self._finalizar_ditado,
            'limpar': self._confirmar_limpar,
            'copiar': self.copiar_resposta,
            'baixar-modelo': self._download,
            'rag': self._rag,
            'anexar-documentos': self._anexar_documentos,
            'api': self._api,
            'renomear': lambda *_: self._renomear(self.sidebar, self.controller.conversa_atual),
            'ver-resposta': self._voltar_geracao,
            'atualizar-modelos': lambda *_: self.controller.buscar_modelos(),
            'instrucoes-ollama': self._ollama_help,
            'reconectar': lambda *_: self.controller.verificar(),
            'alternar-sidebar': self._alternar_sidebar,
            'buscar-conversas': self._buscar_conversas,
            'atalhos': self._shortcuts,
            'sobre': self._about,
        }
        for name, callback in callbacks.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect('activate', callback)
            self.add_action(action)
        app = self.get_application()
        for action, shortcuts in {
            'nova-conversa': ['<Control>n'],
            'enviar': ['<Control>Return', '<Control>KP_Enter'],
            'parar': ['<Control>period'],
            'ditar': ['<Control><Shift>m'],
            'alternar-sidebar': ['F9'],
            'buscar-conversas': ['<Control>f'],
            'atalhos': ['<Control>question'],
        }.items():
            app.set_accels_for_action(f'win.{action}', shortcuts)
        menu = Gio.Menu()
        primary = Gio.Menu()
        primary.append(_('_Nova conversa'), 'win.nova-conversa')
        primary.append(_('Configurações do ditado…'), 'win.configurar-ditado')
        models = Gio.Menu()
        models.append(_('_Baixar modelo…'), 'win.baixar-modelo')
        models.append(_('_Atualizar modelos'), 'win.atualizar-modelos')
        models.append(_('_Reconectar ao Ollama'), 'win.reconectar')
        primary.append_submenu(_('Modelos e conexão'), models)
        info = Gio.Menu()
        info.append(_('A_talhos de teclado'), 'win.atalhos')
        info.append(_('_Sobre o Instances'), 'win.sobre')
        menu.append_section(None, primary)
        menu.append_section(None, info)
        self.menu_button.set_menu_model(menu)

    def _suggestions(self) -> None:
        for title, text in (
            (_('Explicar um conceito'),
             _('Explique de forma simples: ')),
            (_('Resumir um texto'),
             _('Resuma o texto a seguir:\n\n')),
            (_('Gerar ideias'), _('Sugira ideias para: ')),
        ):
            button = Gtk.Button(label=title, hexpand=True, can_shrink=True)
            button.add_css_class('pill')
            button.connect('clicked', lambda _b, value: self._usar_sugestao(value), text)
            self.sugestoes.append(button)

    def _enable(self, name: str, enabled: bool) -> None:
        self.lookup_action(name).set_enabled(enabled)

    def _changed(self, *_args) -> None:
        c = self.controller
        if self._speech_active() and self._speech_conversa is not c.conversa_atual:
            self._speech_session.close()
        busy_conversation = c.conversa_ocupada(c.conversa_atual)
        busy_service = c.verificando or c.carregando_modelos
        self.spinner_servico.set_spinning(busy_service)
        self.spinner_servico.set_visible(busy_service)
        self.spinner_geracao.set_visible(c.gerando or c.indexando or c.conversa_api is not None or c.aguardando_encerramento)
        self._refresh_activity()
        if c.gerando and not self._activity_timer_id:
            self._activity_timer_id = GLib.timeout_add(1000, self._activity_tick)
        elif not c.gerando:
            self._stop_activity_timer()
        self.combo.set_subtitle(c.status)
        self._model_summary()
        ready = c.servico_ativo and bool(c.modelos) and not busy_service
        self.combo.set_sensitive(ready and not busy_conversation)
        self.raciocinio.set_sensitive(ready and not busy_conversation)
        self.thinking_default.set_sensitive(ready and not busy_conversation)
        self.thinking_switch.set_sensitive(ready and not busy_conversation and not self.thinking_default.get_active())
        self.model_button.set_sensitive(not busy_conversation and not c.carregando_conversas and not self._speech_active())
        self.botao_ditado.set_sensitive(c.conversa_atual is not None and not c.carregando_conversas)
        self._enable('ditar', c.conversa_atual is not None and not c.carregando_conversas)
        speech_active = self._speech_active()
        stopping = not speech_active and (c.gerando or c.conversa_api is not None or c.indexando)
        self.composer_action.set_visible_child_name('stop' if stopping else 'send')
        self.botao_enviar.set_action_name('win.finalizar-ditado' if speech_active else 'win.enviar')
        send_title = (_('Concluir ditado') if speech_active and self._speech_session.state == 'recording' else
                      _('Concluindo transcrição…') if speech_active else _('Enviar mensagem (Ctrl+Enter)'))
        self.botao_enviar.set_tooltip_text(send_title)
        self.botao_enviar.update_property([Gtk.AccessibleProperty.LABEL], [send_title])
        self.botao_parar.set_icon_name('window-close-symbolic' if speech_active else 'media-playback-stop-symbolic')
        self.botao_parar.update_property([Gtk.AccessibleProperty.LABEL],
                                        [_('Cancelar ditado') if speech_active else _('Interromper resposta')])
        self.botao_ver_resposta.set_visible(c.gerando and c.conversa_gerando is not c.conversa_atual)
        self._atualizar_envio()
        self._enable('parar', self._speech_active() or ((c.gerando or c.conversa_api is not None or c.indexando) and not c.interrompendo))
        self._enable('nova-conversa', True)
        self._enable('limpar', not busy_conversation and bool(c.conversa_atual and c.conversa_atual.mensagens))
        self._enable('rag', c.conversa_atual is not None)
        self._enable('anexar-documentos', c.conversa_atual is not None and not c.carregando_conversas
                     and not busy_conversation and not c.indexando and self._document_picker is None)
        self._enable('api', c.conversa_atual is not None and not c.carregando_conversas)
        self._enable('copiar', bool(c.conversa_atual and c.conversa_atual.ultima_resposta))
        self._enable('atualizar-modelos', not c.gerando and not busy_service)
        self._enable('reconectar', not c.gerando and not busy_service)
        self._enable('baixar-modelo', c.servico_ativo and not c.baixando)
        self.sidebar.set_activity(c.conversa_gerando, c.indexando_conversa, c.conversa_api)
        self.sidebar.atualizar_titulos()
        if c.conversa_atual:
            self.titulo_conversa.set_title(c.conversa_atual.titulo)
        self.titulo_conversa.set_subtitle(_('Respondendo…') if c.conversa_gerando is c.conversa_atual and c.gerando
                                          else _('API ativa') if c.conversa_atual and c.conversa_atual.api_enabled else '')
        self._update_retries()
        connection_problem = not c.servico_ativo and not c.verificando
        no_models = c.servico_ativo and not c.modelos and not busy_service
        self.banner_conexao.set_revealed(connection_problem or no_models)
        if no_models:
            self.banner_conexao.set_title(_('Nenhum modelo instalado'))
            self.banner_conexao.set_button_label(_('Baixar modelo'))
            self.banner_conexao.set_action_name('win.baixar-modelo')
        elif connection_problem:
            self.banner_conexao.set_title(_('Ollama desconectado'))
            self.banner_conexao.set_button_label(_('Configurar Ollama') if in_flatpak() else _('Reconectar'))
            self.banner_conexao.set_action_name('win.instrucoes-ollama' if in_flatpak() else 'win.reconectar')
        self.download_box.set_visible(c.baixando)
        self.download_status.set_label(c.download_status)
        if c.baixando and c.download_fraction is not None:
            self._stop_download_pulse()
            self.download_progress.set_fraction(c.download_fraction)
        elif c.baixando and not self._download_pulse_id:
            self._download_pulse_id = GLib.timeout_add(150, self._pulse_download)
        elif not c.baixando:
            self._stop_download_pulse()

    def _atualizar_envio(self):
        c = self.controller
        ready = c.servico_ativo and bool(c.modelos) and not (c.verificando or c.carregando_modelos or c.carregando_conversas)
        self.prompt_placeholder.set_visible(not bool(self._prompt_text()))
        self._enable('finalizar-ditado', self._speech_active() and self._speech_session.state == 'recording')
        self._enable('enviar', ready and self._modelo_selecionado() in c.modelos and not c.gerando and c.conversa_api is None and not c.aguardando_encerramento
                     and not c.conversa_ocupada(c.conversa_atual) and bool(self._prompt_text().strip()) and not self._speech_active())

    def _refresh_activity(self):
        if self._speech_active():
            session = self._speech_session
            self.estado_geracao.set_label(session.message)
            self.estado_geracao.set_tooltip_text(session.message)
            self.spinner_geracao.set_visible(session.state in ('stopping', 'transcribing'))
            self.botao_parar.set_tooltip_text(_('Cancelar ditado (Ctrl+.)'))
            return
        c = self.controller
        if c.gerando:
            segundos = max(0, int(time.monotonic() - c.geracao_inicio))
            status = c.geracao_status
            if c.conversa_gerando is not c.conversa_atual:
                status = _('Em “%(titulo)s”: %(estado)s') % {
                    'titulo': c.conversa_gerando.titulo, 'estado': status}
            status += _(' • %s s') % segundos
            self.botao_parar.set_tooltip_text(_('Interromper resposta em “%s” (Ctrl+.)')
                                             % c.conversa_gerando.titulo)
        elif c.conversa_api is not None:
            status = _('Respondendo pela API de “%s”…') % c.conversa_api.titulo
            self.botao_parar.set_tooltip_text(_('Interromper chamada à API (Ctrl+.)'))
        elif c.indexando:
            status = c.rag_status
            self.botao_parar.set_tooltip_text(_('Cancelar indexação em “%s” (Ctrl+.)') % c.indexando_conversa.titulo)
            if c.indexando_conversa is not c.conversa_atual:
                status = _('Indexando documentos em “%s”…') % c.indexando_conversa.titulo
        elif c.aguardando_encerramento:
            status = _('Aguardando encerramento das solicitações anteriores…')
        else:
            status = ''
        self.estado_geracao.set_label(status)
        self.estado_geracao.set_tooltip_text(status)

    def _activity_tick(self):
        if self._closed or not self.controller.gerando:
            self._activity_timer_id = 0
            return False
        self._refresh_activity()
        return True

    def _stop_activity_timer(self):
        if self._activity_timer_id:
            GLib.source_remove(self._activity_timer_id)
            self._activity_timer_id = 0

    def _voltar_geracao(self, *_args):
        conversa = self.controller.conversa_gerando
        if conversa is not None:
            self.sidebar.selecionar_conversa(conversa)
            self._selecionar(self.sidebar, conversa)

    def _pulse_download(self) -> bool:
        self.download_progress.pulse()
        return True

    def _stop_download_pulse(self) -> None:
        if self._download_pulse_id:
            GLib.source_remove(self._download_pulse_id)
            self._download_pulse_id = 0

    def _modelos(self, *_args) -> None:
        c = self.controller
        model = c.conversa_atual.modelo if c.conversa_atual else None
        self._updating_models = True
        try:
            self.combo.set_model(Gtk.StringList.new(c.modelos))
            if model in c.modelos:
                self.combo.set_selected(c.modelos.index(model))
            elif model:
                self.combo.set_selected(Gtk.INVALID_LIST_POSITION)
        finally:
            self._updating_models = False
        if not model:
            self._modelo_alterado()
        else:
            self._sincronizar_raciocinio()
            self._model_summary()

    def _modelo_alterado(self, *_args) -> None:
        model = self._modelo_selecionado()
        if not self._updating_models and self.controller.conversa_atual and model:
            self.controller.conversa_atual.modelo = model
            self.controller.salvar()
        if not self._updating_models:
            self._sincronizar_raciocinio()
            self._model_summary()
            self._atualizar_envio()

    def _model_summary(self):
        c = self.controller
        model = c.conversa_atual.modelo if c.conversa_atual else None
        missing = model and model not in c.modelos
        self.modelo_resumo.set_label(model or _('Escolher modelo'))
        self.modelo_localidade.set_subtitle(localidade_modelo(model))
        self.model_button.set_tooltip_text((model + '\n' if model else '') + _('Escolher modelo e raciocínio. %s') % c.status)
        self.model_button.update_property([Gtk.AccessibleProperty.DESCRIPTION],
                                          [(model or _('Escolher modelo')) + (' • ' + _('Indisponível') if missing else '') + ' • ' + self.modelo_localidade.get_subtitle()])
        self.combo.set_subtitle(_('Este modelo não está disponível. Escolha outro explicitamente.') if missing else c.status)

    def _sincronizar_raciocinio(self) -> None:
        model = self.controller.conversa_atual.modelo if self.controller.conversa_atual else None
        opcoes = opcoes_raciocinio(model)
        conversa = self.controller.conversa_atual
        self._updating_thinking = True
        try:
            self._thinking_values = [None, *opcoes]
            labels = {_value: _label for _value, _label in (
                (False, _('Desativado')), (True, _('Ativado')),
                ('low', _('Baixo')), ('medium', _('Médio')), ('high', _('Alto')),
            )}
            self.raciocinio.set_model(Gtk.StringList.new(
                [_('Padrão do modelo'), *(labels.get(value, str(value)) for value in opcoes)]))
            atual = conversa.raciocinio if conversa else None
            if atual not in self._thinking_values:
                atual = None
                if conversa and model in self.controller.modelos:
                    conversa.raciocinio = None
            self.raciocinio.set_selected(self._thinking_values.index(atual))
            boolean = bool(opcoes) and all(isinstance(value, bool) for value in opcoes)
            self.raciocinio.set_visible(bool(opcoes) and not boolean)
            self.thinking_default.set_visible(boolean)
            self.thinking_switch.set_visible(boolean)
            self.thinking_default.set_active(atual is None)
            self.thinking_switch.set_active(atual is True)
            self.thinking_switch.set_sensitive(atual is not None and not self.controller.conversa_ocupada(conversa))
        finally:
            self._updating_thinking = False

    def _thinking_switch_changed(self, *_args):
        if self._updating_thinking or self.controller.conversa_ocupada(self.controller.conversa_atual):
            return
        value = None if self.thinking_default.get_active() else self.thinking_switch.get_active()
        if value in self._thinking_values:
            self.raciocinio.set_selected(self._thinking_values.index(value))
            self.thinking_switch.set_sensitive(value is not None)

    def _raciocinio_alterado(self, *_args) -> None:
        if self._updating_thinking or self.controller.conversa_ocupada(self.controller.conversa_atual):
            return
        selected = self.raciocinio.get_selected()
        if self.controller.conversa_atual and selected < len(self._thinking_values):
            self.controller.conversa_atual.raciocinio = self._thinking_values[selected]
            self.controller.salvar()

    def _modelo_selecionado(self) -> str | None:
        item = self.combo.get_selected_item()
        return item.get_string() if item else None

    def nova_conversa(self, *_args) -> None:
        try:
            conversa = self.controller.nova_conversa(self._modelo_selecionado())
        except RuntimeError as exc:
            self._toast(str(exc))
            return
        self.sidebar.adicionar_conversa(conversa)
        self._present_conversation()
        self._recolher_sidebar()
        self.prompt.grab_focus()

    def _selecionar(self, _sidebar, conversa) -> None:
        if self._speech_active() and self._speech_conversa is not conversa:
            self._speech_session.close()
        self.controller.selecionar(conversa)
        if self.controller.conversa_atual is not conversa:
            return
        self.sidebar.selecionar_conversa(conversa, revelar=False)
        self._updating_models = True
        try:
            if conversa.modelo in self.controller.modelos:
                self.combo.set_selected(self.controller.modelos.index(conversa.modelo))
            elif conversa.modelo:
                self.combo.set_selected(Gtk.INVALID_LIST_POSITION)
            elif self.controller.modelos:
                self.combo.set_selected(0)
                conversa.modelo = self._modelo_selecionado()
        finally:
            self._updating_models = False
        self._present_conversation()
        self._recolher_sidebar()

    def _confirmar_excluir(self, _sidebar, conversa) -> None:
        if self.controller.conversa_ocupada(conversa):
            self._toast(_('Interrompa a geração antes de excluir uma conversa'))
            return
        dialog = Adw.AlertDialog(
            heading=_('Excluir conversa?'),
            body=_('“%s” será removida com mensagens, documentos e índices RAG. Sua API e chave deixarão de funcionar. Esta ação não pode ser desfeita.') % conversa.titulo,
        )
        dialog.add_response('cancelar', _('Cancelar'))
        dialog.add_response('excluir', _('Excluir'))
        dialog.set_response_appearance('excluir', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancelar')
        dialog.set_close_response('cancelar')
        dialog.connect('response', lambda _d, response:
                       self._excluir_conversa(conversa)
                       if response == 'excluir' and not self._closed else None)
        dialog.present(self)

    def _excluir_conversa(self, conversa) -> None:
        try:
            self.controller.excluir_conversa(conversa)
        except RuntimeError as exc:
            self._toast(str(exc))
            return
        atual = self.controller.conversa_atual
        self.sidebar.remover_conversa(conversa, atual)
        if atual is None:
            self.nova_conversa()
        else:
            self._selecionar(self.sidebar, atual)
        self._toast(_('Conversa excluída'))

    def _present_conversation(self) -> None:
        conversa = self.controller.conversa_atual
        self._sincronizar_raciocinio()
        self._limpar_baloes()
        self._follow_output = True
        for mensagem in conversa.mensagens:
            self._message_added(self.controller, mensagem)
        self.pilha_conversa.set_visible_child_name('mensagens' if conversa.mensagens else 'vazio')
        self._loading_draft = True
        try:
            self.prompt.get_buffer().set_text(conversa.rascunho)
        finally:
            self._loading_draft = False
        self._changed()

    def _renomear(self, _sidebar, conversa):
        if conversa is None:
            return
        dialog = Adw.AlertDialog(heading=_('Renomear conversa'))
        entry = Gtk.Entry(text=conversa.titulo, max_length=500, activates_default=True)
        entry.update_property([Gtk.AccessibleProperty.LABEL], [_('Título da conversa')])
        dialog.set_extra_child(entry)
        dialog.add_response('cancelar', _('Cancelar'))
        dialog.add_response('salvar', _('Renomear'))
        dialog.set_default_response('salvar')
        dialog.set_close_response('cancelar')
        dialog.set_response_appearance('salvar', Adw.ResponseAppearance.SUGGESTED)
        entry.connect('changed', lambda *_: dialog.set_response_enabled('salvar', bool(entry.get_text().strip())))
        def response(_dialog, choice):
            if choice == 'salvar':
                try:
                    self.controller.renomear_conversa(conversa, entry.get_text())
                except ValueError as exc:
                    self._toast(str(exc))
        dialog.connect('response', response)
        dialog.present(self)
        entry.grab_focus()
        entry.select_region(0, -1)

    def _prompt_text(self) -> str:
        buffer = self.prompt.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)

    def _prompt_changed(self, *_args) -> None:
        if self._loading_draft:
            return
        if self.controller.conversa_atual:
            self.controller.conversa_atual.rascunho = self._prompt_text()
            self.controller.salvar()
        self._atualizar_envio()

    def _speech_active(self):
        session = self._speech_session
        return session is not None and not session.closed and session.state in ('recording', 'stopping', 'transcribing')

    def _parar(self, *_args):
        if self._speech_active():
            self._speech_session.close()
        else:
            self.controller.parar()

    def _configurar_ditado(self, *_args):
        if self._speech_active():
            self._toast(_('Conclua ou cancele o ditado antes de configurar.'))
            return
        self._speech_settings_dialog = SpeechSettingsDialog()
        self._speech_settings_dialog.present(self)

    def _speech_changed(self, session):
        if self._closed:
            return
        active = self._speech_active()
        title = _('Cancelar ditado (Ctrl+.)') if active else _('Ditar mensagem (Ctrl+Shift+M)')
        self.botao_ditado.set_icon_name('window-close-symbolic' if active else 'audio-input-microphone-symbolic')
        self.botao_ditado.set_tooltip_text(title)
        self.botao_ditado.update_property([Gtk.AccessibleProperty.LABEL], [title])
        (self.botao_ditado.add_css_class if active else self.botao_ditado.remove_css_class)('destructive-action')
        self.botao_ditado.remove_css_class('suggested-action')
        (self.botao_ditado.remove_css_class if active else self.botao_ditado.add_css_class)('flat')
        self._changed()
        if not active and session.error and session.message != self._speech_notice:
            self._speech_notice = session.message
            self._toast(session.message)

    def _mic_clicked(self, *_args):
        if self._speech_active():
            self._speech_session.close()
        else:
            self._ditado()

    def _finalizar_ditado(self, *_args):
        if self._speech_active() and self._speech_session.state == 'recording':
            self._speech_session.finish()

    def _ditado(self, *_args):
        if self._speech_active():
            if self._speech_session.state == 'recording':
                self._speech_session.finish()
            else:
                self._speech_session.close()
            return
        conversa = self.controller.conversa_atual
        if conversa is None or self.controller.carregando_conversas:
            return
        backend = SpeechBackend()
        language = backend.language()
        if not backend.ready(language):
            self._toast(_('Baixe o modelo de voz em Configurações do ditado.'))
            self._configurar_ditado()
            return
        def insert(text):
            if self._closed or not any(c is conversa for c in self.controller.conversas):
                return
            prefix = conversa.rascunho
            separator = '' if not prefix or prefix[-1].isspace() else ' '
            conversa.rascunho = prefix + separator + text
            if self.controller.conversa_atual is conversa:
                buffer = self.prompt.get_buffer()
                cursor = buffer.get_iter_at_mark(buffer.get_insert()).get_offset()
                at_end = cursor == buffer.get_char_count()
                buffer.set_text(conversa.rascunho)
                if not at_end:
                    buffer.place_cursor(buffer.get_iter_at_offset(cursor))
            self.controller.salvar()

        if self._speech_session:
            self._speech_session.close()
        self._speech_conversa = conversa
        self._speech_notice = None
        self._speech_session = SpeechSession(insert, self._speech_changed, backend=backend, language=language)
        self._speech_session.start()

    def executar_modelo(self, *_args) -> None:
        model = self._modelo_selecionado()
        try:
            if model is None:
                raise ValueError(_('Selecione um modelo antes de enviar'))
            if self.controller.gerando:
                raise RuntimeError(_('Há uma resposta em andamento. Interrompa-a antes de enviar outra mensagem.'))
            self._follow_output = True
            self.controller.gerar(self._prompt_text(), model)
        except (ValueError, RuntimeError) as exc:
            self._toast(str(exc))
            self.prompt.grab_focus()
            return
        self.prompt.get_buffer().set_text('')
        self.prompt.grab_focus()

    def _message_added(self, _controller, mensagem) -> None:
        conversa = self.controller.conversa_atual
        if conversa is None or not any(m is mensagem for m in conversa.mensagens):
            return
        self.pilha_conversa.set_visible_child_name('mensagens')
        user = mensagem.usuario
        balloon = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True)
        if user:
            balloon.add_css_class('message-user')
            balloon.set_margin_start(24)
        else:
            balloon.add_css_class('message-assistant')
            balloon.set_margin_end(24)
        author_row = Gtk.Box(spacing=8)
        author = Gtk.Label(label=_('Você') if user else _('Assistente'), xalign=0, hexpand=True)
        author.add_css_class('heading')
        author_row.append(author)
        if not user:
            copy = Gtk.Button(icon_name='edit-copy-symbolic',
                              tooltip_text=_('Copiar resposta'), valign=Gtk.Align.CENTER)
            copy.add_css_class('flat')
            copy.update_property([Gtk.AccessibleProperty.LABEL], [_('Copiar resposta do assistente')])
            copy.connect('clicked', lambda *_: self._copiar_texto(mensagem.texto_com_fontes()))
            author_row.append(copy)
        balloon.append(author_row)
        if user:
            label = Gtk.Label(label=mensagem.texto, xalign=0, selectable=True, hexpand=True, wrap=True)
            label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_natural_wrap_mode(Gtk.NaturalWrapMode.NONE)
            label.add_css_class('document')
        else:
            active = self.controller._active_generation
            label = ResponseView(mensagem.texto, lambda text: self._copy_code(text),
                                 formatted=not (active and active.resposta is mensagem))
        balloon.append(label)
        if not user:
            sources = Gtk.Label(label=mensagem.fontes, xalign=0, wrap=True,
                                selectable=True, visible=bool(mensagem.fontes))
            sources.add_css_class('caption')
            sources.add_css_class('dimmed')
            balloon.append(sources)
            self._source_labels[id(mensagem)] = sources
            retry = Gtk.Button(label=_('Tentar novamente'), halign=Gtk.Align.START, visible=mensagem.erro)
            retry.connect('clicked', lambda *_: self._retry(conversa, mensagem))
            balloon.append(retry)
            self._retry_buttons[id(mensagem)] = (retry, conversa, mensagem)
        self.caixa_mensagens.append(balloon)
        self._labels[id(mensagem)] = label
        self._schedule_scroll()

    def _message_updated(self, _controller, mensagem) -> None:
        label = self._labels.get(id(mensagem))
        if label is not None:
            if isinstance(label, ResponseView):
                active = self.controller._active_generation
                label.set_text(mensagem.texto, formatted=not (active and active.resposta is mensagem))
            elif label.get_text() != mensagem.texto:
                label.set_text(mensagem.texto)
            sources = self._source_labels.get(id(mensagem))
            if sources is not None:
                if sources.get_text() != mensagem.fontes:
                    sources.set_text(mensagem.fontes)
                sources.set_visible(bool(mensagem.fontes))
            self._schedule_scroll()
            self._update_retries()
            if (not self.controller.gerando and not mensagem.usuario
                    and self.estado_geracao.get_at_context() is not None):
                self.estado_geracao.announce(_('Falha ao concluir a resposta') if mensagem.erro else _('Resposta recebida'),
                                            Gtk.AccessibleAnnouncementPriority.LOW)

    def _update_retries(self):
        c = self.controller
        for button, conversa, message in self._retry_buttons.values():
            button.set_visible(message.erro and bool(conversa.mensagens) and conversa.mensagens[-1] is message)
            button.set_sensitive(message.erro and bool(conversa.mensagens) and conversa.mensagens[-1] is message
                                 and not c.gerando and c.conversa_api is None and not c.conversa_ocupada(conversa)
                                 and c.servico_ativo and conversa.modelo in c.modelos)

    def _retry(self, conversa, message):
        try:
            if self.controller.conversa_atual is not conversa:
                return
            self.controller.gerar(message.pergunta, conversa.modelo, repetir=message)
        except (RuntimeError, ValueError) as exc:
            self._toast(str(exc))

    def _copy_code(self, text):
        self.get_display().get_clipboard().set(text)
        self._toast(_('Código copiado'))

    def _limpar_baloes(self) -> None:
        self._labels.clear()
        self._source_labels.clear()
        self._retry_buttons.clear()
        child = self.caixa_mensagens.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self.caixa_mensagens.remove(child)
            child = next_child

    def _confirmar_limpar(self, *_args, conversa=None) -> None:
        conversa = conversa or self.controller.conversa_atual
        if conversa is None:
            return
        dialog = Adw.AlertDialog(
            heading=_('Limpar esta conversa?'),
            body=_('As mensagens serão removidas. Os documentos, índices RAG e a configuração da API serão mantidos. Esta ação não pode ser desfeita.'),
        )
        dialog.add_response('cancelar', _('Cancelar'))
        dialog.add_response('limpar', _('Limpar'))
        dialog.set_response_appearance('limpar', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancelar')
        dialog.set_close_response('cancelar')
        dialog.connect('response', lambda _d, response:
                       self.limpar_conversa(conversa=conversa) if response == 'limpar' and not self._closed else None)
        dialog.present(self)

    def limpar_conversa(self, *_args, conversa=None) -> None:
        conversa = conversa or self.controller.conversa_atual
        if self.controller.conversa_ocupada(conversa):
            self._toast(_('Aguarde ou interrompa a operação desta conversa.'))
            return
        if conversa and any(c is conversa for c in self.controller.conversas):
            if self._speech_active() and self._speech_conversa is conversa:
                self._speech_session.close()
            conversa.limpar()
            self.controller.salvar_agora()
            if self.controller.conversa_atual is conversa:
                self._present_conversation()
            self.sidebar.atualizar_titulos()
            self._toast(_('Conversa limpa'))

    def _copiar_texto(self, text: str) -> None:
        if text:
            self.get_display().get_clipboard().set(text)
            self._toast(_('Resposta copiada'))

    def copiar_resposta(self, *_args) -> None:
        if self.controller.conversa_atual:
            self._copiar_texto(self.controller.conversa_atual.ultima_resposta)

    def _toast(self, text: str) -> None:
        if not self._closed:
            self.toast_overlay.add_toast(Adw.Toast(title=text, timeout=4, use_markup=False))

    def _download(self, *_args) -> None:
        DownloadDialog(self.controller, self._toast).present(self)

    def _anexar_documentos(self, *_args):
        c = self.controller
        conversa = c.conversa_atual
        if (conversa is None or self._document_picker is not None or c.carregando_conversas
                or c.indexando or c.conversa_ocupada(conversa)):
            return
        chooser = document_file_dialog()
        self._document_picker = Gio.Cancellable()
        self._changed()
        def selected(dialog, result):
            try:
                files = dialog.open_multiple_finish(result)
                if self._closed or not any(item is conversa for item in c.conversas):
                    return
                paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
                if not all(paths):
                    raise ValueError(_('Selecione arquivos locais.'))
                c.adicionar_documentos(paths, conversa, conversa.modelo_embeddings)
            except GLib.Error as exc:
                if not (exc.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED)
                        or exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED)):
                    self._toast(_('Não foi possível abrir os arquivos: %s') % exc.message)
            except (ValueError, RuntimeError) as exc:
                self._toast(str(exc))
            finally:
                self._document_picker = None
                if not self._closed:
                    self._changed()
        try:
            chooser.open_multiple(self, self._document_picker, selected)
        except GLib.Error as exc:
            self._document_picker = None
            self._changed()
            self._toast(_('Não foi possível abrir os arquivos: %s') % exc.message)

    def _rag(self, *_args) -> None:
        RagDialog(self.controller, self._toast).present(self)

    def _api(self, *_args):
        if self.controller.conversa_atual:
            ApiDialog(self.controller, self._toast, self.controller.conversa_atual).present(self)

    def _rag_da_conversa(self, _sidebar, conversa) -> None:
        RagDialog(self.controller, self._toast, conversa).present(self)

    def _about(self, *_args) -> None:
        Adw.AboutDialog(
            application_name=_('Instances'), application_icon=APP_ID, version=VERSION,
            comments=_('Converse com modelos locais usando o Ollama.'),
            translator_credits=_('translator-credits'),
        ).present(self)

    def _shortcuts(self, *_args) -> None:
        dialog = Adw.ShortcutsDialog()
        section = Adw.ShortcutsSection(title=_('Conversas'))
        for title, action in (
            (_('Nova conversa'), 'nova-conversa'),
            (_('Enviar mensagem'), 'enviar'),
            (_('Iniciar ou finalizar ditado'), 'ditar'),
            (_('Interromper resposta ou ditado'), 'parar'),
            (_('Mostrar ou ocultar conversas'), 'alternar-sidebar'),
            (_('Buscar conversas'), 'buscar-conversas'),
            (_('Atalhos de teclado'), 'atalhos'),
        ):
            section.add(Adw.ShortcutsItem(title=title, action_name=f'win.{action}'))
        dialog.add(section)
        dialog.present(self)

    def _alternar_sidebar(self, *_args) -> None:
        self.divisao.set_show_sidebar(not self.divisao.get_show_sidebar())

    def _sidebar_changed(self, *_args) -> None:
        visible = self.divisao.get_show_sidebar()
        self.botao_mostrar_sidebar.set_active(visible)
        # OverlaySplitView conserva a aparência de sidebar mesmo recolhida.
        self.botao_mostrar_sidebar.set_tooltip_text(
            _('Ocultar conversas (F9)') if visible else _('Mostrar conversas (F9)'))

    def _buscar_conversas(self, *_args) -> None:
        self.divisao.set_show_sidebar(True)
        self.sidebar.buscar()

    def _recolher_sidebar(self) -> None:
        if self.divisao.get_collapsed():
            self.divisao.set_show_sidebar(False)

    def _usar_sugestao(self, text: str) -> None:
        self.prompt.get_buffer().set_text(text)
        self.prompt.grab_focus()

    def _scroll_changed(self, adjustment) -> None:
        if not self._scroll_pending:
            distance = adjustment.get_upper() - adjustment.get_page_size() - adjustment.get_value()
            self._follow_output = distance < 48

    def _schedule_scroll(self) -> None:
        if not self._scroll_pending and self._follow_output:
            self._scroll_pending = True
            # Espera o layout dos novos fragmentos antes de consultar o ajuste.
            GLib.timeout_add(40, self._rolar_para_fim)

    def _rolar_para_fim(self) -> bool:
        if not self._closed:
            adjustment = self.scroll_conversa.get_vadjustment()
            adjustment.set_value(max(0, adjustment.get_upper() - adjustment.get_page_size()))
        self._scroll_pending = False
        return False

    def _close(self, *_args) -> bool:
        if self._document_picker is not None:
            self._document_picker.cancel()
        if self._speech_session:
            self._speech_session.close()
        if self._speech_settings_dialog and not self._speech_settings_dialog.closed:
            self._speech_settings_dialog.close()
        if self.controller.persistencia_ativa and not self._close_save_ready:
            if not self._close_save_pending:
                self._close_save_pending = True
                self.set_sensitive(False)
                self.controller.parar()
                self.controller.salvar_agora(self._saved_for_close)
            return True
        self._closed = True
        self._stop_download_pulse()
        self._stop_activity_timer()
        self.controller.fechar()
        for handler in self._handlers:
            self.controller.disconnect(handler)
        return False

    def _conversations_loaded(self, *_args):
        self.sidebar.carregar_conversas(self.controller.conversas, self.controller.conversa_atual)
        if self.controller.conversa_atual:
            self._selecionar(self.sidebar, self.controller.conversa_atual)

    def _storage_changed(self, *_args):
        c = self.controller
        self.banner_armazenamento.set_title(c.storage_error)
        self.banner_armazenamento.set_revealed(bool(c.storage_error))
        self.banner_armazenamento.set_button_label(_('Tentar novamente') if c.pode_salvar else '')
        label = (_('Abrindo conversas locais…') if c.carregando_conversas else
                 _('Salvamento indisponível') if c.storage_error else
                 _('Salvo neste computador') if c.persistencia_ativa else _('Prévia sem salvamento'))
        self.sidebar.storage_label.set_label(label)
        self.sidebar.storage_label.set_visible(c.carregando_conversas or bool(c.storage_error))

    def _saved_for_close(self, error):
        if not error:
            self._close_save_ready = True
            self.close()
            return
        self._close_save_pending = False
        self.set_sensitive(True)
        dialog = Adw.AlertDialog(
            heading=_('Sair sem salvar as alterações?'),
            body=_('O salvamento local falhou. Continue no aplicativo para tentar novamente ou saia sem salvar as alterações recentes.'),
        )
        dialog.add_response('cancelar', _('Continuar no aplicativo'))
        dialog.add_response('sair', _('Sair sem salvar'))
        dialog.set_response_appearance('sair', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancelar')
        dialog.set_close_response('cancelar')
        def response(_dialog, choice):
            if choice == 'sair':
                self._close_save_ready = True
                self.close()
        dialog.connect('response', response)
        dialog.present(self)
