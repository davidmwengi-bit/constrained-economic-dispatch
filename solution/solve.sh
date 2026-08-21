#!/bin/sh

set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
PYTHON_SOLUTION="$SCRIPT_DIR/src/dispatch_optimizer.py"

if [ ! -f "$PYTHON_SOLUTION" ]; then
    echo '{"status":"error","error":"Solution implementation not found."}'
    exit 1
fi

exec python3 "$PYTHON_SOLUTION"