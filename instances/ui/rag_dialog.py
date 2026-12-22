"""Documentos usados como referência na conversa atual."""

from gettext import gettext as _, ngettext

from gi.repository import Adw, Gio, GLib, Gtk


def document_file_dialog():
    filters = Gio.ListStore.new(Gtk.FileFilter)
    supported = Gtk.FileFilter(name=_('Documentos (PDF, TXT, Markdown)'))
    for suffix in ('pdf', 'txt', 'md', 'markdown'):
        supported.add_suffix(suffix)
    filters.append(supported)
    return Gtk.FileDialog(title=_('Adicionar documentos'), filters=filters, default_filter=supported)


def confirm_remove_document(parent, controller, notice, conversa, documento):
    dialog = Adw.AlertDialog(heading=_('Remover documento?'),
                            body=_('“%s” e seus embeddings serão removidos desta conversa. O arquivo original não será alterado. Para usar novamente, será necessário importá-lo.') % documento.nome)
    dialog.add_response('cancelar', _('Cancelar'))
    dialog.add_response('remover', _('Remover'))
    dialog.set_default_response('cancelar')
    dialog.set_close_response('cancelar')
    dialog.set_response_appearance('remover', Adw.ResponseAppearance.DESTRUCTIVE)
    def response(_dialog, value):
        if value == 'remover':
            try:
                controller.remover_documento(conversa, documento)
            except RuntimeError as exc:
                notice(str(exc))
    dialog.connect('response', response)
    dialog.present(parent)


class RagDialog(Adw.Dialog):
    def __init__(self, controller, notice, conversa=None):
        super().__init__(title=_('Documentos'), content_width=440)
        self.set_follows_content_size(True)
        self._controller = controller
        self._conversa = conversa if conversa is not None else controller.conversa_atual
        self._notice = notice
        self._closed = False
        self._picking = False
        self._cancellable = None
        self._document_state = None
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                          margin_start=18, margin_end=18,
                          margin_top=12, margin_bottom=18)
        description = Gtk.Label(
            label=_('Adicione documentos para consultar nesta conversa.\nPDF, TXT ou Markdown. Salvos neste computador.'),
            xalign=0, wrap=True,
        )
        content.append(description)
        title = Gtk.Label(label=self._conversa.titulo, xalign=0, wrap=True)
        title.add_css_class('heading')
        content.append(title)
        self.model_entry = Adw.EntryRow(title=_('Modelo de embeddings'))
        self.model_entry.set_text(self._conversa.modelo_embeddings or '')
        self.model_entry.update_property([Gtk.AccessibleProperty.LABEL], [_('Modelo de embeddings')])
        self.model_hint = Adw.ActionRow(title=_('Seleção automática'), use_markup=False)
        self.model_hint.set_subtitle_lines(0)
        self.advanced = Adw.ExpanderRow(title=_('Avançado'))
        self.advanced.add_row(self.model_entry)
        self.advanced.add_row(self.model_hint)
        advanced_group = Adw.PreferencesGroup()
        advanced_group.add(self.advanced)
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class('dimmed')
        self.status.add_css_class('caption')
        content.append(self.status)
        self.documents = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.documents.add_css_class('boxed-list')
        content.append(self.documents)
        content.append(advanced_group)
        self.content_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                propagate_natural_height=True,
                                                max_content_height=420)
        self.content_scroll.set_propagate_natural_width(True)
        self.content_scroll.set_max_content_width(440)
        self.content_scroll.set_child(content)
        self.add_button = Gtk.Button(label=_('Adicionar documentos…'))
        self.add_button.add_css_class('suggested-action')
        self.add_button.connect('clicked', self._selecionar_arquivos)
        self.cancel_button = Gtk.Button(label=_('Cancelar indexação'), visible=False)
        self.cancel_button.connect('clicked', lambda *_: controller.cancelar_indexacao(self._conversa))
        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                         margin_start=18, margin_end=18,
                         margin_top=12, margin_bottom=18)
        footer.append(self.add_button)
        footer.append(self.cancel_button)
        toolbar.add_bottom_bar(footer)
        toolbar.set_content(self.content_scroll)
        self.set_child(toolbar)
        self.set_focus(self.add_button)
        self._handler = controller.connect('changed', self._refresh)
        self.connect('closed', self._on_closed)
        self._refresh()

    def _refresh(self, *_args):
        if self._closed:
            return
        busy = self._controller.conversa_ocupada(self._conversa)
        self.add_button.set_sensitive(not busy and not self._controller.indexando and not self._picking)
        documentos = self._conversa.documentos
        self.model_entry.set_editable(not busy and not documentos and not self._picking)
        if (self._conversa.modelo_embeddings
                and self.model_entry.get_text() != self._conversa.modelo_embeddings):
            self.model_entry.set_text(self._conversa.modelo_embeddings)
        self.model_hint.set_title(_('Modelo em uso') if documentos else _('Seleção automática'))
        self.model_hint.set_subtitle(
            _('Remova os documentos para trocar o modelo.') if documentos else
            _('Deixe o campo vazio para usar um modelo instalado ou baixar o EmbeddingGemma.'))
        self.documents.set_visible(bool(documentos))
        indexando = self._controller.indexando_conversa is self._conversa
        self.add_button.set_visible(not indexando)
        self.advanced.set_subtitle(self._conversa.modelo_embeddings or _('Seleção automática do modelo de embeddings'))
        self.cancel_button.set_visible(indexando)
        self.cancel_button.set_sensitive(indexando and not self._controller._rag_cancel.is_set())
        erro = self._controller.rag_error if self._controller.rag_error_conversa is self._conversa else ''
        self.status.set_label(self._controller.rag_status if indexando else erro if erro else
                              (ngettext('%s documento indexado', '%s documentos indexados',
                                        len(documentos)) % len(documentos)
                               if documentos else _('Nenhum documento adicionado.')))
        if erro:
            self.status.add_css_class('error')
        else:
            self.status.remove_css_class('error')
        state = (tuple(id(doc) for doc in documentos), busy)
        if state == self._document_state:
            self.set_content_height(-1)
            return
        self._document_state = state
        child = self.documents.get_first_child()
        while child is not None:
            self.documents.remove(child)
            child = self.documents.get_first_child()
        for doc in documentos:
            row = Adw.ActionRow(title=doc.nome, use_markup=False)
            row.set_title_lines(2)
            row.set_tooltip_text(doc.nome)
            button = Gtk.Button(label=_('Remover'), valign=Gtk.Align.CENTER,
                                sensitive=not busy)
            button.add_css_class('flat')
            button.connect('clicked', lambda _b, value: self._remover(value), doc)
            row.add_suffix(button)
            self.documents.append(row)
        self.set_content_height(-1)

    def _remover(self, documento):
        confirm_remove_document(self.get_root(), self._controller, self._notice, self._conversa, documento)

    def _selecionar_arquivos(self, *_args):
        chooser = document_file_dialog()
        self._cancellable = Gio.Cancellable()
        self._picking = True
        self._refresh()
        chooser.open_multiple(self.get_root(), self._cancellable, self._arquivos_selecionados)

    def _arquivos_selecionados(self, chooser, result):
        self._picking = False
        try:
            files = chooser.open_multiple_finish(result)
            if self._closed:
                return
            caminhos = [files.get_item(i).get_path() for i in range(files.get_n_items())]
            if not all(caminhos):
                raise ValueError(_('Selecione arquivos locais.'))
            self._controller.adicionar_documentos(
                caminhos, self._conversa, self.model_entry.get_text().strip() or None)
        except GLib.Error as exc:
            if not (exc.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED)
                    or exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED)):
                if not self._closed:
                    self._notice(_('Não foi possível abrir os arquivos: %s') % exc.message)
        except (ValueError, RuntimeError) as exc:
            self._notice(str(exc))
        finally:
            self._refresh()

    def _on_closed(self, *_args):
        self._closed = True
        self._controller.disconnect(self._handler)
        if self._cancellable is not None:
            self._cancellable.cancel()
