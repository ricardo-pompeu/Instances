"""Testa a API HTTP com um modelo Ollama local já instalado, sem dados do usuário."""

import argparse
import http.client
import json
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests
from gi.repository import GLib

from instances.config import OLLAMA_URL
from instances.controller import InstancesController


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', default='qwen3:4b-q4_K_M')
    args = parser.parse_args()
    if 'cloud' in args.model.casefold():
        raise ValueError('Este teste aceita somente um modelo local.')
    with requests.Session() as session:
        session.trust_env = False
        response = session.get(f'{OLLAMA_URL}/api/tags', timeout=5)
        response.raise_for_status()
        modelos = [item['name'] for item in response.json()['models']]
    if args.model not in modelos:
        print('Teste ignorado: modelo local não instalado. Nenhum download foi iniciado.')
        return 77
    controller = InstancesController(api_port=0)
    try:
        controller.servico_ativo = True
        controller.modelos = modelos
        conversa = controller.nova_conversa(args.model)
        conversa.raciocinio = False
        key = controller.configurar_api(conversa, True, [])
        result, errors = [], []
        def request():
            connection = http.client.HTTPConnection('127.0.0.1', controller.api.port, timeout=90)
            try:
                connection.request('POST', f'/v1/conversations/{conversa.identificador}/chat',
                                   body=json.dumps({'message': 'Quanto é 2 + 2? Responda brevemente.'}),
                                   headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
                reply = connection.getresponse()
                result.append((reply.status, json.loads(reply.read())))
            except Exception as exc:
                errors.append(type(exc).__name__)
            finally:
                connection.close()
        thread = threading.Thread(target=request, daemon=True)
        thread.start()
        context = GLib.MainContext.default()
        deadline = time.monotonic() + 95
        while thread.is_alive() and time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            time.sleep(.005)
        while context.pending():
            context.iteration(False)
        assert not errors and result and result[0][0] == 200, 'A API não retornou uma resposta válida.'
        assert result[0][1]['response'].strip()
        assert not conversa.historico and not conversa.mensagens
        assert controller.conversa_api is None
        print('OK: resposta HTTP autenticada com modelo local; conversa e histórico preservados.')
        return 0
    finally:
        controller.fechar()


if __name__ == '__main__':
    raise SystemExit(main())
