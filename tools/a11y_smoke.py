"""Valida Orca/AT-SPI em sessão D-Bus isolada, sem áudio nem dados do usuário."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Atspi', '2.0')
from gi.repository import Atspi, Gio, GLib, Gtk

if os.environ.get('INSTANCES_A11Y_TEST') != '1' or os.environ.get('GDK_BACKEND') == 'broadway':
    print('Teste ignorado: requer sessão D-Bus isolada, diretórios XDG descartáveis e backend Wayland/X11.')
    raise SystemExit(77)

if '--inspect' in sys.argv:
    from orca.ax_object import AXObject
    Atspi.init()
    root = Atspi.get_desktop(0)
    pid = int(sys.argv[-1])
    target = next((root.get_child_at_index(i) for i in range(root.get_child_count())
                   if root.get_child_at_index(i).get_process_id() == pid), None)
    assert target is not None, 'Aplicativo não registrado no AT-SPI'
    names, todo, count = set(), [target], 0
    while todo and count < 2000:
        node = todo.pop()
        names.add(AXObject.get_name(node))
        todo.extend(node.get_child_at_index(i) for i in range(node.get_child_count()))
        count += 1
    print(json.dumps(sorted(names), ensure_ascii=False))
    raise SystemExit(0)

from instances.application import InstancesApplication
from instances.controller import InstancesController
from instances.ui.window import InstancesWindow


def pump_until(predicate, seconds=15):
    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(.005)
    assert predicate(), 'Timeout na verificação de acessibilidade'


class Offline(InstancesController):
    def verificar(self):
        pass


# O runner precisa fornecer uma sessão D-Bus e diretórios XDG descartáveis.
runtime = Path(os.environ['XDG_CACHE_HOME']).parent / 'runtime'
runtime.mkdir(mode=0o700, exist_ok=True)
environment = dict(os.environ, XDG_RUNTIME_DIR=str(runtime))
launcher = subprocess.Popen(['/usr/libexec/at-spi-bus-launcher'],
                            env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
registry = None
window = None
try:
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        reply = bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                              'org.freedesktop.DBus', 'NameHasOwner', GLib.Variant('(s)', ('org.a11y.Bus',)),
                              None, Gio.DBusCallFlags.NONE, 2000, None)
        if reply.unpack()[0]:
            break
        if launcher.poll() is not None:
            raise RuntimeError('Não foi possível iniciar o barramento AT-SPI isolado: ' + launcher.stderr.read())
        time.sleep(.05)
    address = bus.call_sync('org.a11y.Bus', '/org/a11y/bus', 'org.a11y.Bus', 'GetAddress',
                            None, None, Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]
    os.environ['AT_SPI_BUS_ADDRESS'] = address
    environment['AT_SPI_BUS_ADDRESS'] = address
    registry = subprocess.Popen(['/usr/libexec/at-spi2-registryd'], env=environment,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    GLib.set_prgname('instances')
    GLib.set_application_name('Instances')
    Gtk.init()
    app = InstancesApplication()
    app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    window = InstancesWindow(app, Offline())
    window.present()
    window.prompt.grab_focus()
    ready = []
    GLib.timeout_add(400, lambda: ready.append(True) and False)
    pump_until(lambda: bool(ready))
    process = subprocess.Popen([sys.executable, __file__, '--inspect', str(os.getpid())],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    pump_until(lambda: process.poll() is not None)
    output, error = process.communicate(timeout=2)
    assert process.returncode == 0, error
    names = set(json.loads(output))
    expected = {'Mensagem', 'Nova conversa', 'Buscar conversas', 'Modelo e raciocínio', 'Menu principal', 'Enviar mensagem'}
    assert expected <= names, sorted(expected - names)
    from instances.conversations import Mensagem
    response = Mensagem(False, 'Resposta acessível de teste')
    window.controller.conversa_atual.mensagens.append(response)
    window._present_conversation()
    window.controller.emit('message-updated', response)
    process = subprocess.Popen(['orca', '--list-apps'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    pump_until(lambda: process.poll() is not None)
    output, error = process.communicate(timeout=2)
    assert process.returncode == 0, error
    assert 'instances' in output.casefold() or 'instâncias' in output.casefold(), output
    assert window.get_focus() is not None
    print('OK: Orca reconhece o aplicativo; árvore AT-SPI expõe nomes dos controles e foco de teclado.')
finally:
    if window:
        window.close()
    for process in (registry, launcher):
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
