"""Prévia visual com dados fictícios; nunca acessa Ollama nem systemd.

Use python3 tools/ui_preview.py --empty ou --narrow para inspecionar o layout.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gi

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio, GLib

from instances.application import InstancesApplication
from instances.controller import InstancesController
from instances.conversations import Mensagem
from instances.ui.window import InstancesWindow
from instances.ui.rag_dialog import RagDialog
from instances.ui.api_dialog import ApiDialog
from instances.rag import Documento


class PreviewController(InstancesController):
    def verificar(self):
        self.servico_ativo = True
        self.modelos = ['llama3.2:3b', 'gemma3:4b', 'qwen3:8b']
        self.status = 'Conectado • 3 modelos disponíveis'
        self.emit('models-changed')
        self.emit('changed')

    def gerar(self, texto, modelo):
        # As ações de rede permanecem desabilitadas nesta ferramenta visual.
        self.emit('notice', 'Prévia visual: nenhuma mensagem foi enviada ao Ollama')

    def baixar(self, nome):
        self.emit('notice', 'Prévia visual: nenhum modelo será baixado')

    def buscar_modelos(self):
        self.verificar()

    def adicionar_documentos(self, caminhos, conversa=None, modelo_embeddings=None):
        self.emit('notice', 'Prévia visual: nenhum documento será indexado')

    def configurar_api(self, conversa, enabled, origins, renovar=False):
        self.emit('notice', 'Prévia visual: nenhuma API será ativada')
        return ''


class PreviewApplication(InstancesApplication):
    def __init__(self):
        super().__init__()
        self.set_flags(Gio.ApplicationFlags.NON_UNIQUE)

    def do_activate(self):
        window = InstancesWindow(self, PreviewController())
        if '--empty' not in sys.argv:
            previous = window.controller.nova_conversa('gemma3:4b')
            previous.titulo = 'Ideias para um projeto'
            window.sidebar.adicionar_conversa(previous)
            conversa = window.controller.nova_conversa('llama3.2:3b')
            conversa.titulo = 'Aprendendo libadwaita'
            conversa.mensagens = [
                Mensagem(True, 'Como posso começar a criar um aplicativo para o GNOME?'),
                Mensagem(False, 'Comece com uma ideia pequena e um fluxo claro.\n\n'
                         'Uma janela com Adw.ApplicationWindow, uma Adw.HeaderBar '
                         'e uma área de conteúdo já é um bom primeiro passo.\n\n'
                         'Depois, use componentes nativos para navegação, preferências '
                         'e feedback. Assim você mantém a aparência e o comportamento '
                         'consistentes com o GNOME.'),
            ]
            conversa.ultima_resposta = conversa.mensagens[-1].texto
            if '--markdown' in sys.argv:
                conversa.mensagens[-1].texto = ('## Resumo do projeto\n\n'
                    '**Objetivo:** manter uma interface simples e acessível.\n\n'
                    '- Conversas locais\n- Documentos por conversa\n\n'
                    '```python\nprint("Olá, GNOME!")\n```\n\n'
                    'Consulte a [documentação](https://developer.gnome.org/hig/).')
            if '--sidebar-documents' in sys.argv:
                conversa.documentos = [Documento('/preview/guia.pdf', 'guia.pdf', (), 100)]
                previous.titulo = 'Ideias para um projeto com um título muito longo'
            window.sidebar.adicionar_conversa(conversa)
            window._present_conversation()
        if '--attachments' in sys.argv:
            window.controller.conversa_atual.documentos = [
                Documento(f'/preview/{name}', name, (), 100)
                for name in ('Manual.pdf', 'Notas.md', 'Contrato.pdf', 'Prazos.txt',
                             'Referências.pdf', 'Relatório de acompanhamento anual.pdf', 'Projeto.md')]
            window.controller.emit('changed')
        window.sidebar.atualizar_titulos()
        if '--dictating' in sys.argv:
            from types import SimpleNamespace
            window._speech_conversa = window.controller.conversa_atual
            window._speech_session = SimpleNamespace(
                state='recording', message='Gravando · 00:12', closed=False, error=False,
                close=lambda: None)
            window._speech_changed(window._speech_session)
        if '--narrow' in sys.argv:
            window.set_default_size(390, 720)
        if '--compact' in sys.argv:
            window.set_default_size(390, 360)
        if '--dark' in sys.argv:
            self.get_style_manager().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        elif '--light' in sys.argv:
            self.get_style_manager().set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
        window.present()
        if '--api' in sys.argv:
            ApiDialog(window.controller, window._toast, window.controller.conversa_atual).present(window)
        if '--show-sidebar' in sys.argv or '--search' in sys.argv:
            def show_sidebar():
                window.divisao.set_show_sidebar(True)
                if '--search' in sys.argv:
                    window._buscar_conversas()
                    window.sidebar.search_entry.set_text('inexistente')
                return False
            GLib.timeout_add(200, show_sidebar)
        if '--rag' in sys.argv or '--rag-documents' in sys.argv or '--rag-advanced' in sys.argv:
            if '--rag-documents' in sys.argv or '--rag-advanced' in sys.argv:
                conversa = window.controller.conversa_atual
                conversa.modelo_embeddings = 'embeddinggemma:latest'
                conversa.documentos = [Documento(
                    f'/preview/documento-{i}.pdf',
                    f'Documento de referência número {i}.pdf', (), 100)
                    for i in range(1, 2 if '--rag-advanced' in sys.argv else 13)]
            dialog = RagDialog(window.controller, window._toast)
            if '--rag-advanced' in sys.argv:
                dialog.advanced.set_expanded(True)
            dialog.present(window)


raise SystemExit(PreviewApplication().run([sys.argv[0]]))
