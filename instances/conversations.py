"""Estado das conversas, com identificadores locais independentes dos títulos."""

from dataclasses import dataclass, field
from gettext import gettext as _
from uuid import uuid4

from .rag import Documento
from .vector_db import VectorDatabase


@dataclass
class Mensagem:
    usuario: bool
    texto: str
    fontes: str = ""
    erro: bool = False
    pergunta: str = ""

    def texto_com_fontes(self) -> str:
        return self.texto + ('\n\n' + self.fontes if self.fontes else '')


@dataclass
class Conversa:
    identificador: str = field(default_factory=lambda: uuid4().hex, compare=False)
    titulo: str = field(default_factory=lambda: _("Nova conversa"))
    historico: list[dict[str, str]] = field(default_factory=list)
    mensagens: list[Mensagem] = field(default_factory=list)
    ultima_resposta: str = ""
    modelo: str | None = None
    raciocinio: bool | str | None = None
    rascunho: str = ""
    documentos: list[Documento] = field(default_factory=list)
    indice: VectorDatabase | None = field(default=None, compare=False, repr=False)
    modelo_embeddings: str | None = None
    api_enabled: bool = False
    api_digest: str = field(default='', repr=False)
    api_origins: list[str] = field(default_factory=list)

    def nomear_pela_primeira_mensagem(self, texto: str) -> None:
        if self.titulo != _("Nova conversa"):
            return
        primeira_linha = texto.splitlines()[0]
        self.titulo = primeira_linha[:500]

    def limpar(self) -> None:
        self.titulo = _("Nova conversa")
        self.historico.clear()
        self.mensagens.clear()
        self.ultima_resposta = ""
        self.rascunho = ""
