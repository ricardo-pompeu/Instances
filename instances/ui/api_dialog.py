"""Configuração da API local de uma conversa, sem expor chaves na sidebar."""

from gettext import gettext as _
import json
import shlex

from gi.repository import Adw, Gtk


class ApiDialog(Adw.Dialog):
    def __init__(self, controller, notice, conversa):
        super().__init__(title=_('API da conversa'), content_width=520)
        self.controller, self.conversa, self.notice = controller, conversa, notice
        self._updating = False
        self._validation_error = ''
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                       margin_top=12, margin_bottom=18, margin_start=18, margin_end=18)
        intro = Gtk.Label(label=_('Use esta conversa como contexto em outros serviços locais. O aplicativo precisa permanecer aberto.'),
                          xalign=0, wrap=True)
        body.append(intro)
        group = Adw.PreferencesGroup(title=_('Conexão'), description=conversa.titulo)
        self.enabled = Adw.SwitchRow(title=_('Ativar API local'), subtitle=_('Acesso somente neste computador (127.0.0.1)'))
        group.add(self.enabled)
        body.append(group)
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class('caption')
        self.status.add_css_class('dimmed')
        body.append(self.status)
        self.url = Gtk.Entry(editable=False)
        self.url.update_property([Gtk.AccessibleProperty.LABEL], [_('URL da API')])
        body.append(self._field(_('Endpoint'), self.url, _('Copiar URL'), self._copy_url))
        self.key = Gtk.PasswordEntry(show_peek_icon=True)
        self.key.update_property([Gtk.AccessibleProperty.LABEL], [_('Chave de acesso da API')])
        self.key.set_editable(False)
        self.key.set_property('placeholder-text', _('Chave não disponível nesta execução'))
        body.append(self._field(_('Chave de acesso'), self.key, _('Copiar chave'), self._copy_key))
        hint = Gtk.Label(label=_('A chave original fica disponível apenas nesta execução. Depois de reabrir, gere uma nova se precisar copiá-la. Renovar revoga a anterior.'), xalign=0, wrap=True)
        hint.add_css_class('caption')
        hint.add_css_class('dimmed')
        body.append(hint)
        self.renew = Gtk.Button(label=_('Gerar nova chave'))
        self.renew.set_halign(Gtk.Align.START)
        self.renew.connect('clicked', self._confirm_renew)
        body.append(self.renew)
        self.origins = Gtk.Entry(placeholder_text='http://localhost:3000, http://localhost:5173')
        self.origins.update_property([Gtk.AccessibleProperty.LABEL], [_('Origens de sites permitidas')])
        self.origins.set_text(', '.join(conversa.api_origins))
        origins_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        origins_group.append(Gtk.Label(label=_('Origens de sites permitidas (CORS)'), xalign=0, wrap=True))
        origins_group.append(self.origins)
        origins_hint = Gtk.Label(label=_('Separe por vírgulas. Deixe vazio para usar apenas por serviços de backend. Não use a chave em um site público.'), xalign=0, wrap=True)
        origins_hint.add_css_class('caption')
        origins_hint.add_css_class('dimmed')
        origins_group.append(origins_hint)
        save = Gtk.Button(label=_('Aplicar origens'), halign=Gtk.Align.START)
        save.connect('clicked', lambda *_: self._apply())
        origins_group.append(save)
        self.advanced = Adw.ExpanderRow(title=_('Avançado'), subtitle=_('Origens de sites (CORS) e funcionamento'))
        origins_group.set_margin_start(12)
        origins_group.set_margin_end(12)
        origins_group.set_margin_bottom(12)
        self.advanced.add_row(origins_group)
        advanced_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        advanced_list.add_css_class('boxed-list')
        advanced_list.append(self.advanced)
        info = Gtk.Label(label=_('Usa o modelo, raciocínio, histórico e RAG desta conversa. As chamadas não alteram o chat. Uma resposta por vez, compartilhada com a interface.'), xalign=0, wrap=True)
        info.add_css_class('caption')
        info.add_css_class('dimmed')
        origins_group.append(info)
        body.append(advanced_list)
        self.example = Gtk.Button(label=_('Copiar exemplo cURL'))
        self.example.connect('clicked', self._copy_example)
        body.append(self.example)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    propagate_natural_height=True, max_content_height=560)
        scroll.set_child(body)
        toolbar.set_content(scroll)
        self.toast_overlay = Adw.ToastOverlay(child=toolbar)
        self.set_child(self.toast_overlay)
        self.origins.connect('changed', self._clear_validation)
        self.enabled.connect('notify::active', self._toggled)
        self._handler = controller.connect('changed', self._refresh)
        self.connect('closed', lambda *_: controller.disconnect(self._handler))
        self._refresh()
        self.set_focus(self.enabled)

    def _field(self, title, entry, action, callback):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(Gtk.Label(label=title, xalign=0))
        row = Gtk.Box(spacing=6)
        entry.set_hexpand(True)
        row.append(entry)
        button = Gtk.Button(icon_name='edit-copy-symbolic', tooltip_text=action)
        button.update_property([Gtk.AccessibleProperty.LABEL], [action])
        button.connect('clicked', callback)
        if getattr(self, 'key', None) is entry:
            self.copy_key_button = button
        row.append(button)
        box.append(row)
        return box

    def _refresh(self, *_args):
        c = self.conversa
        self._updating = True
        self.enabled.set_active(c.api_enabled)
        self._updating = False
        self.url.set_text(self.controller.api.url(c))
        key = self.controller.api_keys.get(c.identificador, '')
        if self.key.get_text() != key:
            self.key.set_text(key)
        self.example.set_sensitive(c.api_enabled and bool(key))
        self.copy_key_button.set_sensitive(bool(key))
        self.renew.set_sensitive(c.api_enabled)
        error = self._validation_error or (self.controller.api_error if c.api_enabled else '')
        if error:
            status = error
        elif not c.api_enabled:
            status = _('API desativada.')
        elif self.controller.api.server is None:
            status = _('API configurada, mas o servidor local não está disponível.')
        elif not self.controller.servico_ativo:
            status = _('Aguardando conexão com o Ollama.')
        elif c.modelo not in self.controller.modelos:
            status = _('Modelo indisponível. Selecione outro explicitamente na conversa.')
        elif self.controller.conversa_api is c:
            status = _('Respondendo a uma chamada da API…')
        elif self.controller.gerando or self.controller.conversa_api is not None:
            status = _('API ativa. Aguardando a resposta em andamento.')
        else:
            status = _('Pronta para receber chamadas. Modelo: %s') % c.modelo
        self.status.set_label(status)
        if error:
            self.status.add_css_class('error')
        else:
            self.status.remove_css_class('error')

    def _clear_validation(self, *_args):
        self._validation_error = ''
        self._refresh()

    def _confirm_renew(self, *_args):
        dialog = Adw.AlertDialog(heading=_('Gerar uma nova chave?'),
                                body=_('A chave anterior será revogada e as chamadas em andamento serão canceladas. Será necessário atualizar os serviços que usam esta API.'))
        dialog.add_response('cancelar', _('Cancelar'))
        dialog.add_response('renovar', _('Gerar nova chave'))
        dialog.set_close_response('cancelar')
        dialog.set_default_response('cancelar')
        dialog.set_response_appearance('renovar', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect('response', lambda _dialog, choice: self._apply(renew=True) if choice == 'renovar' else None)
        dialog.present(self)

    def _toggled(self, *_args):
        if not self._updating:
            self._apply(disabling=not self.enabled.get_active())

    def _apply(self, renew=False, disabling=False):
        try:
            origins = [origin.strip() for origin in self.origins.get_text().split(',') if origin.strip()]
            if disabling:
                origins = self.conversa.api_origins
            self.controller.configurar_api(self.conversa, self.enabled.get_active(), origins, renovar=renew)
        except (ValueError, RuntimeError) as exc:
            self._validation_error = str(exc)
            self._refresh()
            return
        self._validation_error = ''
        self._refresh()

    def _copy(self, text):
        self.get_display().get_clipboard().set(text)

    def _feedback(self, title):
        self.toast_overlay.add_toast(Adw.Toast(title=title, timeout=3))
        if self.status.get_at_context() is not None:
            self.status.announce(title, Gtk.AccessibleAnnouncementPriority.LOW)

    def _copy_url(self, *_args):
        self._copy(self.controller.api.url(self.conversa))
        self._feedback(_('URL copiada'))

    def _copy_key(self, *_args):
        key = self.controller.api_keys.get(self.conversa.identificador, '')
        if key:
            self._copy(key)
            self._feedback(_('Chave copiada'))
        else:
            self._feedback(_('Gere uma nova chave para copiá-la.'))

    def _copy_example(self, *_args):
        key = self.controller.api_keys.get(self.conversa.identificador, '')
        if not key:
            return
        self._copy('curl --fail-with-body ' + shlex.quote(self.controller.api.url(self.conversa))
                   + ' \\\n  -H ' + shlex.quote('Authorization: Bearer ' + key)
                   + ' \\\n  -H ' + shlex.quote('Content-Type: application/json')
                   + ' \\\n  -d ' + shlex.quote(json.dumps({'message': 'Explique o conteúdo desta conversa.'}, ensure_ascii=False)))
        self._feedback(_('Exemplo copiado'))
