# Conversas locais e privacidade

## O que fica salvo

O Instances restaura mensagens, referências exibidas, histórico enviado ao modelo,
rascunhos, ordem e seleção das conversas, modelo e opção de raciocínio. Também
salva os textos extraídos dos documentos e seus embeddings, para continuar o RAG
sem acessar novamente o arquivo original. Não copia os arquivos PDF, TXT ou
Markdown originais nem modifica seu conteúdo.

Cada conversa tem um identificador aleatório independente do título. O histórico
e o RAG usados em uma resposta pertencem somente àquela conversa. Conversas com
títulos iguais continuam independentes. Os dados restaurados são declarativos:
JSON e tabelas SQLite, sem pickle, avaliação de código ou execução de comandos
obtidos dos arquivos salvos. Índices com views ou triggers são recusados.

## Onde e como

O caminho é `$XDG_DATA_HOME/com.example.Instances/conversations.sqlite3`; sem uma
variável absoluta válida, utiliza `~/.local/share/com.example.Instances/`.
Segue a [especificação XDG](https://specifications.freedesktop.org/basedir/0.8/).

A pasta privada tem permissão `0700` e os arquivos de dados e lock têm `0600`:
acesso restrito à conta do usuário. O programa recusa links simbólicos no
diretório da aplicação, banco, lock e arquivos auxiliares, além de arquivos com
hardlinks ou pertencentes a outra conta. Um lock impede duas instâncias de
sobrescrever a mesma sessão. Uma instância que não consegue acessar os dados
exibe um aviso; não substitui silenciosamente o armazenamento existente.

Gravações usam transações SQLite, sincronização completa e apenas um worker.
Alterações são agrupadas por até um segundo e substituem snapshots ainda não
gravados, para não formar uma fila sem limite. Índices sem alterações não são
serializados novamente durante o streaming. A abertura também ocorre fora da
thread GTK e preserva rascunhos digitados antes de a restauração terminar.
Os textos RAG restaurados só são tokenizados quando a conversa precisa consultá-los,
evitando reconstruir todos os caches de todas as conversas ao abrir o aplicativo.

Ao fechar normalmente, a janela aguarda a gravação final de forma assíncrona.
Se ela falhar, o aplicativo permite continuar ou sair explicitamente sem salvar
as alterações recentes. Em encerramentos forçados ou queda de energia, alterações
desde a última gravação podem se perder. Respostas que estavam em andamento são
restauradas como interrompidas, sem inserir texto parcial no histórico de respostas
concluídas.

Excluir uma conversa exclui também seus textos e vetores no banco local. Limpar
as mensagens conserva os documentos; remover um documento exclui seus trechos e
embeddings. A exclusão é gravada em segundo plano; uma falha aparece no aviso de
salvamento. O banco utiliza `secure_delete=ON`, que sobrescreve conteúdo removido
nas páginas SQLite, e journals temporários em vez de WAL persistente. Veja a
[documentação do SQLite](https://www.sqlite.org/pragma.html#pragma_secure_delete).

## Limites da proteção

O isolamento entre conversas é lógico, dentro do aplicativo. As permissões de
arquivo separam contas do sistema; não constituem uma sandbox do processo nem
impedem acesso por root ou por outros programas executados na mesma conta.
Este pacote nativo não adiciona uma sandbox Flatpak ou semelhante.

Os dados não são criptografados pela aplicação. Para proteção de um computador
desligado, use a criptografia de disco do sistema. A exclusão SQLite não garante
apagamento físico em SSDs, snapshots ou backups. Backups e sincronizadores
configurados pelo usuário podem copiar a pasta, independentemente do Instances.

O salvamento não adiciona telemetria nem sincronização de conversas. Ao solicitar
uma resposta, o histórico e os trechos RAG necessários continuam sendo enviados
ao Ollama. Um modelo local processa esses dados localmente; um modelo de nuvem
pode transmiti-los ao provedor. Salvar localmente não altera essa escolha.

Ao ativar uma API de conversa, serviços que possuem sua chave podem obter
respostas baseadas no histórico e documentos daquela conversa. O servidor escuta
somente em loopback, exige uma chave própria por conversa e guarda apenas seu
hash no banco. A ativação, o hash e as origens autorizadas são persistidos;
chamadas da API não são incorporadas ao histórico salvo. Veja os limites e as
instruções para sites no [guia da API local](API-LOCAL.md).

Por proteção contra dados inválidos, cada conversa serializada tem limite de
64 MiB e cada índice de 256 MiB. Se excedidos, o salvamento falha com aviso,
preservando a última transação confirmada; não trunca mensagens silenciosamente.

Os testes e prévias usam armazenamento descartável em `/tmp`, sem ler ou gravar
o banco real do usuário.
