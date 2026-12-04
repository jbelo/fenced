#!/usr/bin/env bash
set -euo pipefail
repo=$(cd "$(dirname "$0")/../../.." && pwd)
cd "$repo"
exec ./fenced exec python3 -m unittest discover -s host/tests -p test_service_init.py
