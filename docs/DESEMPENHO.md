# Desempenho e responsividade

A análise identificou bloqueios globais de navegação durante geração e indexação,
além de trabalho desnecessário no processamento do streaming. Isso explica parte
da sensação de travamento mesmo quando o servidor continuava trabalhando.

## Problemas e correções

- A sidebar e a criação de conversas eram desabilitadas durante qualquer geração.
  Agora é possível navegar, criar conversas e preparar rascunhos. A resposta fica
  vinculada à conversa de origem, inclusive se terminar com erro.
- Cada fragmento recebido enfileirava uma atualização da interface e reatribuía
  o texto inteiro. Agora os fragmentos são agrupados em intervalos de 75 ms,
  com uma única atualização pendente por geração. A conclusão descarrega o texto
  restante, preservando a resposta completa.
- A leitura HTTP usava blocos de um byte. Agora usa blocos de 1 KiB, reduzindo o
  trabalho de leitura e decodificação no Python.
- O indicador genérico não distinguia espera, busca nos documentos, raciocínio e
  recebimento de texto. Agora apresenta a etapa e o tempo decorrido. Ao navegar,
  identifica a conversa em andamento e oferece **Ver resposta**.
- A interrupção dependia do término do worker para liberar os controles. Agora
  cancela o estado local imediatamente; cada geração usa seu próprio cliente e
  callbacks antigos são descartados. O fechamento HTTP ocorre fora da thread GTK.
- Os textos e tokens dos documentos eram reconstruídos a cada consulta RAG.
  Agora ficam em cache por índice, preparado no worker de indexação e invalidado
  quando os documentos mudam. Os vetores e a busca continuam no banco da conversa.
- Digitar no campo de mensagem atualizava controles da janela inteira. Agora
  atualiza apenas a disponibilidade do envio. A conclusão de uma resposta em
  segundo plano também não toma o foco do rascunho atual.

## Limites preservados

Há uma geração ativa por vez para evitar concorrência de inferência em máquinas
modestas. Navegação e edição continuam disponíveis. Ações que alteram os dados
da conversa ocupada aguardam sua conclusão ou interrupção. Até duas requisições
canceladas podem permanecer encerrando; depois disso, novos envios aguardam sua
liberação, evitando criar workers sem limite.

Essas mudanças reduzem o trabalho da interface e melhoram o feedback. Não aumentam
a velocidade de inferência do modelo nem reduzem sua necessidade de RAM/VRAM.
Carregamento do modelo, raciocínio e pressão de memória continuam dependendo do
Ollama, do modelo e do computador. O tempo decorrido indica atividade local;
não é uma estimativa de conclusão nem comprovação de progresso no servidor.

## Verificação

Os testes cobrem navegação durante a geração, preservação de rascunhos e histórico,
respostas recebidas na conversa correta, cancelamento seguido de novo envio,
descarte de callbacks antigos, erros e invalidação do cache RAG. Uma rajada
sintética de 20 mil fragmentos verifica que a fila de atualização permanece
limitada e que nenhum texto é perdido.

O teste GTK em Broadway verifica os controles reais, a navegação, o retorno à
resposta e a conclusão em segundo plano. O teste opcional abaixo usa um modelo
local já instalado, uma pergunta fictícia e o loop GLib real:

```bash
python3 tools/stream_smoke.py --model qwen3:4b-q4_K_M
```
