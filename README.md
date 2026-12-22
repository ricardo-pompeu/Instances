# Instances — Instâncias

Aplicativo GNOME para conversar com modelos locais do Ollama, feito com
Python, GTK 4 e libadwaita.

![](screenshots/main.png)

## Executar

```bash
python3 -m instances
```

Também é possível usar `python3 main.py`. Execute a partir desta pasta.
O aplicativo usa o Ollama em `http://127.0.0.1:11434`.

Requisitos: Python >= 3.10, GTK >= 4.22, **libadwaita >= 1.9**, PyGObject
com os typelibs GTK/Adw e Requests >= 2.28, < 3. O porte usa `AdwSidebar`,
disponível desde libadwaita 1.9; não exige a versão alpha da biblioteca de referência.

No Fedora:

```bash
sudo dnf install python3-gobject python3-requests gtk4 libadwaita \
    meson ninja-build glib2-devel gettext
```

O Ollama é instalado separadamente. Quando a API não está disponível,
o Instances preserva a tentativa de iniciar `ollama.service` do projeto original.
Essa operação ocorre fora da thread da interface e pode solicitar autorização
gráfica do sistema. Com a API já disponível, não executa `systemctl`.

## Funcionalidades

- Conversas independentes, com título automático e rascunho por conversa.
- Sidebar nativa com busca e adaptação para janelas estreitas.
- Exclusão de conversas pela sidebar, com confirmação.
- RAG por conversa com documentos PDF, TXT e Markdown.
- Seleção e atualização dos modelos instalados.
- Controle de raciocínio (thinking) por conversa, conforme o suporte do modelo.
- Download de modelos pelo nome, com barra de progresso.
- Respostas em streaming, interrupção e continuação da conversa.
- Cópia de cada resposta e da última resposta concluída.
- Tela inicial com sugestões, diálogos de confirmação, Sobre e atalhos.
- Feedback de conexão com banner, indicadores de atividade e toasts.
- Cores, controles e métricas fornecidos pela libadwaita.

**Conversas, rascunhos, documentos indexados e embeddings são salvos localmente**
e restaurados ao reabrir o aplicativo, inclusive a conversa selecionada, o modelo
e a opção de raciocínio. Uma geração interrompida conserva a pergunta no
histórico; a resposta parcial é exibida, mas não é enviada ao modelo como
resposta concluída. Download e inferência são operações do servidor Ollama.
Não há cancelamento de download nesta versão.

Os dados ficam em `$XDG_DATA_HOME/com.example.Instances/conversations.sqlite3`
(por padrão, `~/.local/share/com.example.Instances/`), em uma pasta privada do
usuário. O salvamento ocorre em segundo plano; o aplicativo aguarda a gravação
final antes de fechar. Falhas aparecem em um aviso persistente, e sair sem salvar
exige uma escolha explícita. Não há sincronização automática de conversas.
Veja [privacidade e armazenamento](docs/PRIVACIDADE.md) para os limites de proteção.

## Ditado local (fala para texto)

Clique no **microfone**, ao lado dos controles de modelo e envio, para começar a
gravar imediatamente. O texto aparece no rascunho por trechos enquanto você fala,
com uma pequena latência de processamento. Use a seta à direita para encerrar e
concluir o último trecho; o × à esquerda da seta cancela. Revise antes de enviar. O estado e o tempo aparecem
no próprio campo de mensagem. **Interromper** ou **Ctrl+.** cancela o ditado.
Trocar de conversa também cancela a gravação em andamento. Cancelar mantém o
texto que já apareceu e descarta o áudio ainda não processado.

Idioma e download do modelo ficam em **Menu principal → Configurações do ditado…**.
O idioma escolhido é salvo. Na primeira utilização, baixe o modelo Whisper
multilíngue (cerca de 57 MB). Cada gravação tem limite de 2 minutos.

O reconhecimento roda em CPU com Whisper.cpp, sem servidor de transcrição nem
chave de API. Depois de baixar o modelo, funciona offline. O áudio não é anexado
à conversa nem ao RAG; o modelo de chat só recebe o texto quando você envia.
Veja [instalação, privacidade e testes do ditado](docs/DITADO.md).

## Raciocínio (thinking)

Clique em **Modelo**, ao lado de **Enviar**, para abrir o diálogo nativo de **Modelo** e
**Raciocínio**. Em modelos compatíveis, desligue **Usar padrão do modelo** para
ativar ou desativar o raciocínio; modelos com níveis usam uma lista de seleção.
Escolha **Desativado** para enviar `think: false` ao Ollama, equivalente a
`ollama run qwen3:4b-q4_K_M --think=false`. **Ativado** envia `think: true`;
**Padrão do modelo** não força uma opção. A escolha pertence à conversa e também
se aplica às respostas que usam RAG; não altera o modelo de embeddings.

Os controles são obtidos de `/api/show`. Modelos que oferecem níveis mostram os
níveis disponíveis (como Baixo, Médio e Alto); modelos sem controle de raciocínio
não exibem a opção. Ao trocar para um modelo incompatível com a escolha atual,
o aplicativo volta ao padrão. Durante a geração, o controle fica bloqueado apenas
na conversa que está respondendo.
O conteúdo de `message.thinking` fica separado e não é mostrado nem incluído no
histórico: o chat apresenta apenas a resposta final.

Teste opcional com o Qwen3 já instalado no Ollama:

```bash
python3 tools/thinking_smoke.py --model qwen3:4b-q4_K_M
```

## Consultar documentos (RAG)

Na aba de conversas, clique com o **botão direito** na conversa e escolha
**Documentos…** (ou use **Shift+F10**). Nessa janela você pode adicionar arquivos
PDF, TXT e Markdown, consultar os documentos e removê-los. O menu administra os
documentos daquela conversa, mesmo que outra esteja aberta.

O clipe do campo de mensagem abre diretamente a seleção de arquivos para
adicionar documentos ao RAG da conversa atual. A consulta e a remoção ficam em
**Documentos…**, no menu da conversa; o campo não exibe cartões de documentos.
Limpar mensagens mantém o RAG; remover um documento também exclui seus vetores,
preservando o arquivo original. Excluir a conversa remove seu banco vetorial.

O modelo de embeddings é independente do modelo de chat. Deixe o campo vazio
(Automático) para procurar modelos locais instalados com a capacidade `embedding`.
O campo manual fica em **Avançado**. Durante a importação, **Cancelar indexação**
ou **Ctrl+.** solicita o cancelamento; os documentos anteriores são preservados.
A prioridade é EmbeddingGemma, Qwen3 Embedding, BGE-M3, Nomic Embed Text e outros
modelos compatíveis. Se não houver nenhum, baixa `embeddinggemma` pelo Ollama.
Essa ordem prioriza modelos conhecidos e disponíveis; não é um benchmark do
hardware ou garantia de que um modelo seja o melhor para qualquer documento.
Também é possível informar o nome de outro modelo. Com documentos indexados, o
modelo fica fixado para impedir a mistura de vetores incompatíveis. Para trocá-lo,
remova os documentos e adicione-os novamente.

Ao importar, o aplicativo extrai o texto e gera embeddings em lotes pela API
`/api/embed`. Cada conversa recebe um arquivo SQLite próprio com o modelo,
dimensões, documentos, trechos, fontes e vetores normalizados em float32. A busca
vetorial é exata por similaridade cosseno, executada por uma função SQLite; não
requer um serviço externo de banco nem um índice aproximado. A importação é
atômica e incremental: uma falha preserva o banco anterior, e documentos novos
não exigem recalcular os vetores já existentes.

Nas perguntas específicas, gera um embedding da pergunta usando o mesmo modelo,
busca os candidatos no banco da conversa e combina o ranking vetorial com BM25
por RRF. Envia até quatro trechos ao Ollama, além do histórico da
conversa. Pedidos gerais como “explique o texto” ou “resuma o documento” enviam
o texto curto completo ou uma seleção distribuída de trechos dos documentos,
limitada a 8 mil caracteres. Quando a seleção é parcial, isso aparece junto às
referências e é informado ao modelo. As referências aparecem abaixo da resposta com arquivo e página ou
número do trecho. Elas identificam o contexto enviado ao modelo, sem garantir que
ele o tenha usado corretamente. Similaridade não prova que o trecho responde à
pergunta: o modelo recebe instruções para não inventar informações. Pedidos
gerais leem os textos indexados no banco e usam o caminho de visão geral; não
dependem da similaridade de uma pergunta vaga com um trecho isolado.

TXT e Markdown devem estar em UTF-8. PDFs precisam ter texto selecionável;
não há OCR. A leitura de PDF usa `pdftotext` do pacote `poppler-utils`.
Limites: 20 documentos por conversa, 10 MB e 500 mil caracteres por arquivo,
2 milhões de caracteres no conjunto. Os textos extraídos e os vetores são salvos
no armazenamento privado, separados por conversa. A restauração não relê o arquivo
original e não recalcula embeddings. Os PDFs/TXTs/Markdown originais não são
copiados nem modificados. O modelo
baixado permanece no Ollama. A busca é local; a geração usa o modelo de chat
selecionado, que pode ser local ou de nuvem.

Teste opcional com Ollama real e documentos fictícios (pode baixar um modelo):

```bash
python3 tools/rag_smoke.py
```

## Atalhos

| Ação | Atalho |
|---|---|
| Nova conversa | Ctrl+N |
| Enviar | Ctrl+Enter |
| Iniciar/finalizar ditado (microfone) | Ctrl+Shift+M |
| Interromper resposta ou ditado | Ctrl+. |
| Buscar conversas | Ctrl+F |
| Mostrar ou ocultar conversas | F9 |
| Abrir menu | F10 |
| Mostrar atalhos | Ctrl+? |
| Fechar janela | Ctrl+W |
| Sair | Ctrl+Q |

## Durante a geração

Você pode navegar pela sidebar, criar conversas e escrever rascunhos enquanto
uma resposta é gerada. Ela continua na conversa de origem; **Ver resposta** volta
para essa conversa. O indicador mostra a etapa atual e o tempo decorrido.

Há uma geração por vez. Para enviar outra pergunta, aguarde a conclusão ou use
**Interromper**. A interrupção libera a interface imediatamente e conserva o texto
parcial; o fechamento da conexão acontece em segundo plano. Se duas solicitações
interrompidas ainda estiverem encerrando, o envio aguarda a liberação delas.

Veja a [análise de desempenho](docs/DESEMPENHO.md) para os problemas encontrados,
as otimizações e seus limites.

## API local

Cada conversa também pode oferecer uma **API local**. Selecione a conversa e
abra **Menu principal → API da conversa…** para ativar, copiar o endpoint e a
chave, configurar origens de sites ou copiar um exemplo cURL. A API usa o histórico,
modelo e RAG daquela conversa, sem acrescentar as chamadas ao chat salvo.
Veja o [guia de integração da API local](docs/API-LOCAL.md).

## Sidebar

O menu principal permanece no cabeçalho do conteúdo, com a sidebar aberta ou
fechada. **Ctrl+F** abre a busca, **Enter** abre um
resultado e **Esc** fecha a busca e remove o filtro. Ações de documentos e exclusão
ficam no menu contextual de cada conversa (clique direito ou Shift+F10), com nomes acessíveis para leitores de tela.

A sidebar mantém os controles, cores e tamanhos padrão da libadwaita, inclusive
quando sobreposta ao conteúdo em uma janela estreita. A seleção acompanha a
conversa aberta; títulos com caracteres especiais são exibidos como texto.
O cabeçalho identifica a lista como **Conversas**, sem repetir o título em uma
seção. As linhas não exibem botões de opções; documentos aparecem em um
subtítulo neutro. O rodapé de armazenamento aparece apenas durante a abertura
ou quando é necessário avisar de uma falha.

O campo de mensagem mantém três posições: **nome do modelo → microfone →
enviar/interromper**. O seletor exibe o nome escolhido e abre as opções de modelo
e raciocínio; nomes longos são abreviados, com o nome completo no tooltip. Durante
operações, a última posição troca de ação sem deslocar os demais controles.
No menu principal, as ações de modelos ficam no submenu **Modelos e conexão**;
as ações de cada conversa ficam no menu da própria linha.

## Leitura e navegação

As respostas apresentam títulos, listas, negrito, itálico, links HTTP/HTTPS,
citações e blocos de código com cópia própria. A renderização usa widgets GTK,
escapa HTML e nunca executa o conteúdo do modelo. Durante o streaming, mantém
texto simples; a formatação é aplicada ao concluir. Markdown não suportado é
mantido como texto. Em falhas, o texto parcial permanece e **Tentar novamente**
repete a última pergunta sem duplicá-la no histórico.

Use o menu contextual de uma conversa (clique direito ou **Shift+F10**) para
renomear, abrir documentos, configurar a API, copiar a resposta, limpar mensagens ou excluir. A busca informa seu
escopo por título. Títulos novos preservam até 500 caracteres; a lista apenas
abrevia sua apresentação, mantendo o conteúdo completo no tooltip.

Veja [a implementação da revisão de interface](docs/REVISAO-INTERFACE.md) para
o escopo e as verificações de acessibilidade.

## Estrutura

```text
instances/                  Aplicativo Python
  application.py          Ciclo de vida e ações da aplicação
  controller.py           Estado e operações assíncronas
  conversations.py        Conversas, mensagens e rascunhos
  ollama.py               HTTP, streaming e cancelamento
  service.py              Integração com o serviço local
  resources.py            Templates, estilos e traduções
  ui/                     Janela, sidebar e diálogo de download
data/
  ui/                     Templates GtkBuilder
  style.css               Estilos restritos ao conteúdo da conversa
  icons/                  Ícone original do Instances
  instances.gresource.xml    Recursos incorporados
  instances.in              Launcher configurado pelo Meson
po/                       Infraestrutura Gettext
tests/                    Testes do estado e do contrato HTTP
tools/                    Verificação do runtime, teste GTK e prévia visual
docs/                     Guia do porte e pendências de distribuição
reference/libadwaita/      Biblioteca e Adwaita Demo originais para estudo
```

O código original da biblioteca foi movido para `reference/libadwaita/`,
incluindo o manifesto do demo que já tinha alterações locais. O ZIP enviado
não foi modificado. A aplicação depende do runtime instalado, e não compila
nem incorpora essa biblioteca de referência.

A interface apresenta o estado do controlador. HTTP e início do serviço
ocorrem em threads de trabalho; atualizações da interface são entregues pela
thread principal do GLib. Cada geração possui uma identificação para descartar
callbacks antigos e callbacks recebidos depois do encerramento.

Veja [o guia do porte](docs/PORTE-LIBADWAITA.md) para relacionar cada componente
com o exemplo correspondente do Adwaita Demo.

## Compilar, testar e instalar

Requer Meson, Ninja, `glib-compile-resources` e Gettext.

```bash
meson setup build --prefix="$HOME/.local"
meson compile -C build
meson test -C build --print-errorlogs
meson devenv -C build instances
```

Execute os comandos seguintes apenas se o anterior terminar com sucesso.
Se o build já existir, use `meson setup --reconfigure build` e informe o prefixo
desejado. O launcher do build utiliza os recursos compilados em `meson devenv`.

Para instalar, depois de fechar o aplicativo:

```bash
meson install -C build
"$HOME/.local/bin/instances"
```

O executável é instalado em `bin/`, os módulos privados e GResource em
`share/instances/`, o ícone em `share/icons/hicolor/` e o arquivo desktop em
`share/applications/`. Também há um ícone simbólico para o aplicativo.

A instalação pode ser verificada em staging:

```bash
meson install -C build --destdir /tmp/instances-stage
```

O staging não altera os caminhos finais do launcher. Para executar inteiramente
em `/tmp`, configure outro build com `--prefix=/tmp/instances-install`.

## Verificação sem compilar

```bash
python3 tools/check_runtime.py
python3 -m unittest discover -s tests -v
PYTHONPATH=. python3 tools/ui_smoke.py
```

O teste GTK precisa de um display. Sem display, retorna código 77 e o Meson
registra o teste como ignorado. Ele usa dados simulados e não inicia Ollama,
`systemctl` nem downloads. Verifica templates, ações, rascunhos, seleção de
modelos, cancelamento, diálogos, busca e adaptação para uma janela de 390px.

Para uma prévia com dados fictícios:

```bash
python3 tools/ui_preview.py
python3 tools/ui_preview.py --empty
python3 tools/ui_preview.py --narrow
python3 tools/ui_preview.py --dark
```

As opções podem ser combinadas. A prévia não faz chamadas de rede. Usa uma
instância independente para não interferir em um Instances já aberto.

## Traduções e distribuição

Os textos originais estão em português e marcados para Gettext. Gere o catálogo:

```bash
meson compile -C build instances-pot
```

Adicione traduções em `po/<idioma>.po` e registre os idiomas em `po/LINGUAS`.
Ao editar os catálogos portugueses, atualize também os arquivos usados na execução direta:

```bash
msgfmt po/pt.po -o data/locale/pt/LC_MESSAGES/instances.mo
msgfmt po/pt_BR.po -o data/locale/pt_BR/LC_MESSAGES/instances.mo
```
O nome aparece como **Instâncias** em português (`pt` e `pt_BR`) e **Instances** nos demais idiomas. Os demais textos permanecem em português nesta versão.

O código e o ícone de marca são distribuídos sob GPL-3.0-only. Consulte [LICENSE](LICENSE) e os [créditos dos ícones](data/icons/README.md).
O identificador `com.example.Instances` também é provisório. A versão é `0.1`.
Esses campos e os metadados AppStream precisam ser concluídos para a distribuição do aplicativo.
A adoção dos componentes nativos não equivale a aprovação no GNOME Circle;
consulte [as pendências de distribuição](docs/DISTRIBUICAO.md).

## Publicar no GitHub

Consulte [o guia de publicação](docs/GITHUB.md).

## Flatpak e FlatPark

Veja o [guia de empacotamento e submissão](docs/FLATPARK.md).
