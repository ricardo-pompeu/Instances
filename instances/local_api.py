"""APIs autenticadas e somente loopback; nenhuma publicação na rede local."""

import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import threading
from urllib.parse import urlsplit

from .ollama import OllamaClient
from .rag import contexto_rag, pedido_geral

PORT = 8787
MAX_BODY = 65536
MAX_OUTPUT = 8 * 1024 * 1024
ROUTE = re.compile(r'/v1/conversations/([a-f0-9]{32})/chat\Z')


class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def digest_key(key):
    return hashlib.sha256(key.encode('utf-8')).hexdigest()


def new_key():
    return 'inst_' + secrets.token_urlsafe(32)


def validate_origins(origins):
    if not isinstance(origins, list) or len(origins) > 20:
        raise ValueError('Use no máximo 20 origens de sites.')
    result = []
    for origin in origins:
        if not isinstance(origin, str) or len(origin) > 2048:
            raise ValueError('Origem inválida.')
        parsed = urlsplit(origin)
        try:
            port = parsed.port
        except ValueError:
            raise ValueError('Porta da origem inválida.') from None
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.path or '?' in origin or '#' in origin
                or any(c.isspace() or ord(c) < 33 or ord(c) == 127 for c in origin) or not origin.isascii()
                or '*' in origin or not parsed.netloc or (port is not None and not 1 <= port <= 65535)):
            raise ValueError('Informe apenas a origem completa, como http://localhost:3000, sem caminho ou barra final.')
        if origin not in result:
            result.append(origin)
    return result


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True

    def __init__(self, manager, port):
        self.manager = manager
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(('127.0.0.1', port), _Handler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        pass  # Não registra conteúdo de requisições, chaves ou caminhos.


class _Handler(BaseHTTPRequestHandler):
    server_version = 'Instances'
    sys_version = ''

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, *_args):
        pass

    def _reply(self, status, body):
        raw = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Connection', 'close')
        origin = getattr(self, '_origin', None)
        if origin:
            self.send_header('Access-Control-Allow-Origin', origin)
            self.send_header('Vary', 'Origin')
        if status == 401:
            self.send_header('WWW-Authenticate', 'Bearer')
        self.end_headers()
        self.wfile.write(raw)

    def _route(self):
        port = self.server.server_port
        if len(self.headers.get_all('Host', [])) != 1 or self.headers.get('Host') not in (f'127.0.0.1:{port}', f'localhost:{port}'):
            raise APIError(403, 'Host não permitido.')
        match = ROUTE.fullmatch(self.path)
        if not match:
            raise APIError(404, 'Endpoint não encontrado.')
        identifier = match.group(1)
        origin = self.headers.get('Origin')
        if origin:
            allowed = self.server.manager.on_main(lambda: self.server.manager.origin_allowed(identifier, origin))
            if not allowed:
                raise APIError(403, 'Origem de site não permitida.')
            self._origin = origin
        return identifier

    def do_OPTIONS(self):
        try:
            self._route()
            if self.headers.get('Access-Control-Request-Method') != 'POST':
                raise APIError(405, 'Use POST.')
            headers = {h.strip().lower() for h in self.headers.get('Access-Control-Request-Headers', '').split(',') if h.strip()}
            if not headers <= {'authorization', 'content-type'}:
                raise APIError(403, 'Cabeçalhos não permitidos.')
            self.send_response(204)
            if getattr(self, '_origin', None):
                self.send_header('Access-Control-Allow-Origin', self._origin)
                self.send_header('Vary', 'Origin')
            self.send_header('Access-Control-Allow-Methods', 'POST')
            self.send_header('Access-Control-Allow-Headers', 'Authorization, Content-Type')
            self.send_header('Content-Length', '0')
            self.end_headers()
        except APIError as exc:
            self._reply(exc.status, {'error': str(exc)})

    def do_GET(self):
        self._reply(405, {'error': 'Use POST no endpoint da conversa.'})

    def do_POST(self):
        job = None
        try:
            identifier = self._route()
            auth = self.headers.get('Authorization', '')
            if len(self.headers.get_all('Authorization', [])) != 1 or not auth.startswith('Bearer ') or len(auth) > 256:
                raise APIError(401, 'Chave de acesso inválida ou API desativada.')
            if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
                raise APIError(400, 'Informe Content-Length uma única vez.')
            try:
                length = int(self.headers['Content-Length'])
            except ValueError:
                raise APIError(400, 'Content-Length inválido.') from None
            if not 0 < length <= MAX_BODY:
                raise APIError(413, 'Requisição excede o limite de 64 KiB.')
            if self.headers.get_content_type() != 'application/json':
                raise APIError(415, 'Use application/json.')
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise APIError(400, 'Corpo incompleto.')
            try:
                data = json.loads(raw)
            except (ValueError, UnicodeError, RecursionError):
                raise APIError(400, 'JSON inválido.') from None
            if not isinstance(data, dict) or set(data) != {'message'} or not isinstance(data['message'], str) or not data['message'].strip() or len(data['message']) > 16000:
                raise APIError(400, 'Envie somente {"message": "sua pergunta"}, com até 16 mil caracteres.')
            manager = self.server.manager
            job = manager.on_main(lambda: manager.acquire(identifier, auth[7:], getattr(self, '_origin', None)))
            result = manager.generate(job, data['message'].strip())
            manager.on_main(lambda: manager.check_valid(job))
            self._reply(200, result)
        except APIError as exc:
            self._reply(exc.status, {'error': str(exc)})
        except (BrokenPipeError, ConnectionError, TimeoutError):
            pass
        except Exception:
            self._reply(502, {'error': 'Não foi possível gerar a resposta no Ollama.'})
        finally:
            if job:
                if job['index']:
                    job['index'].liberar()
                job['done'].set()
                self.server.manager.dispatch(lambda: self.server.manager.finished(job))


class ConversationAPI:
    def __init__(self, controller, port=PORT, client_factory=OllamaClient):
        self.controller = controller
        self.port = port
        self.client_factory = client_factory
        self.server = None
        self.active = None
        self.retired = []

    def dispatch(self, callback):
        def run():
            callback()
            return False
        self.controller._dispatch(run)

    def on_main(self, callback):
        done, lock = threading.Event(), threading.Lock()
        state = {'expired': False}
        def run():
            with lock:
                if state['expired']:
                    return
                try:
                    state['result'] = callback()
                except Exception as exc:
                    state['error'] = exc
                done.set()
        self.dispatch(run)
        if not done.wait(5):
            with lock:
                if not done.is_set():
                    state['expired'] = True
                    raise APIError(503, 'O aplicativo não está disponível.')
        if 'error' in state:
            raise state['error']
        return state.get('result')

    def start(self):
        if self.server:
            return
        try:
            self.server = _Server(self, self.port)
        except OSError:
            raise ValueError(f'Não foi possível abrir a API local na porta {self.port}. Verifique se ela está em uso.') from None
        self.port = self.server.server_port
        server = self.server
        threading.Thread(target=lambda: server.serve_forever(poll_interval=.1), daemon=True,
                         name='instances-api').start()

    def url(self, conversa):
        return f'http://127.0.0.1:{self.port}/v1/conversations/{conversa.identificador}/chat'

    def conversation(self, identifier):
        return next((c for c in self.controller.conversas if c.identificador == identifier), None)

    def origin_allowed(self, identifier, origin):
        conversa = self.conversation(identifier)
        return bool(conversa and conversa.api_enabled and origin in conversa.api_origins)

    def acquire(self, identifier, key, origin=None):
        c = self.controller
        conversa = self.conversation(identifier)
        if c._closed or not conversa or not conversa.api_enabled or not hmac.compare_digest(conversa.api_digest, digest_key(key)):
            raise APIError(401, 'Chave de acesso inválida ou API desativada.')
        if origin and origin not in conversa.api_origins:
            raise APIError(403, 'Origem de site não permitida.')
        if self.active or c.gerando or c.aguardando_encerramento or c.conversa_ocupada(conversa):
            raise APIError(429, 'Há uma operação em andamento. Tente novamente depois.')
        if not c.servico_ativo or c.carregando_modelos or conversa.modelo not in c.modelos:
            raise APIError(503, 'O modelo desta conversa não está disponível.')
        client = self.client_factory()
        client.iniciar()
        job = {'conversation': conversa, 'digest': conversa.api_digest, 'model': conversa.modelo,
               'think': conversa.raciocinio, 'messages': [dict(m) for m in conversa.historico],
               'index': conversa.indice.reter() if conversa.indice else None, 'client': client,
               'done': threading.Event(), 'origin': origin}
        self.active = job
        c.conversa_api = conversa
        c._notify()
        return job

    def check_valid(self, job):
        conversa = job['conversation']
        if (self.controller._closed or not any(c is conversa for c in self.controller.conversas)
                or not conversa.api_enabled or conversa.api_digest != job['digest']
                or (job['origin'] and job['origin'] not in conversa.api_origins)
                or job['client'].cancelar.is_set()):
            raise APIError(401, 'A chave foi revogada ou a API foi desativada.')

    def generate(self, job, message):
        if job['client'].cancelar.is_set():
            raise APIError(401, 'Solicitação cancelada.')
        messages = job['messages'] + [{'role': 'user', 'content': message}]
        sources = ''
        index = job['index']
        if index:
            semantic = None
            if not pedido_geral(message):
                vector = self.controller.embeddings.embed(index.modelo, [message], consulta=True)[0]
                if job['client'].cancelar.is_set():
                    raise APIError(401, 'Solicitação cancelada.')
                semantic = index.buscar(vector)
            context, sources = contexto_rag(index.documentos(), message, semanticos=semantic)
            messages.insert(0, {'role': 'system', 'content': context})
        parts, size = [], 0
        for part in job['client'].iterar_resposta(job['model'], messages, think=job['think']):
            if job['client'].cancelar.is_set():
                raise APIError(401, 'Solicitação cancelada.')
            size += len(part.encode('utf-8'))
            if size > MAX_OUTPUT:
                job['client'].parar(lambda cb: threading.Thread(target=cb, daemon=True).start())
                raise APIError(502, 'A resposta excedeu o limite de 8 MiB.')
            parts.append(part)
        if job['client'].cancelar.is_set():
            raise APIError(401, 'Solicitação cancelada.')
        if not parts:
            raise APIError(502, 'O modelo terminou sem retornar texto.')
        return {'conversation_id': job['conversation'].identificador, 'model': job['model'],
                'response': ''.join(parts), 'sources': sources}

    def finished(self, job):
        job['done'].set()
        if job in self.retired:
            self.retired.remove(job)
        if self.active is job:
            self.active = None
            self.controller.conversa_api = None
        if not self.controller._closed:
            self.controller._notify()

    def cancel(self, conversa=None):
        if self.active and (conversa is None or self.active['conversation'] is conversa):
            job, self.active = self.active, None
            job['client'].parar(lambda cb: threading.Thread(target=cb, daemon=True).start())
            if not job['done'].is_set():
                self.retired.append(job)
            self.controller.conversa_api = None
            if not self.controller._closed:
                self.controller._notify()

    def close(self):
        self.cancel()
        server, self.server = self.server, None
        if server:
            def stop():
                server.shutdown()
                server.server_close()
            threading.Thread(target=stop, daemon=True).start()
