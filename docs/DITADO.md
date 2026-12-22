# Ditado local

**Ctrl+Shift+M** tem o mesmo efeito do botão do microfone: inicia/finaliza a
gravação e cancela durante a transcrição. Funciona com a janela do Instâncias em foco.

O botão de microfone inicia a gravação diretamente no compositor. O texto vai
aparecendo por trechos durante a fala. A disposição permanece fixa:

- Uso normal: modelo → microfone → enviar.
- Ditado ativo: modelo → cancelar (×) → seta para concluir o ditado.

A seta encerra a captura e conclui os trechos pendentes para revisão no rascunho.
Durante essa conclusão, a seta fica desabilitada e o × continua disponível para
cancelar. Ao terminar, o campo volta ao envio normal da mensagem. O estado e o
tempo ficam na barra do compositor. **Ctrl+.** cancela; trocar de conversa ou
fechar a janela também cancela. O modelo permanece visível, desabilitado enquanto
o microfone está ativo. Nenhuma caixa de diálogo é aberta para gravar com o
modelo preparado.

Idioma e download ficam em **Menu principal → Configurações do ditado…**, em um
`Adw.PreferencesDialog`. O idioma é salvo em `speech/settings.json`, em arquivo
0600, com Português como padrão. Inglês e Espanhol usam o mesmo modelo, sem novos
downloads. Se o modelo faltar, o primeiro clique leva à configuração, sem ativar
o microfone. O download nunca inicia uma gravação automaticamente.

Cada trecho reconhecido é acrescentado ao rascunho da conversa de origem.
Cancelar preserva o texto já recebido e descarta os trechos ainda não aplicados. Não envia mensagens
automaticamente, preserva o rascunho existente e não depende do Ollama conectado.

A funcionalidade segue a proposta de ditado offline do
[Myna](https://github.com/canonical/myna), sem dependência do aplicativo Myna,
sem extensão de shell e sem copiar sua implementação.

## Motor e preparação

O motor é [Whisper.cpp](https://github.com/ggml-org/whisper.cpp), versão 1.9.5,
com o modelo `ggml-base-q5_1.bin` do
[repositório de modelos](https://huggingface.co/ggerganov/whisper.cpp).
O download tem 59.707.625 bytes (cerca de 57 MiB). O arquivo é instalado apenas
depois de verificar tamanho e SHA-256 fixados no código. Downloads interrompidos
não substituem o modelo existente. A inferência utiliza CPU, até quatro threads,
e libera a memória do modelo após cada trecho. Não exige CUDA nem GPU.

Na compilação/empacotamento do aplicativo:

```bash
python3 tools/build_speech_backend.py --download
meson setup --reconfigure build
meson compile -C build
meson install -C build
```

O helper verifica o hash do código oficial antes de extrair e compilar. Requer
CMake e compilador C++, ou o SDK `org.gnome.Sdk//50` já instalado via Flatpak.
O backend é ligado estaticamente às bibliotecas Whisper/GGML e instalado junto
ao aplicativo com sua licença MIT. Bibliotecas padrão do sistema continuam
necessárias. Em x86 inclui uma variante SSE4.2 e outra AVX2. A seleção verifica as instruções
AVX/AVX2/F16C/FMA/BMI2 anunciadas pelo kernel antes de usar a segunda.
Em outro sistema, recompile para sua arquitetura/glibc. Um `whisper-cli` instalado
no PATH também é aceito quando não há backend incluído.

A captura usa GStreamer GI (`Gst` 1.0), plugins `pulsesrc`, `audioconvert`,
`audioresample`, `wavenc` e `filesink`. Em Fedora, os pacotes correspondentes
incluem `gstreamer1`, `gstreamer1-plugins-base` e `gstreamer1-plugins-good`.
O dispositivo de entrada padrão é o configurado no desktop via PulseAudio ou
PipeWire/PulseAudio. Um pacote sandbox futuro precisa conceder acesso ao áudio.
Esta integração não concede novas permissões ao sistema por conta própria.

## Dados e privacidade

O modelo fica em `$XDG_DATA_HOME/com.example.Instances/speech`, ou em
`~/.local/share/com.example.Instances/speech`. O diretório usa permissão 0700,
e o modelo, 0600. Downloads são feitos por HTTPS ao repositório de modelos;
não contêm áudio, rascunhos nem mensagens.

Áudio mono PCM16 de 16 kHz é guardado em diretório temporário privado. Quando
`XDG_RUNTIME_DIR` é válido e privado, usa o diretório de sessão do usuário
(normalmente `/run/user/UID`, em memória); caso contrário, usa o diretório
temporário do sistema com subdiretório 0700 e arquivo 0600. O aplicativo remove
o áudio ao concluir, cancelar ou tratar uma falha. Encerramento abrupto do
processo/sistema pode deixar temporários até a limpeza da sessão/sistema.

O subprocesso de reconhecimento lê o áudio local e produz somente texto, sem
chamadas HTTP nem serviço de transcrição. Cancelar, trocar de conversa ou fechar a janela encerra o microfone;
durante reconhecimento, sinaliza cancelamento e termina o subprocesso.
Downloads em andamento observam cancelamento entre blocos, com timeout de rede.
O resultado só é aplicado se a conversa de origem ainda existir.

A transcrição entra no rascunho e segue a persistência local de conversas.
Quando enviada, segue o destino do modelo de chat escolhido (Local, Remoto ou
Nuvem). Transcrição e gravação não ficam disponíveis nas APIs das conversas.

## Limites e verificação

A captura entrega PCM16 também a um appsink GStreamer. Uma única thread de
reconhecimento acumula trechos e chama o Whisper fora da thread GTK. Pausas de
600 ms encerram trechos com pelo menos 2 segundos; fala contínua é cortada em
6 segundos, com 400 ms de sobreposição e supressão de palavras repetidas na
junção. Esse mecanismo é incremental por frases, não palavra a palavra, e pode
ter erros nas junções. O texto confirmado é acrescentado, sem reescrever partes
que o usuário já editou.

Não cria processos simultâneos de reconhecimento nem uma fila sem limite:
a captura guarda no máximo 122 segundos de PCM (aproximadamente 4 MB), além do
arquivo WAV privado. Em CPUs mais lentas que a captura, o texto fica atrasado e
o encerramento aguarda os trechos restantes; o usuário pode cancelar. O modelo
continua local e não exige novo download para habilitar o fluxo incremental.

Gravações de até dois minutos; timeout de transcrição de três minutos. A UI
continua na thread GTK enquanto download e reconhecimento trabalham em threads/
subprocessos. Silêncio digital é descartado antes da inferência. Ruído, sotaques,
volume e vocabulário influenciam os erros; revise o texto antes de enviar.
Não há pontuação ou precisão garantidas, transcrição contínua ao vivo ou atalhos
globais de ditado para outros aplicativos.

Testes sem microfone:

```bash
python3 -m unittest discover -s tests -p test_speech.py -v
python3 tools/speech_smoke.py --download
python3 tools/speech_ui_smoke.py  # precisa de um display GTK
```

`tests/test_speech_stream.py` verifica pausas, limites, sobreposição e silêncio.
`tools/speech_stream_smoke.py` usa o exemplo público `jfk.wav` do código oficial
Whisper.cpp, injetado via appsrc GStreamer, para verificar reconhecimento real
antes de terminar a gravação. Requer o backend/modelo já preparados e não abre
um microfone.

O teste real gera fala sintética com `espeak-ng`, reamostra via GStreamer e chama
o backend local. O teste GTK usa um tom sintético para validar WAV/EOS e doubles
para testar captura, cancelamento, silêncio, download e inserção do resultado.
Nenhum desses testes acessa ou grava a voz do usuário.
