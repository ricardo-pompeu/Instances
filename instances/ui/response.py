"""Resposta legível com blocos GTK nativos; streaming continua em texto simples."""

from gettext import gettext as _
from gi.repository import Gtk, Pango
from ..markdown import blocks, inline


class ResponseView(Gtk.Box):
    def __init__(self, text, copy, formatted=True):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10, hexpand=True)
        self._text = None
        self._formatted = None
        self._copy = copy
        self.set_text(text, formatted)

    def get_text(self):
        return self._text

    def set_text(self, text, formatted=True):
        if self._text == text and self._formatted == formatted:
            return
        if not formatted and self._formatted is False:
            self.get_first_child().set_text(text)
            self._text = text
            return
        self._text, self._formatted = text, formatted
        child = self.get_first_child()
        while child:
            self.remove(child)
            child = self.get_first_child()
        for kind, value, language in blocks(text) if formatted else [('plain', text, '')]:
            if kind == 'code':
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                box.add_css_class('code-block')
                header = Gtk.Box(spacing=6)
                name = Gtk.Label(label=language or _('Código'), xalign=0, hexpand=True)
                name.set_ellipsize(Pango.EllipsizeMode.END)
                name.set_max_width_chars(18)
                name.set_tooltip_text(language or _('Código'))
                name.add_css_class('caption')
                header.append(name)
                button = Gtk.Button(label=_('Copiar código'), halign=Gtk.Align.END)
                button.add_css_class('flat')
                button.connect('clicked', lambda _button, code=value: self._copy(code))
                header.append(button)
                box.append(header)
                label = Gtk.Label(label=value, selectable=True, xalign=0)
                label.add_css_class('monospace')
                scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                            vscrollbar_policy=Gtk.PolicyType.NEVER)
                scroll.set_child(label)
                box.append(scroll)
                self.append(box)
            else:
                label = Gtk.Label(xalign=0, selectable=True, hexpand=True, wrap=True)
                label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                label.set_natural_wrap_mode(Gtk.NaturalWrapMode.NONE)
                label.add_css_class('document')
                if kind == 'plain':
                    label.set_text(value)
                else:
                    label.set_markup(inline(value))
                if kind == 'heading':
                    label.add_css_class('heading')
                elif kind == 'quote':
                    label.add_css_class('quote-block')
                self.append(label)
