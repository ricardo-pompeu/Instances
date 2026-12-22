# Flatpak e FlatPark

O Instances usa o Ollama instalado separadamente na máquina. O botão **Configurar
Ollama** aparece quando o serviço está indisponível no Flatpak. Ele oferece o guia
oficial em uma ação explícita e permite reconectar depois de iniciar o serviço.
O Flatpak compartilha a rede para alcançar `127.0.0.1:11434`, usa os portais para
abrir páginas e selecionar documentos e tem acesso ao microfone para ditado.
Conversas e índices ficam no diretório de dados privado do Flatpak. O pacote
inclui pypdf e whisper-cli. Os modelos são baixados sob demanda pelo aplicativo
ou pelo Ollama, conforme a função.

## Compilar e gerar os artefatos

Com o GNOME SDK e Platform 51 e o Flatpak Builder instalados:

```sh
flatpak run org.flatpak.Builder --force-clean --repo=flatpak-repo flatpak-build io.github.ricardo_pompeu.Instances.json
mkdir -p dist
flatpak build-bundle flatpak-repo dist/instances.flatpak io.github.ricardo_pompeu.Instances
packaging/export-release.sh flatpak-build 0.1.1
```

O workflow **Build Linux release** gera ambos os arquivos e os checksums.
Confirme a autoria, a licença GPL-3.0-only declarada no AppStream e a licença
dos ícones antes de publicar. Anexe o tarball à release estável do GitHub cujo
tag corresponda à versão no Meson, e use a URL pública do asset.

## Preparar a entrada do FlatPark

```sh
packaging/prepare-flatpark.sh dist/instances-0.1.1-linux-x86_64.tar.gz \
  https://github.com/ricardo-pompeu/Instances/releases/download/v0.1.1/instances-0.1.1-linux-x86_64.tar.gz \
  /caminho/flatpark/registry/io.github.ricardo_pompeu.Instances
```

Use `packaging/flatpark/PR.md` como rascunho para a submissão.

No checkout do FlatPark, valide com `scripts/read-descriptor.mjs`,
`scripts/audit-descriptor.mjs`, `scripts/check-apply-extra.sh` e
`scripts/publish.sh --verify`. Instale em um perfil de teste e confirme a abertura,
o botão do Ollama com o serviço offline, a reconexão, o streaming de uma resposta,
a importação de PDF, o ditado e a persistência em um segundo lançamento. Use
capturas reais do pacote testado e registre no PR os testes realizados, as
permissões e quaisquer limitações. O workflow de notificação é usado nas
releases posteriores, após o cadastro no catálogo.

[Documentação de submissão](https://flatpark.org/docs/packagers/submitting/)

Para verificar a API local e as dependências no pacote instalado:

```sh
flatpak run --command=python3 io.github.ricardo_pompeu.Instances - < packaging/smoke.py
```

Após a listagem do Instances no catálogo, configure a variável de repositório
`FLATPARK_PUBLISHED` como `true` em **Settings → Secrets and variables →
Actions → Variables**. Isso habilita as notificações de release nos dois
workflows. Antes da listagem, o endpoint retorna `unknown app_id`.
