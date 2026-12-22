# Implementação da revisão de interface

A revisão foi implementada mantendo o menu principal no cabeçalho do conteúdo,
a sidebar discreta e a tela inicial com título, descrição e três sugestões.
Não acrescenta dependências Python nem altera o contrato da API HTTP.

| Ponto revisado | Implementação |
| --- | --- |
| Modelo indisponível | Escolha salva é preservada ao selecionar a conversa e atualizar modelos. O resumo informa indisponibilidade e requer escolha explícita. |
| Erros da API | Mensagem de validação permanece em atualizações de estado; editar o campo ou aplicar com sucesso limpa o erro e sua aparência. |
| Espaço vertical | Modelo e raciocínio ficam em um Adw.PreferencesDialog acessível pelo botão com o nome do modelo no compositor; o compositor utiliza menos altura inicial. |
| Leitura das respostas | Markdown limitado com títulos, listas, citações, ênfase, links HTTP/HTTPS e blocos de código copiáveis. HTML é escapado. |
| Recuperação de falhas | Resposta parcial preservada e botão para repetir a última tentativa sem duplicar a pergunta no histórico. |
| Exclusão e limpeza | Confirmações explicam efeitos sobre mensagens, documentos, índices e API. Remoção de documento exige confirmação. |
| Organização da API | Conexão e chave primeiro; CORS e detalhes técnicos ficam em Avançado. |
| Disponibilidade da API | Estados distinguem desativação, servidor indisponível, falta de conexão/modelo, ocupação e prontidão. |
| Chave indisponível | Campo explica a ausência e o botão de cópia fica desabilitado. |
| Renovação da chave | Confirmação explícita da revogação e do efeito nas integrações. |
| Organização do RAG | Documentos e importação são prioritários; escolha manual de embeddings fica em Avançado. |
| Indexação | Arquivo atual e etapas são indicados; cancelamento pelo diálogo ou botão Interromper/Ctrl+., inclusive após fechar o diálogo. Preserva índice anterior. |
| Títulos | Renomeação com validação, persistência e preservação de até 500 caracteres. |
| Menu contextual | Clique direito ou Shift+F10 reúne documentos, API, renomeação, cópia, limpeza e exclusão sem trocar a seleção. As linhas não exibem botão de opções. |
| Localidade do modelo | Indica Local, Nuvem ou Remoto com base nos metadados Ollama. Sem metadados suficientes, informa Não verificado. |
| Compositor | Posições fixas para nome do modelo, microfone e Enviar/Interromper, além de indicação de mensagem vazia e Ctrl+Enter. |
| Cópia | Confirmações específicas e toast dentro do diálogo da API, além de cópia independente de blocos de código. |
| Acessibilidade | Rótulos explícitos, anúncios de estado quando há contexto acessível, navegação/foco GTK, alto contraste, texto ampliado e inspeção externa Orca/AT-SPI. |

## Verificação

Os testes cobrem regras de geração e repetição, persistência compatível com dados
anteriores, API HTTP, parser Markdown e fluxos GTK completos. O teste GTK inclui
janela de 390 × 360, modelo ausente, renomeação por menu contextual, confirmação
de ações, leitura de Markdown e foco devolvido ao campo de mensagem.

O teste em alto contraste utiliza `ADW_DEBUG_HIGH_CONTRAST=1` e texto ampliado
em 40% pela configuração GtkSettings da sessão de teste
(`INSTANCES_TEST_FONT_SCALE=1.4`), sem modificar preferências do desktop. O teste Orca usa
Wayland, barramento D-Bus e diretórios XDG isolados. Broadway não exporta a árvore
AT-SPI nesta instalação GTK, portanto a checagem externa usa o backend nativo.

`tools/a11y_smoke.py` verifica reconhecimento do aplicativo pelo Orca, os nomes
dos controles na árvore AT-SPI, foco e anúncio acessível. Não reproduz áudio nem
substitui uma avaliação manual de leitura contínua com usuários de leitor de tela.
Para impedir execução na sessão real por engano, exige `INSTANCES_A11Y_TEST=1`
e um ambiente preparado pelo runner de testes.

## Limites intencionais

A formatação não é um navegador nem um interpretador CommonMark completo. Código
e HTML nunca são executados. Respostas extensas têm um limite de blocos GTK;
o restante continua visível como texto, evitando criar widgets sem limite.

O cancelamento da indexação é cooperativo: uma leitura ou chamada Ollama já em
andamento pode precisar terminar antes da limpeza. A interface continua utilizável
e o índice anterior é preservado. Mensagens antigas continuam legíveis, mesmo
que tenham sido salvas antes da introdução do estado de erro e repetição.
