configure_file(
  input: 'config.py.in', output: '_build_config.py',
  configuration: configuration,
  install_dir: pkgdatadir / 'instances',
)
install_data(
  '__init__.py', '__main__.py', 'application.py', 'config.py',
  'controller.py', 'conversations.py', 'ollama.py', 'service.py', 'resources.py', 'rag.py', 'vector_db.py', 'storage.py', 'local_api.py', 'markdown.py', 'speech.py', 'speech_session.py', 'speech_stream.py',
  install_dir: pkgdatadir / 'instances',
)
install_data(
  'ui/__init__.py', 'ui/window.py', 'ui/sidebar.py', 'ui/download_dialog.py', 'ui/rag_dialog.py', 'ui/api_dialog.py', 'ui/response.py', 'ui/speech_dialog.py',
  install_dir: pkgdatadir / 'instances' / 'ui',
)
# Empacotadores compilam o motor com tools/build_speech_backend.py antes do Meson.
speech_backend = meson.project_source_root() / '.local-build/whisper/build/bin/whisper-cli'
if import('fs').is_file(speech_backend)
  install_data(speech_backend, install_dir: pkgdatadir / 'speech', install_mode: 'rwxr-xr-x')
  install_data(
    meson.project_source_root() / '.local-build/whisper/whisper.cpp-1.9.5/LICENSE',
    install_dir: pkgdatadir / 'speech', rename: 'WHISPER-LICENSE',
  )
else
  warning('Ditado requer whisper-cli no PATH ou tools/build_speech_backend.py antes da instalação.')
endif

speech_backend_avx2 = meson.project_source_root() / '.local-build/whisper/build-avx2/bin/whisper-cli'
if import('fs').is_file(speech_backend_avx2)
  install_data(speech_backend_avx2, install_dir: pkgdatadir / 'speech',
    rename: 'whisper-cli-avx2', install_mode: 'rwxr-xr-x')
endif
