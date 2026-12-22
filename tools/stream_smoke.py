"""Verifica streaming em segundo plano e responsividade do GLib com Ollama local."""

import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gi.repository import GLib

from instances.controller import InstancesController


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', default='qwen3:4b-q4_K_M')
    args = parser.parse_args()
    controller = InstancesController()
    controller.servico_ativo = True
    controller.modelos = [args.model]
    origem = controller.nova_conversa(args.model)
    origem.raciocinio = False
    updates = []
    controller.connect('message-updated', lambda *_: updates.append(time.monotonic()))
    ticks = []
    timer = GLib.timeout_add(20, lambda: ticks.append(time.monotonic()) is None)
    inicio = time.monotonic()
    try:
        controller.gerar('Liste os números de 1 a 20 separados por vírgulas.', args.model)
        outra = controller.nova_conversa(args.model)
        outra.rascunho = 'Rascunho preservado durante a resposta.'
        context = GLib.MainContext.default()
        while controller.gerando and time.monotonic() - inicio < 120:
            while context.pending():
                context.iteration(False)
            time.sleep(0.005)
        assert not controller.gerando, 'A geração excedeu 120 segundos.'
        assert origem.ultima_resposta, origem.mensagens[-1].texto
        assert controller.conversa_atual is outra
        assert not outra.mensagens
        assert outra.rascunho == 'Rascunho preservado durante a resposta.'
        assert ticks, 'O loop GLib não processou o timer durante a geração.'
        gaps = [b - a for a, b in zip(ticks, ticks[1:])]
        print(f'OK: resposta na origem; rascunho preservado; {len(updates)} atualizações; '
              f'{len(ticks)} ciclos; maior intervalo {max(gaps, default=0):.3f}s; '
              f'total {time.monotonic() - inicio:.1f}s.', flush=True)
    finally:
        GLib.source_remove(timer)
        controller.fechar()


if __name__ == '__main__':
    main()
