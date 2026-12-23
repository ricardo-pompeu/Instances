<p align="center">
  <img src="data/icons/hicolor/scalable/apps/io.github.ricardo_pompeu.Instances.svg" width="112" alt="">
</p>

<h1 align="center">Instances</h1>
<p align="center">Converse com modelos do Ollama no GNOME.</p>

Escolha um modelo, envie uma mensagem e acompanhe a resposta enquanto ela é gerada. Você também pode consultar documentos e ditar mensagens. O Instances guarda conversas e documentos no computador. A interface está em português.

![Janela principal do Instances, com a lista de conversas e o campo de mensagem](screenshots/instances-conversa.png)

## Instalação

Para Linux x86_64, baixe o pacote `.flatpak` nas [releases do Instances](https://github.com/ricardo-pompeu/Instances/releases/latest). O [PR de submissão ao FlatPark](https://github.com/flatpark/flatpark/pull/2371) foi integrado. A disponibilidade no catálogo ainda não foi confirmada.

Instale e inicie o [Ollama](https://ollama.com/download/linux) separadamente no mesmo computador. Se o serviço estiver indisponível, use **Configurar Ollama** no aplicativo para abrir o guia oficial e tentar reconectar.

## O que você pode fazer

- **Converse com modelos do Ollama.** Escolha o modelo na própria conversa e interrompa a geração quando quiser.
- **Consulte seus documentos.** Anexe PDF com texto, TXT ou Markdown para incluir trechos relevantes nas respostas.
- **Dite mensagens.** Use o microfone para preencher o campo de mensagem com [transcrição local pelo Whisper](docs/DITADO.md).
- **Integre outros aplicativos.** Ative a [API local](docs/API-LOCAL.md) para uma conversa específica.
- **Retome suas conversas.** O histórico é salvo no próprio computador. Veja os detalhes de [privacidade e armazenamento](docs/PRIVACIDADE.md).

## Desenvolvimento

O Instances usa Python, GTK 4 e libadwaita. O [guia técnico](docs/GUIA-TECNICO.md) cobre execução, compilação, testes e atalhos. O [guia do FlatPark](docs/FLATPARK.md) descreve o empacotamento. Para relatar um problema, [abra uma issue](https://github.com/ricardo-pompeu/Instances/issues).

O código e o ícone de marca são distribuídos sob a [GPL-3.0-only](LICENSE). Consulte também os [créditos dos ícones](data/icons/README.md).
