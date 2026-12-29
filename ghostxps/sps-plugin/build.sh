#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
node build.mjs
python3 -I -B package_plugin.py
(cd dist && sha256sum -c SHA256SUMS)
