#!/bin/bash
set -eu
umask 077
printf '\nStrikers for Intel Mac\nKeep this window open while you play.\n\n'
cd -P "$(dirname "$0")"
if ! command -v python3 >/dev/null; then
    echo "This edition needs an existing Python 3 installation."
    exit 1
fi
exec python3 -I -S -B -u "$PWD/support/play.py"
