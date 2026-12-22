# API local por conversa

## Ativar e conectar

1. Selecione a conversa e o modelo que ela deve usar.
2. Abra **Menu principal → API da conversa…** e ative **API local**.
3. Copie a URL e a chave, ou use **Copiar exemplo cURL**.
4. Mantenha o Instances aberto enquanto o serviço utiliza a API.

Cada conversa possui seu próprio endpoint e chave. A configuração é restaurada
ao reabrir o aplicativo. O endereço usa o identificador da conversa e continua
igual se o título mudar. A porta é `8787`; se estiver ocupada, a ativação falha
com uma mensagem, sem escolher silenciosamente outro endereço.

```bash
curl --fail-with-body \
  http://127.0.0.1:8787/v1/conversations/IDENTIFICADOR_DA_CONVERSA/chat \
  -H "Authorization: Bearer SUA_CHAVE" \
  -H 'Content-Type: application/json' \
  -d '{"message":"Qual é o prazo descrito nos documentos?"}'
```

Resposta JSON:

```json
{
  "conversation_id": "identificador da conversa",
  "model": "modelo selecionado",
  "response": "Resposta gerada pelo modelo",
  "sources": "Referências dos documentos utilizados, quando houver"
}
```

O contrato desta versão aceita apenas `POST`, com `{"message":"..."}`. Não é uma
API compatível com o contrato da OpenAI nem um endpoint de leitura do histórico.
A resposta retorna em JSON completo, sem streaming HTTP. Campos de substituição
de modelo, histórico ou identificador de outra conversa não são aceitos.

## Contexto e isolamento

O modelo e o controle de raciocínio são os da conversa. A chamada recebe uma
cópia do histórico e consulta exclusivamente o índice RAG daquela conversa.
As mensagens enviadas pela API e suas respostas não são acrescentadas ao chat
salvo, nem alteram rascunhos. Chamadas sucessivas são independentes: para mudar
o contexto permanente, edite a conversa no aplicativo.

Chaves de uma conversa não autorizam outra. O banco local guarda somente o hash
SHA-256 da chave aleatória; a chave original fica disponível para cópia apenas
na execução em que foi criada. Ela continua válida depois de reabrir, para os
clientes que já a possuem. Para copiá-la novamente, gere uma nova; isso revoga
a anterior, após confirmação. Desativar bloqueia o acesso. Excluir a conversa remove sua configuração.
Gerar outra chave, desativar ou remover uma origem cancela chamadas afetadas em
andamento. Dados que um cliente já recebeu não podem ser recuperados pelo app.

Uma resposta por vez é compartilhada entre interface e API. Outras chamadas
recebem `429`, sem criar uma fila de inferência. A interface continua disponível
para navegar e preparar rascunhos. O indicador mostra chamadas em andamento;
**Interromper** ou **Ctrl+.** solicita seu cancelamento. Até duas solicitações
canceladas podem permanecer encerrando antes de novos envios aguardarem liberação.
Assim, cancelamento libera a interface sem criar workers indefinidamente.

## Serviços e sites locais

Backends podem chamar a URL diretamente com `Authorization: Bearer ...`, sem
configurar CORS. Para um site de desenvolvimento acessado pelo navegador,
abra **Avançado** e adicione a origem exata em **Origens de sites permitidas**, por exemplo:

```text
http://localhost:3000, http://localhost:5173
```

Protocolo, nome do host e porta precisam corresponder. Não inclua caminhos,
barra final ou `*`. `file://` e origem `null` não são aceitos. A autorização de
origem não substitui a chave: ambas são exigidas no navegador. O preflight
permite somente `POST`, `Authorization` e `Content-Type`, conforme o mecanismo
[CORS](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CORS).

Exemplo para uma página de desenvolvimento confiável:

```javascript
const response = await fetch("URL_COPIADA_NO_INSTANCES", {
  method: "POST",
  credentials: "omit",
  headers: {
    "Content-Type": "application/json",
    "Authorization": "Bearer SUA_CHAVE"
  },
  body: JSON.stringify({ message: "Resuma os documentos desta conversa." })
});
const data = await response.json();
if (!response.ok) throw new Error(data.error);
console.log(data.response);
```

Para um site público, faça a chamada pelo backend que está no computador do
Instances. Não distribua a chave no JavaScript público: ela autoriza respostas
baseadas no contexto privado daquela conversa. Políticas de acesso à rede local
e de conteúdo misto do navegador ainda podem impedir chamadas de uma página HTTPS
para HTTP local, mesmo com CORS configurado.

O endereço `127.0.0.1` refere-se ao computador/ambiente de quem faz a chamada.
Não abre acesso automático a outros computadores ou a contêineres isolados.

## Limites e proteção

- O servidor escuta exclusivamente em `127.0.0.1`; não em `0.0.0.0`, LAN ou Internet.
- Nenhuma API é ativada por padrão. A ativação é explícita para cada conversa.
- Não há cookies de autenticação, arquivos publicados nem chaves na URL.
- Cabeçalho `Host` é validado para dificultar DNS rebinding. As respostas usam
  `Cache-Control: no-store`, e o servidor não registra requisições nem chaves.
- Há no máximo oito conexões atendidas simultaneamente, uma inferência ativa,
  limite de 64 KiB por corpo, 16 mil caracteres por pergunta e 8 MiB por resposta.
- Leitura de requisições tem timeout. O timeout de inferência é o do cliente
  Ollama existente. Falhas retornam mensagens genéricas, sem caminhos ou traces.

Principais status: `200` sucesso; `400` formato inválido; `401` chave inválida,
revogada ou API desativada; `403` host/origem não permitidos; `404` endpoint
inexistente; `413` corpo muito grande; `415` conteúdo não JSON; `429` ocupado;
`502` falha na geração; `503` aplicativo ou modelo indisponível.

É um servidor para integrações locais de confiança. Não é um serviço público
multiusuário nem uma sandbox adicional, e não deve ser exposto diretamente na
Internet. Usa o servidor HTTP padrão do Python, cujas
[limitações de segurança](https://docs.python.org/3/library/http.server.html#security-considerations)
são relevantes para implantação pública. Modelos de nuvem continuam sujeitos ao
envio de contexto ao provedor; a API não altera essa escolha do modelo.

## Verificação

```bash
env INSTANCES_TEST_HTTP=1 python3 -m unittest discover -s tests
```

Os testes HTTP abrem somente loopback em portas temporárias e usam modelos
simulados. Conferem autenticação, isolamento, RAG, raciocínio, CORS, revogação,
cancelamento, concorrência, limites, privacidade de erros e manutenção do chat.
O teste GTK também verifica o diálogo e a geração do exemplo cURL.

Teste opcional com um modelo local já instalado, sem download nem dados reais:

```bash
python3 tools/api_smoke.py --model qwen3:4b-q4_K_M
```
