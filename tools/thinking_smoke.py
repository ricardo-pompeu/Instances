"""Verifica think=false no Ollama real, usando somente uma pergunta fictícia."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests

from instances.config import OLLAMA_URL
from instances.ollama import erro_da_resposta, valores_raciocinio


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', default='qwen3:4b-q4_K_M')
    args = parser.parse_args()
    show = requests.post(f'{OLLAMA_URL}/api/show', json={'model': args.model}, timeout=10)
    if not show.ok:
        raise RuntimeError(erro_da_resposta(show))
    controls = valores_raciocinio(show.json(), args.model)
    assert False in controls, f'O modelo não oferece desativação de raciocínio: {controls}'
    print(f'Modelo: {args.model}; controles: {controls}', flush=True)
    response = requests.post(f'{OLLAMA_URL}/api/chat', json={
        'model': args.model,
        'messages': [{'role': 'user', 'content': 'Quanto é 2 + 2? Responda apenas o número.'}],
        'think': False, 'stream': False, 'options': {'num_predict': 32},
    }, timeout=(10, 120))
    if not response.ok:
        raise RuntimeError(erro_da_resposta(response))
    message = response.json()['message']
    assert not message.get('thinking'), 'O servidor produziu thinking com think=false.'
    assert message.get('content', '').strip(), 'O servidor não retornou a resposta final.'
    print('OK: think=false produziu resposta final sem thinking:', message['content'].strip(), flush=True)


if __name__ == '__main__':
    main()
