"""Navegação com os componentes nativos Adw.Sidebar e Adw.SidebarItem."""

from gettext import gettext as _, ngettext

from ..resources import template, action_icon
from gi.repository import Adw, Gio, GLib, GObject, Gtk


@template('sidebar')
class ConversationSidebar(Gtk.Box):
    """Relaciona itens da sidebar a conversas, sem administrar a sessão."""

    __gtype_name__ = 'InstancesSidebar'
    __gsignals__ = {
        'selected': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'delete-requested': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'rag-requested': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'rename-requested': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'api-requested': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'copy-requested': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'clear-requested': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }
    new_button = Gtk.Template.Child()
    search_button = Gtk.Template.Child()
    search_entry = Gtk.Template.Child()
    search_bar = Gtk.Template.Child()
    empty_state = Gtk.Template.Child()
    clear_search_button = Gtk.Template.Child()
    storage_label = Gtk.Template.Child()
    navigation = Gtk.Template.Child()
    section = Gtk.Template.Child()

    def __init__(self):
        super().__init__()
        self.new_button.set_child(Gtk.Image.new_from_gicon(action_icon('plus-framed-symbolic')))
        self._conversations = {}
        self._selected_conversation = None
        self._gerando = None
        self._indexando = None
        self._api = None
        self.search_bar.connect_entry(self.search_entry)
        self.search_bar.connect('notify::search-mode-enabled', self._search_mode_changed)
        self.search_entry.connect('notify::text', self._search_changed)
        self.search_entry.connect('stop-search', self._stop_search)
        self.search_entry.connect('activate', self._activate_search_result)
        self.clear_search_button.connect('clicked', self._clear_search)
        self.navigation.connect('activated', self._activated)
        self._context_menu = Gio.Menu()
        self.navigation.set_menu_model(self._context_menu)
        self._row_actions = Gio.SimpleActionGroup()
        for name, signal in (('rename', 'rename-requested'), ('documents', 'rag-requested'),
                             ('api', 'api-requested'), ('copy', 'copy-requested'),
                             ('clear', 'clear-requested'), ('delete', 'delete-requested')):
            action = Gio.SimpleAction.new(name, GLib.VariantType.new('s'))
            action.connect('activate', self._row_action, signal)
            self._row_actions.add_action(action)
        self.insert_action_group('conversation', self._row_actions)
        self.navigation.connect('setup-menu', self._setup_menu)
        self.navigation.update_property([Gtk.AccessibleProperty.LABEL], [_('Conversas')])
        self.new_button.update_property([Gtk.AccessibleProperty.LABEL], [_('Nova conversa')])
        self.search_button.update_property([Gtk.AccessibleProperty.LABEL], [_('Buscar conversas')])

    def adicionar_conversa(self, conversa) -> None:
        # Uma busca antiga não deve ocultar a conversa recém-criada.
        self.search_bar.set_search_mode(False)
        self.search_entry.set_text('')
        item = Adw.SidebarItem(title=conversa.titulo)
        self._conversations[item] = conversa
        self.section.prepend(item)
        self.navigation.set_selected(0)
        self._selected_conversation = conversa
        self.atualizar_titulos()

    def remover_conversa(self, conversa, selecionada) -> None:
        for item, current in list(self._conversations.items()):
            if current is conversa:
                del self._conversations[item]
                self.section.remove(item)
                break
        self.search_bar.set_search_mode(False)
        self.selecionar_conversa(selecionada)

    def atualizar_titulos(self) -> None:
        for item, conversa in self._conversations.items():
            if item.get_title() != conversa.titulo:
                item.set_title(conversa.titulo)
            tooltip = GLib.markup_escape_text(conversa.titulo)
            if item.get_tooltip() != tooltip:
                item.set_tooltip(tooltip)
        self.set_activity(self._gerando, self._indexando, self._api)

    def set_activity(self, gerando=None, indexando=None, api=None) -> None:
        self._gerando, self._indexando = gerando, indexando
        self._api = api
        for item, conversa in self._conversations.items():
            subtitle = (_('Respondendo…') if conversa is gerando else
                        _('Respondendo pela API…') if conversa is api else
                        _('Indexando documentos…') if conversa is indexando else
                        ngettext('%s documento', '%s documentos', len(conversa.documentos))
                        % len(conversa.documentos) if conversa.documentos else '')
            if item.get_subtitle() != subtitle:
                item.set_subtitle(subtitle)

    def selecionar_conversa(self, conversa, revelar=True):
        if revelar:
            self.search_entry.set_text('')
        self._selected_conversation = conversa
        for index in range(self.navigation.get_items().get_n_items()):
            item = self.navigation.get_item(index)
            if self._conversations.get(item) is conversa:
                self.navigation.set_selected(index)
                return
        self.navigation.set_selected(Gtk.INVALID_LIST_POSITION)

    def _search_mode_changed(self, *_args):
        if self.search_bar.get_search_mode():
            self.search_entry.grab_focus()
        else:
            self.search_entry.set_text('')
            self.selecionar_conversa(self._selected_conversation, revelar=False)

    def _search_changed(self, *_args):
        searching = bool(self.search_entry.get_text())
        self.empty_state.set_title(_('Nenhum resultado') if searching else _('Nenhuma conversa'))
        self.empty_state.set_description(_('Tente outro termo.') if searching else
                                         _('Crie uma conversa para começar.'))
        self.clear_search_button.set_visible(searching)

    def _clear_search(self, *_args):
        self.search_entry.set_text('')
        self.search_entry.grab_focus()

    def _stop_search(self, *_args):
        self.search_bar.set_search_mode(False)
        self.navigation.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def _activate_search_result(self, *_args):
        filtro = self.navigation.get_filter()
        selected = self.navigation.get_selected_item()
        for index in range(self.navigation.get_items().get_n_items()):
            item = self.navigation.get_item(index)
            if item is selected and filtro.match(item):
                self._activated(self.navigation, index)
                return
        for index in range(self.navigation.get_items().get_n_items()):
            if filtro.match(self.navigation.get_item(index)):
                self._activated(self.navigation, index)
                return

    def buscar(self) -> None:
        self.search_button.set_active(True)
        self.search_entry.grab_focus()

    def carregar_conversas(self, conversas, atual):
        for item in list(self._conversations):
            self.section.remove(item)
        self._conversations.clear()
        self._selected_conversation = None
        for conversa in reversed(conversas):
            self.adicionar_conversa(conversa)
        self.selecionar_conversa(atual)

    def _activated(self, _sidebar, index) -> None:
        item = self.navigation.get_item(index)
        if item in self._conversations:
            conversa = self._conversations[item]
            self.selecionar_conversa(conversa, revelar=False)
            self.emit('selected', conversa)

    def _conversation_menu(self, prefix, conversa=None):
        menu = Gio.Menu()
        for entries in (
            (('rename', _('Renomear…')), ('documents', _('Documentos…')), ('api', _('API da conversa…'))),
            (('copy', _('Copiar última resposta')),),
            (('clear', _('Limpar mensagens…')), ('delete', _('Excluir conversa…'))),
        ):
            section = Gio.Menu()
            for name, label in entries:
                entry = Gio.MenuItem.new(label, None)
                if conversa is None:
                    entry.set_detailed_action(prefix + '.' + name)
                else:
                    entry.set_action_and_target_value(prefix + '.' + name, GLib.Variant('s', conversa.identificador))
                section.append_item(entry)
            menu.append_section(None, section)
        return menu

    def _setup_menu(self, _navigation, item):
        conversa = self._conversations.get(item)
        if conversa is None:
            return
        self._context_menu.remove_all()
        menu = self._conversation_menu('conversation', conversa)
        for index in range(menu.get_n_items()):
            self._context_menu.append_section(None, menu.get_item_link(index, 'section'))
        busy = conversa is self._gerando or conversa is self._indexando or conversa is self._api
        self._row_actions.lookup_action('delete').set_enabled(not busy)
        self._row_actions.lookup_action('clear').set_enabled(not busy and bool(conversa.mensagens))
        self._row_actions.lookup_action('copy').set_enabled(bool(conversa.ultima_resposta))

    def _emit_row_action(self, conversa, name, signal):
        if not any(current is conversa for current in self._conversations.values()):
            return
        busy = conversa is self._gerando or conversa is self._indexando or conversa is self._api
        if name in ('delete', 'clear') and busy:
            return
        self.emit(signal, conversa)

    def _row_action(self, action, value, signal):
        conversa = next((c for c in self._conversations.values() if c.identificador == value.get_string()), None)
        if conversa is not None:
            self._emit_row_action(conversa, action.get_name(), signal)
