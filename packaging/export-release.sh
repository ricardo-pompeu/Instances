#!/bin/sh
set -eu
build=${1:?Informe o diretório de build do Flatpak}
version=${2:?Informe a versão da release}
out=${3:-dist}
mkdir -p "$out"
# Exporta apenas a árvore instalada pelo Builder.
tar --sort=name --owner=0 --group=0 --numeric-owner -C "$build/files" \
  -czf "$out/instances-$version-linux-x86_64.tar.gz" --exclude=share/runtime --exclude=lib/debug bin lib share
