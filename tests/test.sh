#!/bin/sh

set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
VERIFIER="$SCRIPT_DIR/verify.py"

if [ ! -f "$VERIFIER" ]; then
    echo '{"status":"failed","score":0.0,"error":"Verifier not found."}'
    exit 1
fi

exec python3 "$VERIFIER"