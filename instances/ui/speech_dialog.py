"""Preferências do ditado; a gravação acontece diretamente no compositor."""
from gettext import gettext as _
from gi.repository import Adw, Gtk
from ..speech import MODELS, SpeechBackend
from ..speech_session import SpeechSession


class SpeechSettingsDialog(Adw.PreferencesDialog):
    def __init__(self, backend=None):
        super().__init__(title=_('Configurações do ditado'), content_width=440)
        self.backend = backend or SpeechBackend()
        self.closed = False
        self.session = SpeechSession(lambda text: None, self._refresh, backend=self.backend)
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(description=_('O microfone no campo de mensagem inicia a gravação. Clique novamente para transcrever.'))
        self.language = Adw.ComboRow(title=_('Idioma'), model=Gtk.StringList.new([_('Português'), _('Inglês'), _('Espanhol')]))
        self.language.set_selected(tuple(MODELS).index(self.backend.language()))
        self.language.connect('notify::selected', self._language_changed)
        group.add(self.language)
        self.model = Adw.ActionRow(title=_('Whisper · Base'), subtitle=_('Modelo multilíngue local · cerca de 57 MB'))
        self.primary = Gtk.Button(label=_('Baixar modelo de voz'), valign=Gtk.Align.CENTER)
        self.primary.connect('clicked', self._prepare)
        self.model.add_suffix(self.primary)
        group.add(self.model)
        self.status = Adw.ActionRow(title=_('Estado do modelo'))
        group.add(self.status)
        page.add(group)
        self.add(page)
        self.set_can_close(False)
        self.connect('close-attempt', self._close)
        self.connect('closed', self._closed)
        self._refresh(self.session)

    def _language_changed(self, *_args):
        language = tuple(MODELS)[self.language.get_selected()]
        try:
            self.backend.save_language(language)
            self.session.language = language
            self._refresh(self.session)
        except (OSError, ValueError) as exc:
            self.status.set_subtitle(_('Não foi possível salvar o idioma.'))
            self.status.add_css_class('error')

    def _prepare(self, *_args):
        if self.session.state == 'idle':
            self.session._prepare()

    def _refresh(self, session):
        if self.closed:
            return
        preparing = session.state == 'preparing'
        ready = self.backend.ready(self.session.language)
        self.language.set_sensitive(not preparing)
        self.primary.set_sensitive(not ready and not preparing)
        self.primary.set_label(_('Pronto') if ready else _('Baixando…') if preparing else _('Baixar'))
        self.status.set_subtitle(session.message or (_('Pronto para uso offline') if ready else _('Modelo ainda não baixado')))
        (self.status.add_css_class if session.error else self.status.remove_css_class)('error')

    def _close(self, *_args):
        self._closed()
        self.force_close()

    def _closed(self, *_args):
        self.closed = True
        self.session.close()
