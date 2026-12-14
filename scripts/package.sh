#!/usr/bin/env bash
# Builds the Decky zip: out/A8Power-<version>.zip containing a A8Power/ folder.
set -euo pipefail
cd "$(dirname "$0")/.."

version=$(python3 -c 'import json; print(json.load(open("package.json"))["version"])')
plugin_version=$(python3 -c 'import json; print(json.load(open("plugin.json")).get("version", ""))')
if [ -n "$plugin_version" ] && [ "$plugin_version" != "$version" ]; then
  echo "version mismatch: package.json $version vs plugin.json $plugin_version" >&2
  exit 1
fi

pnpm build
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
dest="$stage/A8Power"
mkdir -p "$dest/dist" out
cp dist/index.js "$dest/dist/"
cp -r py_modules "$dest/"
find "$dest" -name __pycache__ -type d -prune -exec rm -rf {} +
cp main.py plugin.json package.json LICENSE README.md CHANGELOG.md "$dest/"
cp -r LICENSES "$dest/"
mkdir -p "$dest/bin"
cp bin/vrr-undo.sh "$dest/bin/"

zip_path="$PWD/out/A8Power-$version.zip"
rm -f "$zip_path"
python3 - "$stage" "$zip_path" <<'PY'
import sys, zipfile
from pathlib import Path
stage, out = Path(sys.argv[1]), sys.argv[2]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
    for f in sorted(stage.rglob("*")):
        zf.write(f, f.relative_to(stage))
PY

# ryzenadj is downloaded at runtime and never shipped (the .py module is ours)
if unzip -Z1 "$zip_path" | grep -Eq '(/ryzenadj$|ryzenadj.*\.(tar|gz|tgz))'; then
  echo "a ryzenadj binary or archive ended up in the zip" >&2
  exit 1
fi
echo "$zip_path"
