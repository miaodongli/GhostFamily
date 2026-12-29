#!/usr/bin/env bash
# Build a portable local Ubuntu artifact with zero dependency resolution at runtime.
set -euo pipefail
cd "$(dirname "$0")/.."
py=.venv/bin/python
version=$("$py" -c 'import ghostxps;print(ghostxps.__version__)')
test "$(uname -m)" = x86_64
test "$(.python/bin/python3 -I -B -c 'import platform;print(platform.python_version())')" = 3.11.15
mkdir -p dist .validation/wheels
"$py" -m build --wheel --no-isolation >/dev/null
wheel="dist/ghostxps-${version}-py3-none-any.whl"
test -f "$wheel"
cache="$PWD/.validation/wheels"
stage=$(mktemp -d -p "$PWD/.validation" package.XXXXXXXX)
app="$stage/ghostxps"
mkdir -p "$app/runtime/bin"
cp -a .python/bin/python3.11 "$app/runtime/bin/"
tar -C .python --exclude='*/__pycache__' --exclude='lib/python3.11/site-packages' -cf - lib | tar -C "$app/runtime" -xf -
"$py" -m pip install --disable-pip-version-check --no-compile --no-index --find-links "$cache" --target "$app/runtime/lib/python3.11/site-packages" -r requirements-ubuntu-py311.lock "$wheel" >/dev/null
cat > "$app/ghostxps" <<'SH'
#!/bin/sh
set -eu
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
exec "$(dirname "$(readlink -f "$0")")/runtime/bin/python3.11" -I -B -m ghostxps "$@"
SH
chmod 755 "$app/ghostxps"
ln -s ../../ghostxps "$app/runtime/bin/ghostxps"
cp README.md requirements-ubuntu-py311.lock "$app"
mkdir -p "$app/docs"
cp docs/{reference,fitting}.md "$app/docs/"
test "$("$app/ghostxps" --version)" = "$version"
tar -C "$stage" -czf "dist/ghostxps-${version}-ubuntu-x86_64.tar.gz" ghostxps
(cd dist; sha256sum "ghostxps-${version}-py3-none-any.whl" "ghostxps-${version}-ubuntu-x86_64.tar.gz" > SHA256SUMS)
echo "Artifacts in dist. Build staging $stage"
