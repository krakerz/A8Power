#!/usr/bin/env bash
# Builds the unified Decky + Desktop zip: out/A8Power-<version>.zip containing a A8Power/ folder.
set -euo pipefail
cd "$(dirname "$0")/.."

version=$(python3 -c 'import json; print(json.load(open("package.json"))["version"])')
plugin_version=$(python3 -c 'import json; print(json.load(open("plugin.json")).get("version", ""))')
if [ -n "$plugin_version" ] && [ "$plugin_version" != "$version" ]; then
  echo "version mismatch: package.json $version vs plugin.json $plugin_version" >&2
  exit 1
fi
cargo_version=$(python3 -c 'import tomllib; print(tomllib.load(open("Cargo.toml", "rb"))["workspace"]["package"]["version"])')
if [ "$cargo_version" != "$version" ]; then
  echo "version mismatch: package.json $version vs Cargo.toml $cargo_version" >&2
  exit 1
fi

pnpm build >&2
cargo build --release --locked --bin a8power-desktop >&2
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
dest="$stage/A8Power"
mkdir -p "$dest/dist" "$dest/bin" out
cp dist/index.js "$dest/dist/"
cp -r py_modules "$dest/"
find "$dest" -name __pycache__ -type d -prune -exec rm -rf {} +
cp main.py plugin.json package.json LICENSE README.md CHANGELOG.md "$dest/"
cp -r LICENSES "$dest/"
cp target/release/a8power-desktop "$dest/bin/a8power-desktop"
strip "$dest/bin/a8power-desktop" 2>/dev/null || true
cp bin/vrr-undo.sh bin/a8powerd bin/install-desktop.sh bin/uninstall-desktop.sh "$dest/bin/"
chmod 0755 "$dest/bin/"*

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

# Keep archive under updater.MAX_ZIP (20 MiB) and confirm required payload entries.
python3 - "$zip_path" <<'PY'
import os, sys, zipfile
zip_path = sys.argv[1]
max_bytes = 20971520
size = os.path.getsize(zip_path)
if size >= max_bytes:
    print(f"zip exceeds 20 MiB limit: {size} bytes", file=sys.stderr)
    sys.exit(1)
required = {
    "A8Power/bin/a8power-desktop",
    "A8Power/bin/a8powerd",
    "A8Power/bin/install-desktop.sh",
    "A8Power/dist/index.js",
}
with zipfile.ZipFile(zip_path) as zf:
    missing = sorted(required - set(zf.namelist()))
if missing:
    print(f"zip missing required entries: {', '.join(missing)}", file=sys.stderr)
    sys.exit(1)
PY
echo "$zip_path"
