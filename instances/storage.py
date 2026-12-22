"""Persistência local privada; dados declarativos e um único escritor assíncrono."""

from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat
import threading
from uuid import UUID

from .config import APP_ID
from .conversations import Conversa, Mensagem
from .vector_db import VectorDatabase

MAX_RECORD = 64 * 1024 * 1024
MAX_INDEX = 256 * 1024 * 1024


def data_directory():
    configured = os.environ.get('XDG_DATA_HOME', '')
    base = Path(configured) if configured and Path(configured).is_absolute() else Path.home() / '.local/share'
    return base / APP_ID


def _private_file(directory, name):
    fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                 0o600, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError('Arquivo de armazenamento inseguro')
        os.fchmod(fd, 0o600)
        return fd
    except Exception:
        os.close(fd)
        raise


def _identifier(value):
    if not isinstance(value, str) or UUID(value).hex != value:
        raise ValueError('Identificador de conversa inválido')
    return value


def _text(value):
    if not isinstance(value, str):
        raise ValueError('Texto de conversa inválido')
    return value


def serialize(conversa, gerando=False):
    return {
        'titulo': conversa.titulo, 'modelo': conversa.modelo,
        'raciocinio': conversa.raciocinio, 'rascunho': conversa.rascunho,
        'historico': [dict(message) for message in conversa.historico],
        'mensagens': [{'usuario': m.usuario, 'texto': m.texto, 'fontes': m.fontes,
                      'erro': m.erro, 'pergunta': m.pergunta}
                      for m in conversa.mensagens],
        'ultima_resposta': conversa.ultima_resposta,
        'modelo_embeddings': conversa.modelo_embeddings,
        'em_geracao': gerando,
        'api_enabled': conversa.api_enabled, 'api_digest': conversa.api_digest,
        'api_origins': list(conversa.api_origins),
    }


def deserialize(identificador, payload):
    if len(payload.encode('utf-8')) > MAX_RECORD:
        raise ValueError('Conversa excede o limite de leitura')
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError('Conversa inválida')
    conversa = Conversa(identificador=_identifier(identificador))
    for key in ('titulo', 'rascunho', 'ultima_resposta'):
        setattr(conversa, key, _text(data[key]))
    for key in ('modelo', 'modelo_embeddings'):
        value = data[key]
        setattr(conversa, key, None if value is None else _text(value))
    think = data['raciocinio']
    if think is not None and not isinstance(think, bool) and think not in ('low', 'medium', 'high'):
        raise ValueError('Opção de raciocínio inválida')
    conversa.raciocinio = think
    from .local_api import validate_origins
    enabled, digest = data.get('api_enabled', False), data.get('api_digest', '')
    if type(enabled) is not bool or not isinstance(digest, str) or (
            digest and (len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest))):
        raise ValueError('Configuração de API inválida')
    if enabled and not digest:
        raise ValueError('API sem chave de acesso')
    conversa.api_enabled, conversa.api_digest = enabled, digest
    conversa.api_origins = validate_origins(data.get('api_origins', []))
    if not isinstance(data['historico'], list) or not isinstance(data['mensagens'], list):
        raise ValueError('Mensagens inválidas')
    for message in data['historico']:
        if not isinstance(message, dict) or message.get('role') not in ('user', 'assistant'):
            raise ValueError('Histórico inválido')
        conversa.historico.append({'role': message['role'], 'content': _text(message['content'])})
    for message in data['mensagens']:
        if not isinstance(message, dict) or type(message.get('usuario')) is not bool:
            raise ValueError('Mensagem inválida')
        if type(message.get('erro', False)) is not bool:
            raise ValueError('Estado de mensagem inválido')
        conversa.mensagens.append(Mensagem(message['usuario'], _text(message['texto']), _text(message['fontes']),
                                           message.get('erro', False), _text(message.get('pergunta', ''))))
    if data.get('em_geracao') and conversa.mensagens and not conversa.mensagens[-1].usuario:
        message = conversa.mensagens[-1]
        prefix = message.texto + '\n\n' if message.texto != 'Gerando resposta…' else ''
        message.texto = prefix + 'Geração interrompida ao encerrar o aplicativo.'
    return conversa


class LocalStore:
    def __init__(self, directory=None):
        self.directory = Path(directory) if directory is not None else data_directory()
        self._directory_fd = None
        self._lock_fd = None
        self._indices = {}
        self._records = {}
        self._active = None
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._directory_fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            info = os.fstat(self._directory_fd)
            if info.st_uid != os.getuid():
                raise ValueError('Diretório de armazenamento pertence a outro usuário')
            os.fchmod(self._directory_fd, 0o700)
            self._lock_fd = _private_file(self._directory_fd, 'session.lock')
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fd = _private_file(self._directory_fd, 'conversations.sqlite3')
            os.close(fd)
            self.path = self.directory / 'conversations.sqlite3'
            # Não segue arquivos auxiliares eventualmente plantados no diretório.
            for suffix in ('-journal', '-wal', '-shm'):
                name = self.path.name + suffix
                if os.path.lexists(self.directory / name):
                    fd = _private_file(self._directory_fd, name)
                    os.close(fd)
            with closing(self._connect()) as db, db:
                version = db.execute('PRAGMA user_version').fetchone()[0]
                if version not in (0, 1):
                    raise ValueError('Versão de armazenamento não suportada')
                if version == 0:
                    if db.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone():
                        raise ValueError('Formato de armazenamento desconhecido')
                    db.executescript('''
                        CREATE TABLE conversations (id TEXT PRIMARY KEY, position INTEGER NOT NULL, payload TEXT NOT NULL);
                        CREATE TABLE rag (id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
                                          model TEXT NOT NULL, data BLOB NOT NULL);
                        CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                        PRAGMA user_version = 1;
                    ''')
                objects = db.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
                if set(objects) != {('table', 'conversations'), ('table', 'rag'), ('table', 'state')}:
                    raise ValueError('Estrutura de armazenamento inválida')
        except Exception:
            self.close()
            raise

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=2)
        try:
            db.execute('PRAGMA trusted_schema = OFF')
            db.execute('PRAGMA foreign_keys = ON')
            db.execute('PRAGMA secure_delete = ON')
            db.execute('PRAGMA journal_mode = DELETE')
            db.execute('PRAGMA synchronous = FULL')
            db.execute('PRAGMA temp_store = MEMORY')
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_INDEX + MAX_RECORD)
            return db
        except Exception:
            db.close()
            raise

    def load(self):
        conversas = []
        try:
            with closing(self._connect()) as db:
                if db.execute('PRAGMA quick_check').fetchone() != ('ok',):
                    raise ValueError('Armazenamento local danificado')
                if db.execute('PRAGMA foreign_key_check').fetchone():
                    raise ValueError('Referências de armazenamento inválidas')
                for identifier, payload in db.execute('SELECT id, payload FROM conversations ORDER BY position'):
                    conversa = deserialize(identifier, payload)
                    conversas.append(conversa)
                    row = db.execute('SELECT model, length(data) FROM rag WHERE id = ?', (identifier,)).fetchone()
                    if row:
                        model, length = row
                        if length > MAX_INDEX:
                            raise ValueError('Índice excede o limite de leitura')
                        data = db.execute('SELECT data FROM rag WHERE id = ?', (identifier,)).fetchone()[0]
                        conversa.indice = VectorDatabase.restaurar(model, data)
                        conversa.documentos = conversa.indice.resumo_documentos()
                        conversa.modelo_embeddings = model
                        self._indices[identifier] = (conversa.indice, conversa.indice.revisao)
                row = db.execute("SELECT value FROM state WHERE key = 'active'").fetchone()
                active = next((c for c in conversas if row and c.identificador == row[0]), None)
            return conversas, active or next(iter(conversas), None)
        except Exception:
            for conversa in conversas:
                if conversa.indice:
                    conversa.indice.fechar()
            raise

    def save(self, snapshot):
        records, active = snapshot
        new_indices = {}
        new_records = {}
        with closing(self._connect()) as db, db:
            identifiers = {identifier for identifier, _, _ in records}
            for (identifier,) in db.execute('SELECT id FROM conversations').fetchall():
                if identifier not in identifiers:
                    db.execute('DELETE FROM conversations WHERE id = ?', (identifier,))
            for position, (identifier, data, index) in enumerate(records):
                previous = self._records.get(identifier)
                if previous is None or previous[1] != data:
                    payload = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
                    if len(payload.encode('utf-8')) > MAX_RECORD:
                        raise ValueError('Conversa excede o limite de salvamento')
                    db.execute('INSERT INTO conversations VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET position=excluded.position, payload=excluded.payload',
                               (identifier, position, payload))
                elif previous[0] != position:
                    db.execute('UPDATE conversations SET position = ? WHERE id = ?', (position, identifier))
                new_records[identifier] = (position, data)
                if index is None:
                    if identifier in self._indices or previous is None:
                        db.execute('DELETE FROM rag WHERE id = ?', (identifier,))
                else:
                    # A revisão muda sob o mesmo lock que protege a serialização.
                    with index._lock:
                        token = (index, index.revisao)
                        if self._indices.get(identifier) != token:
                            blob = index.serializar()
                            if len(blob) > MAX_INDEX:
                                raise ValueError('Índice excede o limite de salvamento')
                            db.execute('INSERT INTO rag VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET model=excluded.model, data=excluded.data',
                                       (identifier, index.modelo, blob))
                    new_indices[identifier] = token
            if active != self._active:
                db.execute("INSERT INTO state VALUES ('active', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (active or '',))
        self._indices = new_indices
        self._records = new_records
        self._active = active

    def close(self):
        for name in ('_lock_fd', '_directory_fd'):
            fd = getattr(self, name, None)
            if fd is not None:
                os.close(fd)
                setattr(self, name, None)
        self._indices.clear()
        self._records.clear()


def snapshot(conversas, ativa, gerando=None):
    records = []
    try:
        for conversa in conversas:
            data = serialize(conversa, conversa is gerando)
            index = conversa.indice.reter() if conversa.indice else None
            records.append((conversa.identificador, data, index))
        return records, ativa.identificador if ativa else None
    except Exception:
        release((records, None))
        raise


def release(state):
    for _, _, index in state[0]:
        if index:
            index.liberar()


class SaveWorker:
    """Uma fila de tamanho um: alterações novas substituem snapshots pendentes."""

    def __init__(self, store, completed):
        self.store = store
        self.completed = completed
        self._condition = threading.Condition()
        self._pending = None
        self._callbacks = []
        self._closing = False
        self.thread = threading.Thread(target=self._run, name='instances-save', daemon=False)
        self.thread.start()

    def submit(self, state, callback=None):
        with self._condition:
            if self._closing:
                release(state)
                raise RuntimeError('Armazenamento encerrando')
            old = self._pending
            self._pending = state
            if callback:
                self._callbacks.append(callback)
            self._condition.notify()
        if old:
            release(old)

    def _run(self):
        try:
            while True:
                with self._condition:
                    self._condition.wait_for(lambda: self._pending is not None or self._closing)
                    if self._pending is None:
                        break
                    state, callbacks = self._pending, self._callbacks
                    self._pending, self._callbacks = None, []
                error = None
                try:
                    self.store.save(state)
                except Exception:
                    # Nunca registra conteúdo, caminhos de anexos ou mensagens.
                    error = 'Não foi possível salvar os dados neste computador.'
                finally:
                    try:
                        release(state)
                    except Exception:
                        error = 'Não foi possível salvar os dados neste computador.'
                self.completed(error, callbacks)
        finally:
            self.store.close()

    def close(self):
        with self._condition:
            self._closing = True
            self._condition.notify()
