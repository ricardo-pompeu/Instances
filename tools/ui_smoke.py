"""Verifica templates, navegação e streaming sem acessar Ollama ou systemd."""

import threading
import os
import time
import tempfile
from pathlib import Path
from unittest.mock import patch, Mock

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

if not Gtk.init_check() or Gdk.Display.get_default() is None:
    print('Sem display: teste GTK ignorado')
    raise SystemExit(77)

# Os testes conferem o layout final, sem depender da duração das transições.
Gtk.Settings.get_default().set_property('gtk-enable-animations', False)
font_scale = float(os.environ.get('INSTANCES_TEST_FONT_SCALE', '1'))
if font_scale != 1:
    font = Pango.FontDescription.from_string(Gtk.Settings.get_default().get_property('gtk-font-name'))
    font.set_size(round(font.get_size() * font_scale))
    Gtk.Settings.get_default().set_property('gtk-font-name', font.to_string())

from instances.application import InstancesApplication
from instances.controller import InstancesController
from instances.config import APP_ID
from instances.ui.download_dialog import DownloadDialog
from instances.ui.window import InstancesWindow
from instances.ui.rag_dialog import RagDialog
from instances.ui.api_dialog import ApiDialog


class FakeEmbeddings:
    def preparar(self, preferido, progresso, cancelar):
        return preferido or 'fake-embedding'

    def embed(self, modelo, textos, consulta=False):
        return [[1.0, 0.0, 0.0] for _ in textos]


class OfflineController(InstancesController):
    def verificar(self):
        pass


class FakeClient:
    def __init__(self):
        self.cancelar = threading.Event()
        self.requests = []
        self.thinking_requests = []

    def iniciar(self):
        self.cancelar.clear()

    def parar(self, worker=None):
        self.cancelar.set()

    def iterar_resposta(self, model, messages, think=None, activity=None):
        self.requests.append(messages)
        self.thinking_requests.append(think)
        yield 'resposta simulada'


def drain():
    context = GLib.MainContext.default()
    deadline = time.monotonic() + 0.15
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def row_action(sidebar, item, name):
    sidebar.navigation.emit('setup-menu', item)
    sidebar._row_actions.lookup_action(name).activate(
        GLib.Variant('s', sidebar._conversations[item].identificador))


app = InstancesApplication()
thinking_patch = patch('instances.ui.window.opcoes_raciocinio',
                       lambda model: [False, True] if model == 'outro' else [])
thinking_patch.start()
app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
app.register(None)
if os.environ.get('ADW_DEBUG_HIGH_CONTRAST') == '1':
    assert app.get_style_manager().get_high_contrast()
jobs = []
controller = OfflineController(client=FakeClient(), worker=jobs.append, embeddings=FakeEmbeddings())
window = InstancesWindow(app, controller)
window.present()
dialog = DownloadDialog(controller, lambda text: None)
dialog.present(window)
drain()
assert controller.conversa_atual is not None
model_before = controller.conversa_atual.modelo
controller.conversa_atual.modelo = 'modelo-indisponivel'
window._selecionar(window.sidebar, controller.conversa_atual)
assert controller.conversa_atual.modelo == 'modelo-indisponivel'
assert window._modelo_selecionado() is None
assert 'não está disponível' in window.combo.get_subtitle()
assert window.modelo_resumo.get_text() == 'modelo-indisponivel'
controller.conversa_atual.modelo = model_before
window._selecionar(window.sidebar, controller.conversa_atual)
assert window.divisao.get_sidebar() is window.sidebar
assert isinstance(window.sidebar.navigation, Adw.Sidebar)
assert not window.sidebar.section.get_title()
assert not window.sidebar.storage_label.get_visible()
assert window.menu_button.get_visible() and window.menu_button.get_primary()
window.divisao.set_show_sidebar(False)
assert window.menu_button.get_visible() and window.menu_button.get_primary()
window.divisao.set_show_sidebar(True)
assert window.menu_button.get_visible() and window.menu_button.get_primary()
assert Gtk.IconTheme.get_for_display(window.get_display()).has_icon(APP_ID)
assert Gtk.IconTheme.get_for_display(window.get_display()).has_icon(APP_ID + '-symbolic')
assert window.botao_enviar.get_icon_name() == 'go-up-symbolic'
assert window.sidebar.new_button.get_child().get_gicon().get_file().get_basename() == 'plus-framed-symbolic.svg'
assert window.pagina_vazia.get_paintable() is not None
assert Gtk.IconTheme.get_for_display(window.get_display()).has_icon('ai-slop-symbolic')
assert not window.pagina_vazia.has_css_class('compact')
assert window.sugestoes.get_first_child().has_css_class('pill')
assert window.sugestoes.get_orientation() == Gtk.Orientation.VERTICAL
window.sugestoes.get_first_child().emit('clicked')
assert window._prompt_text() == 'Explique de forma simples: '
window.prompt.get_buffer().set_text('')
assert Gtk.IconTheme.get_for_display(window.get_display()).has_icon('go-up-symbolic')
assert not window.lookup_action('enviar').get_enabled()
assert dialog.entry is not None
dialog.entry.set_text('nome com espaços')
assert not dialog.get_response_enabled('baixar')
dialog.entry.set_text('llama3.2:1b')
assert dialog.get_response_enabled('baixar')
dialog.close()
controller.servico_ativo = True
controller.modelos = ['modelo', 'outro']
controller.emit('models-changed')
controller.emit('changed')
first = controller.conversa_atual
window._api()
drain()
api_dialog = window.get_visible_dialog()
assert isinstance(api_dialog, ApiDialog)
assert not api_dialog.enabled.get_active()
assert not api_dialog.copy_key_button.get_sensitive()
assert not api_dialog.example.get_sensitive()
with patch.object(controller.api, 'start'):
    api_dialog.origins.set_text('http://localhost:3000')
    api_dialog.enabled.set_active(True)
    assert first.api_enabled
    assert first.api_origins == ['http://localhost:3000']
    key = api_dialog.key.get_text()
    assert key.startswith('inst_')
    assert api_dialog.example.get_sensitive()
    examples = []
    with patch.object(api_dialog, '_copy', side_effect=examples.append):
        api_dialog._copy_example()
    assert key in examples[0] and 'Authorization: Bearer' in examples[0]
    assert '\\\n  -H' in examples[0]
    api_dialog.renew.emit('clicked')
    drain()
    renewal = window.get_visible_dialog()
    assert isinstance(renewal, Adw.AlertDialog)
    assert renewal.get_default_response() == 'cancelar'
    assert api_dialog.key.get_text() == key
    renewal.emit('response', 'renovar')
    renewal.close()
    assert api_dialog.key.get_text() != key
    api_dialog.origins.set_text('*')
    api_dialog._apply()
    assert api_dialog.status.has_css_class('error')
    validation_error = api_dialog.status.get_text()
    controller.emit('changed')
    assert api_dialog.status.get_text() == validation_error
    assert api_dialog.status.has_css_class('error')
    assert first.api_origins == ['http://localhost:3000']
    api_dialog.enabled.set_active(False)
    assert not first.api_enabled
    api_dialog.origins.set_text('')
    api_dialog._apply()
    assert first.api_origins == []
    api_dialog.enabled.set_active(True)
    api_job = controller.api.acquire(first.identificador, api_dialog.key.get_text())
    assert controller.conversa_api is first
    assert isinstance(window.spinner_geracao, Adw.Spinner)
    assert window.spinner_geracao.get_visible()
    assert window.lookup_action('parar').get_enabled()
    assert window.sidebar.navigation.get_selected_item().get_subtitle() == 'Respondendo pela API…'
    window.lookup_action('parar').activate(None)
    assert controller.conversa_api is None
    assert api_job['client'].cancelar.is_set()
    controller.api.finished(api_job)
    api_dialog.enabled.set_active(False)
api_dialog.close()
drain()
window.combo.set_selected(1)
assert window.thinking_switch.get_visible()
window.thinking_default.set_active(False)
window.thinking_switch.set_active(True)
assert controller.conversa_atual.raciocinio is True
window.thinking_default.set_active(True)
assert controller.conversa_atual.raciocinio is None
window.raciocinio.set_selected(1)
assert controller.conversa_atual.raciocinio is False
window.prompt.get_buffer().set_text('rascunho da primeira')
window.nova_conversa()
assert window.caixa_mensagens.get_first_child() is None
assert window._prompt_text() == ''
second = controller.conversa_atual
assert controller.conversa_atual.raciocinio is None
assert window.raciocinio.get_selected() == 0
window.prompt.get_buffer().set_text('rascunho da segunda')
window._selecionar(window.sidebar, first)
assert window._prompt_text() == 'rascunho da primeira'
assert window._modelo_selecionado() == 'outro'
assert window.raciocinio.get_selected() == 1
window._selecionar(window.sidebar, second)
window.raciocinio.set_selected(1)
assert window._prompt_text() == 'rascunho da segunda'
window.prompt.get_buffer().set_text('primeira pergunta')
assert window.lookup_action('enviar').get_enabled()
window.executar_modelo()
assert not window.raciocinio.get_sensitive()
assert not window.lookup_action('enviar').get_enabled()
assert window.lookup_action('nova-conversa').get_enabled()
controller.parar()
jobs.pop(0)()
drain()
assert controller.client.requests == []  # Cancelar antes do worker evita a chamada HTTP.
assert not window.lookup_action('parar').get_enabled()
window.prompt.get_buffer().set_text('segunda pergunta')
window.executar_modelo()
jobs.pop(0)()
drain()
assert controller.conversa_atual.ultima_resposta == 'resposta simulada'
assert controller.client.thinking_requests[-1] is False
assert window.lookup_action('copiar').get_enabled()
# Atualizar modelos não deve sobrescrever o modelo desta conversa.
window.combo.set_selected(1)
controller.modelos = ['outro', 'modelo']
controller.emit('models-changed')
assert window._modelo_selecionado() == 'outro'
# A desconexão temporária não deve apagar o modelo escolhido.
controller.modelos = []
controller.emit('models-changed')
assert controller.conversa_atual.modelo == 'outro'
controller.modelos = ['outro', 'modelo']
controller.emit('models-changed')
assert window._modelo_selecionado() == 'outro'
controller._download_progress('modelo', 'baixando', 0.4)
controller.baixando = True
controller.emit('changed')
assert window.download_progress.get_fraction() == 0.4
controller.baixando = False
controller.emit('changed')
# Dialogs novos também precisam carregar sem erros GTK.
window._shortcuts()
drain()
window.get_visible_dialog().close()
window._confirmar_limpar()
drain()
confirm = window.get_visible_dialog()
assert confirm.get_default_response() == 'cancelar'
confirm.close()
# O botão da sidebar abre confirmação; cancelar preserva a conversa.
item = next(item for item, c in window.sidebar._conversations.items() if c is first)
row_action(window.sidebar, item, 'delete')
drain()
confirm = window.get_visible_dialog()
assert confirm.get_default_response() == 'cancelar'
confirm.close()
drain()
assert any(c is first for c in controller.conversas)
# Excluir outra conversa mantém o rascunho e a seleção atual.
window.prompt.get_buffer().set_text('rascunho preservado')
row_action(window.sidebar, item, 'delete')
drain()
confirm = window.get_visible_dialog()
confirm.emit('response', 'excluir')
confirm.close()
drain()
assert not any(c is first for c in controller.conversas)
assert controller.conversa_atual is second
assert window._prompt_text() == 'rascunho preservado'
assert window.sidebar.navigation.get_selected_item() in window.sidebar._conversations
# A última exclusão cria uma conversa vazia e selecionada.
window._excluir_conversa(second)
assert len(controller.conversas) == 1
assert controller.conversa_atual is not second
assert window._prompt_text() == ''
assert window.pilha_conversa.get_visible_child_name() == 'vazio'
assert len(window.sidebar._conversations) == 1
# RAG: importação real de texto, contexto transitório, fontes e remoção.
item = window.sidebar.navigation.get_selected_item()
assert item.get_suffix() is None
assert window.estado_geracao.get_text() == ''
assert window.botao_documentos.get_icon_name() == 'mail-attachment-symbolic'
chooser = Mock()
files = Mock()
files.get_n_items.return_value = 1
files.get_item.return_value = Gio.File.new_for_path('/tmp/anexo.md')
chooser.open_multiple_finish.return_value = files
origin = controller.conversa_atual
with patch('instances.ui.window.document_file_dialog', return_value=chooser), patch.object(controller, 'adicionar_documentos') as add:
    window.botao_documentos.emit('clicked')
    assert window.get_visible_dialog() is None
    assert not window.botao_documentos.get_sensitive()
    parent, cancellable, callback = chooser.open_multiple.call_args.args
    assert parent is window
    callback(chooser, None)
    add.assert_called_once_with(['/tmp/anexo.md'], origin, origin.modelo_embeddings)
    assert window.botao_documentos.get_sensitive()
chooser = Mock()
chooser.open_multiple_finish.side_effect = GLib.Error.new_literal(Gtk.DialogError.quark(), 'cancelled', Gtk.DialogError.DISMISSED)
with patch('instances.ui.window.document_file_dialog', return_value=chooser), patch.object(controller, 'adicionar_documentos') as add:
    window.botao_documentos.emit('clicked')
    chooser.open_multiple.call_args.args[2](chooser, None)
    add.assert_not_called()
    assert window._document_picker is None
    assert window.botao_documentos.get_sensitive()
row_action(window.sidebar, item, 'documents')
drain()
rag = window.get_visible_dialog()
assert isinstance(rag, RagDialog)
assert rag.get_follows_content_size()
assert isinstance(rag.model_entry, Adw.EntryRow)
assert isinstance(rag.model_hint, Adw.ActionRow)
assert rag.model_entry.get_editable()
assert rag.model_entry.get_title() == 'Modelo de embeddings'
assert not rag.documents.get_visible()
assert rag.get_content_height() < 450
assert rag.get_content_width() == 440
rag.model_entry.set_text('modelo-manual')
rag.model_entry.set_position(4)
controller.emit('changed')
assert rag.model_entry.get_text() == 'modelo-manual'
assert rag.model_entry.get_position() == 4
rag.model_entry.set_text('')
with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / 'prazos.md'
    path.write_text('O prazo de entrega é de quinze dias.', encoding='utf-8')
    controller.adicionar_documentos([str(path)])
    assert not rag.add_button.get_sensitive()
    assert not window.lookup_action('enviar').get_enabled()
    jobs.pop(0)()
    drain()
assert rag.documents.get_first_child().get_title() == 'prazos.md'
assert rag.model_entry.get_text() == 'fake-embedding'
assert controller.conversa_atual.indice is not None
assert item.get_subtitle() == '1 documento'
assert not rag.model_entry.get_editable()
assert rag.model_entry.get_sensitive()
document_row = rag.documents.get_first_child()
controller.emit('changed')
assert rag.documents.get_first_child() is document_row
rag.close()
drain()
window.prompt.get_buffer().set_text('explique o texto')
window.executar_modelo()
jobs.pop(0)()
drain()
assert controller.client.requests[-1][0]['role'] == 'system'
assert 'quinze dias' in controller.client.requests[-1][0]['content']
answer = controller.conversa_atual.mensagens[-1]
assert 'prazos.md' in window._source_labels[id(answer)].get_text()
assert window._source_labels[id(answer)].get_visible()
row_action(window.sidebar, item, 'documents')
drain()
rag = window.get_visible_dialog()
rag._remover(controller.conversa_atual.documentos[0])
drain()
remove_confirm = window.get_visible_dialog()
assert isinstance(remove_confirm, Adw.AlertDialog)
assert controller.conversa_atual.documentos
remove_confirm.emit('response', 'remover')
remove_confirm.close()
assert controller.conversa_atual.documentos == []
assert controller.conversa_atual.indice is None
rag.close()
drain()
# O RAG de outra linha não muda a conversa atual nem seu rascunho.
original = controller.conversa_atual
window.prompt.get_buffer().set_text('rascunho original')
window.nova_conversa()
outra = controller.conversa_atual
window.prompt.get_buffer().set_text('rascunho da outra')
original_item = next(item for item, c in window.sidebar._conversations.items() if c is original)
row_action(window.sidebar, original_item, 'documents')
drain()
rag = window.get_visible_dialog()
assert rag._conversa is original
assert controller.conversa_atual is outra
assert window._prompt_text() == 'rascunho da outra'
with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / 'isolado.md'
    path.write_text('Documento exclusivo da conversa original.', encoding='utf-8')
    controller.adicionar_documentos([str(path)], original)
    jobs.pop(0)()
    drain()
assert original.indice is not None
assert outra.indice is None
assert outra.documentos == []
assert original.rascunho == 'rascunho original'
assert window._prompt_text() == 'rascunho da outra'
rag.close()
drain()
# Streaming em segundo plano não bloqueia a sidebar nem contamina a conversa aberta.
origem = controller.conversa_atual
window.prompt.get_buffer().set_text('pergunta em segundo plano')
window.executar_modelo()
job = controller._active_generation
assert window.lookup_action('nova-conversa').get_enabled()
window.nova_conversa()
rascunho = controller.conversa_atual
window.prompt.get_buffer().set_text('rascunho enquanto aguardo')
assert window.botao_ver_resposta.get_visible()
assert window.botao_parar.get_visible()
assert window._activity_timer_id
item_origem = next(item for item, c in window.sidebar._conversations.items() if c is origem)
assert item_origem.get_enabled()
assert item_origem.get_subtitle() == 'Respondendo…'
controller._fragment(job.numero, job.resposta, 'texto parcial', True)
drain()
assert window.caixa_mensagens.get_first_child() is None
assert window._prompt_text() == 'rascunho enquanto aguardo'
controller.geracao_inicio -= 2
window._activity_tick()
assert '2 s' in window.estado_geracao.get_label()
window.botao_ver_resposta.emit('clicked')
assert controller.conversa_atual is origem
assert window._labels[id(job.resposta)].get_text() == 'texto parcial'
window._selecionar(window.sidebar, rascunho)
foco = window.get_focus()
jobs.pop(0)()
drain()
assert controller.conversa_atual is rascunho
assert window._prompt_text() == 'rascunho enquanto aguardo'
assert window.get_focus() is foco
assert not window.botao_ver_resposta.get_visible()
assert window._activity_timer_id == 0
assert origem.ultima_resposta == 'resposta simulada'
# Uma janela estreita deve recolher o painel sem impor 560px de largura.
window.close()
narrow = InstancesWindow(app, OfflineController())
narrow.set_default_size(390, 600)
narrow.present()
drain()
assert narrow.divisao.get_collapsed(), (narrow.get_width(), narrow.get_height())
assert narrow.sidebar.navigation.get_mode() == Adw.SidebarMode.SIDEBAR
assert narrow.sugestoes.get_orientation() == Gtk.Orientation.VERTICAL
narrow._api()
drain()
api_narrow = narrow.get_visible_dialog()
assert isinstance(api_narrow, ApiDialog)
assert api_narrow.get_child().get_width() <= narrow.get_width()
api_narrow.close()
drain()
narrow._rag_da_conversa(narrow.sidebar, narrow.controller.conversa_atual)
drain()
rag = narrow.get_visible_dialog()
assert isinstance(rag, RagDialog)
assert rag.get_child().get_width() <= narrow.get_width()
rag.close()
drain()
narrow._buscar_conversas()
assert narrow.divisao.get_show_sidebar()
narrow.sidebar.search_entry.set_text('inexistente')
drain()
filter = narrow.sidebar.navigation.get_filter()
assert filter.get_search() == 'inexistente'
assert not filter.match(narrow.sidebar.navigation.get_item(0))
assert narrow.sidebar.empty_state.get_title() == 'Nenhum resultado'
assert narrow.sidebar.clear_search_button.get_visible()
narrow.sidebar.clear_search_button.emit('clicked')
assert filter.get_search() == ''
narrow.sidebar.search_entry.set_text('inexistente')
narrow.sidebar.search_button.set_active(False)
assert narrow.sidebar.search_entry.get_text() == ''
assert filter.get_search() == ''
assert narrow.sidebar.navigation.get_selected_item() is not None
narrow._buscar_conversas()
narrow.sidebar.search_entry.set_text('inexistente')
narrow.sidebar.search_entry.emit('stop-search')
assert not narrow.sidebar.search_button.get_active()
assert filter.get_search() == ''
narrow._buscar_conversas()
narrow.sidebar.search_entry.set_text('inexistente')
narrow.nova_conversa()
assert narrow.sidebar.search_entry.get_text() == ''
assert not narrow.sidebar.search_bar.get_search_mode()
# O título é texto literal, inclusive em tooltips que aceitam Pango markup.
conversa = narrow.controller.conversa_atual
conversa.titulo = 'Café <GTK> & Python'
narrow.sidebar.atualizar_titulos()
item = narrow.sidebar.navigation.get_selected_item()
assert item.get_title() == conversa.titulo
assert item.get_tooltip() == 'Café &lt;GTK&gt; &amp; Python'
assert not item.get_icon_name()
# Enter na busca abre o resultado correto, preservando rascunho e seleção.
conversa.rascunho = 'rascunho da busca'
narrow.nova_conversa()
narrow._buscar_conversas()
narrow.sidebar.search_entry.set_text('café')
narrow.sidebar.search_entry.emit('activate')
assert narrow.controller.conversa_atual is conversa
assert narrow.sidebar.navigation.get_selected_item() is item
assert narrow._prompt_text() == 'rascunho da busca'
assert not narrow.divisao.get_show_sidebar()
assert narrow.menu_button.get_visible()
narrow.close()

# O menu contextual usa a conversa alvo, mantendo a seleção e o rascunho.
context_controller = OfflineController()
context_window = InstancesWindow(app, context_controller)
context_window.present()
active_conversation = context_controller.conversa_atual
target_conversation = context_controller.nova_conversa()
target_conversation.titulo = 'Conversa de contexto'
context_window.sidebar.adicionar_conversa(target_conversation)
context_window._selecionar(context_window.sidebar, active_conversation)
target_item = next(item for item, c in context_window.sidebar._conversations.items() if c is target_conversation)
context_window.sidebar.navigation.emit('setup-menu', target_item)
context_window.sidebar._row_actions.lookup_action('rename').activate(GLib.Variant('s', target_conversation.identificador))
drain()
rename = context_window.get_visible_dialog()
assert rename.get_heading() == 'Renomear conversa'
rename.get_extra_child().set_text('Título completo da conversa renomeada')
rename.emit('response', 'salvar')
rename.close()
assert target_conversation.titulo == 'Título completo da conversa renomeada'
assert context_controller.conversa_atual is active_conversation
# O mesmo menu de três pontos mantém o alvo também para copiar/limpar.
from instances.conversations import Mensagem
context_window.prompt.get_buffer().set_text('rascunho ativo')
target_conversation.mensagens = [Mensagem(False, 'resposta da outra conversa')]
target_conversation.ultima_resposta = 'resposta da outra conversa'
context_window.sidebar.atualizar_titulos()
with patch.object(context_window, '_copiar_texto') as copied:
    row_action(context_window.sidebar, target_item, 'copy')
    copied.assert_called_once_with('resposta da outra conversa')
context_window.sidebar.set_activity(target_conversation)
assert target_item.get_suffix() is None
context_window.sidebar.navigation.emit('setup-menu', target_item)
assert not context_window.sidebar._row_actions.lookup_action('delete').get_enabled()
assert context_window.sidebar._row_actions.lookup_action('documents').get_enabled()
context_window.sidebar.set_activity()
row_action(context_window.sidebar, target_item, 'clear')
drain()
confirm = context_window.get_visible_dialog()
confirm.emit('response', 'limpar')
confirm.close()
drain()
assert not target_conversation.mensagens
assert context_controller.conversa_atual is active_conversation
assert context_window._prompt_text() == 'rascunho ativo'
context_window.close()

# Espaço útil na janela mínima, Markdown e foco depois de fechar um diálogo.
compact_jobs = []
compact_controller = OfflineController(client=FakeClient(), worker=compact_jobs.append)
compact_window = InstancesWindow(app, compact_controller)
compact_controller.servico_ativo = True
compact_controller.modelos = ['llama3.2:1b']
compact_controller.emit('models-changed')
compact_controller.emit('changed')
from instances.conversations import Mensagem
compact_controller.conversa_atual.mensagens = [Mensagem(False, '# Título\n\n**Texto** e [link](https://example.com)\n\n```python\nprint(1)\n```')]
compact_window._present_conversation()
compact_window.set_default_size(390, 360)
compact_window.present()
drain()
assert compact_window.get_height() <= 390
assert compact_window.scroll_conversa.get_height() >= (70 if font_scale != 1 else 100), compact_window.scroll_conversa.get_height()
print(f'Janela compacta {compact_window.get_width()}×{compact_window.get_height()}: mensagens com {compact_window.scroll_conversa.get_height()} px de altura')
assert compact_window.prompt_placeholder.get_visible()
compact_window.prompt.get_buffer().set_text('rascunho')
assert not compact_window.prompt_placeholder.get_visible()
view = next(iter(compact_window._labels.values()))
assert view.get_first_child().get_text() == 'Título'
assert compact_window.model_button.get_parent() is compact_window.composer_action.get_parent()
assert compact_window.model_button.get_next_sibling() is compact_window.botao_ditado
assert compact_window.botao_ditado.get_next_sibling() is compact_window.composer_action
assert compact_window.modelo_resumo.get_text() == 'llama3.2:1b'
def composer_positions(window):
    return tuple((widget.get_allocation().x, widget.get_width())
                 for widget in (window.model_button, window.botao_ditado, window.composer_action))
positions_before = composer_positions(compact_window)
compact_window.executar_modelo()
drain()
assert compact_window.composer_action.get_visible_child() is compact_window.botao_parar
assert composer_positions(compact_window) == positions_before
compact_jobs.pop(0)()
drain()
assert compact_window.composer_action.get_visible_child() is compact_window.botao_enviar
assert composer_positions(compact_window) == positions_before
compact_window.model_button.emit('clicked')
drain()
assert isinstance(compact_window.get_visible_dialog(), Adw.PreferencesDialog)
assert compact_window.model_dialog.get_mapped()
compact_window.model_dialog.close()
drain()
compact_window.prompt.grab_focus()
compact_window._api()
drain()
compact_window.get_visible_dialog().close()
drain()
assert compact_window.get_focus() is not None
assert compact_window.get_focus() is compact_window.prompt
compact_window.close()

# Persistência real em um diretório descartável: fecha, restaura e consulta RAG.
def wait_until(predicate):
    deadline = time.monotonic() + 6
    while not predicate() and time.monotonic() < deadline:
        drain()
    assert predicate(), 'A operação assíncrona não terminou'

with tempfile.TemporaryDirectory() as directory:
    persistent = OfflineController(persist=True, store_directory=Path(directory) / 'data',
                                   client=FakeClient(), embeddings=FakeEmbeddings())
    saved_window = InstancesWindow(app, persistent)
    saved_window.present()
    wait_until(lambda: not persistent.carregando_conversas)
    persistent.servico_ativo = True
    persistent.modelos = ['modelo']
    persistent.emit('models-changed')
    persistent.emit('changed')
    document = Path(directory) / 'referencia.txt'
    document.write_text('O prazo de entrega é 15 dias.', encoding='utf-8')
    persistent.adicionar_documentos([str(document)])
    wait_until(lambda: not persistent.indexando)
    assert not persistent.rag_error, persistent.rag_error
    saved_window.prompt.get_buffer().set_text('Qual o prazo de entrega?')
    saved_window.executar_modelo()
    wait_until(lambda: not persistent.gerando)
    identifier = persistent.conversa_atual.identificador
    saved_window.prompt.get_buffer().set_text('rascunho persistente')
    saved_window.close()
    wait_until(lambda: saved_window._closed)
    persistent._save_writer.thread.join(3)
    assert not persistent._save_writer.thread.is_alive()
    document.unlink()  # A restauração não pode depender do arquivo original.

    restored = OfflineController(persist=True, store_directory=Path(directory) / 'data',
                                 client=FakeClient(), embeddings=FakeEmbeddings())
    restored_window = InstancesWindow(app, restored)
    restored_window.present()
    wait_until(lambda: not restored.carregando_conversas)
    assert len(restored.conversas) == 1
    assert restored.conversa_atual.identificador == identifier
    assert restored_window._prompt_text() == 'rascunho persistente'
    assert restored.conversa_atual.ultima_resposta
    assert len(restored.conversa_atual.documentos) == 1
    restored.servico_ativo = True
    restored.modelos = ['modelo']
    restored.emit('models-changed')
    restored.emit('changed')
    restored_window.prompt.get_buffer().set_text('Qual o prazo de entrega?')
    restored_window.executar_modelo()
    wait_until(lambda: not restored.gerando)
    assert '15 dias' in restored.client.requests[-1][0]['content']
    with patch.object(restored._save_writer.store, 'save', side_effect=OSError('disco cheio')):
        restored_window.close()
        wait_until(lambda: restored_window.get_visible_dialog() is not None)
        failure = restored_window.get_visible_dialog()
        assert failure.get_default_response() == 'cancelar'
        assert restored_window.banner_armazenamento.get_revealed()
        assert restored_window.sidebar.storage_label.get_visible()
        failure.emit('response', 'cancelar')
        failure.close()
        assert not restored_window._closed
    restored_window.banner_armazenamento.emit('button-clicked')
    wait_until(lambda: not restored_window.banner_armazenamento.get_revealed())
    assert not restored_window.sidebar.storage_label.get_visible()
    restored_window.limpar_conversa()
    assert not restored.conversa_atual.mensagens
    assert len(restored.conversa_atual.documentos) == 1
    restored_window.close()
    wait_until(lambda: restored_window._closed)
    restored._save_writer.thread.join(3)
    assert not restored._save_writer.thread.is_alive()
    from instances.storage import LocalStore
    store = LocalStore(Path(directory) / 'data')
    final, active = store.load()
    assert len(final) == 1 and not active.mensagens and not active.historico
    assert len(active.documentos) == 1
    active.indice.fechar()
    store.close()
thinking_patch.stop()
print('Templates, rascunhos, modelos, cancelamento, diálogos e adaptação: OK')
