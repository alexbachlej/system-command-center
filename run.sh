#!/usr/bin/env bash
# Launches the System Command Center from the project root, regardless of
# the caller's current working directory, and preserves its exit code.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
exec python3 main.py "$@"
