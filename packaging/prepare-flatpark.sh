#!/bin/sh
set -eu
archive=${1:?Informe o tarball publicado}
url=${2:?Informe a URL pública do tarball}
dest=${3:?Informe o diretório registry/io.github.ricardo_pompeu.Instances}
case "$url" in
  https://github.com/ricardo-pompeu/Instances/releases/download/*/instances-*-linux-x86_64.tar.gz) ;;
  *) echo 'Informe uma URL de release do Instances' >&2; exit 1 ;;
esac
case "$url" in *[!a-zA-Z0-9./:_-]*) exit 1 ;; esac
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
id=io.github.ricardo_pompeu.Instances
sha=$(sha256sum "$archive")
size=$(wc -c < "$archive")
mkdir -p "$dest"
cp "$root/packaging/flatpark/flatpark.yml" "$root/packaging/flatpark/apply_extra.sh" \
   "$root/packaging/flatpark/instances-wrapper" "$root/packaging/flatpark/resolve-update.sh" "$dest/"
cp "$root/data/icons/hicolor/scalable/apps/$id.svg" "$dest/"
sed "s|https://github.com/ricardo-pompeu/Instances/issues|https://github.com/flatpark/flatpark/issues|" \
  "$root/data/$id.metainfo.xml" > "$dest/$id.metainfo.xml"
python3 - "$dest/$id.metainfo.xml" <<'PYCODE'
import sys
from pathlib import Path
p = Path(sys.argv[1])
s = p.read_text().replace("    <p>Ollama must", "    <p>This is a community package of the unmodified official build. The interface is currently in Portuguese.</p>\n    <p>Ollama must")
p.write_text(s)
PYCODE
cp "$root/data/$id.desktop.in" "$dest/$id.desktop"
sed -e "s|@URL@|$url|" -e "s|@SHA256@|${sha%% *}|" -e "s|@SIZE@|$size|" \
  "$root/packaging/flatpark/manifest.in" > "$dest/$id.yml"
