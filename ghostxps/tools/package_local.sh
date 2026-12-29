#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../sps-plugin"
exec npm run pack:standalone -- "$@"
