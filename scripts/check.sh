#!/bin/sh
# Pre-publish check for midascode.ai: scripts/check.sh [--allow-confirm] [--quiet]
# Runs scripts/check.py from the repository root, wherever it is called from,
# and exits with its code (1 if anything fails). Set HTML_VALIDATE to an
# html-validate binary to include HTML validation.
cd "$(dirname -- "$0")/.." || exit 2
python3 scripts/check.py "$@"
exit $?
