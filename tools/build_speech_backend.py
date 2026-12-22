"""Compila o backend oficial fixado; usa compilador local ou SDK GNOME instalado."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tarfile

import requests

VERSION = '1.9.5'
SOURCE_SHA256 = 'ff1a9053feb509ff9d7729703355541ae9690073a6b1c40eb692c962e0dc1720'
ROOT = Path(__file__).resolve().parent.parent
parser = argparse.ArgumentParser()
parser.add_argument('--download', action='store_true', help='Permitir download do código oficial')
parser.add_argument('--sdk', default='org.gnome.Sdk//50', help='SDK Flatpak usado quando falta compilador local')
args = parser.parse_args()
work = ROOT / '.local-build/whisper'
work.mkdir(parents=True, exist_ok=True)
archive = work / 'source.tar.gz'
if not archive.is_file():
    if not args.download:
        raise SystemExit('Execute com --download para obter o código oficial Whisper.cpp.')
    with requests.get(f'https://codeload.github.com/ggml-org/whisper.cpp/tar.gz/refs/tags/v{VERSION}', stream=True, timeout=(15,60)) as response:
        response.raise_for_status()
        with archive.open('wb') as output:
            for chunk in response.iter_content(1024*1024):
                output.write(chunk)
if hashlib.sha256(archive.read_bytes()).hexdigest() != SOURCE_SHA256:
    raise SystemExit('Hash do código Whisper.cpp não confere; descarte o arquivo source.tar.gz e tente novamente.')
source = work / f'whisper.cpp-{VERSION}'
if not source.is_dir():
    with tarfile.open(archive) as package:
        package.extractall(work, filter='data')
command = ['cmake']
if not (shutil.which('cmake') and shutil.which('c++')):
    if not shutil.which('flatpak'):
        raise SystemExit('Instale CMake e um compilador C++, ou o SDK GNOME 50 via Flatpak.')
    command = ['flatpak', 'run', '--unshare=network', f'--filesystem={ROOT}', '--command=cmake', args.sdk]
flags = ['-DCMAKE_BUILD_TYPE=Release', '-DBUILD_SHARED_LIBS=OFF', '-DGGML_NATIVE=OFF',
         '-DGGML_OPENMP=OFF', '-DWHISPER_BUILD_TESTS=OFF', '-DWHISPER_BUILD_SERVER=OFF',
         '-DWHISPER_FFMPEG=OFF', '-DGGML_VULKAN=OFF', '-DGGML_CUDA=OFF',
         '-DGGML_AVX=OFF', '-DGGML_AVX2=OFF', '-DGGML_F16C=OFF', '-DGGML_FMA=OFF', '-DGGML_BMI2=OFF']
for name, optimized in [('build', False), ('build-avx2', True)]:
    # Segunda variante x86 escolhida somente em CPUs com todas as instruções.
    import platform
    if optimized and platform.machine() != 'x86_64':
        continue
    variant_flags = list(flags)
    if optimized:
        variant_flags = [flag.replace('=OFF', '=ON') if flag.startswith(('-DGGML_AVX=', '-DGGML_AVX2=', '-DGGML_F16C=', '-DGGML_FMA=', '-DGGML_BMI2=')) else flag for flag in flags]
    subprocess.run([*command, '-S', str(source), '-B', str(work / name), *variant_flags], check=True)
    subprocess.run([*command, '--build', str(work / name), '--target', 'whisper-cli', '-j', '4'], check=True)
print('Backend pronto. Execute meson setup --reconfigure build e meson install -C build.')
