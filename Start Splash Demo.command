#!/bin/zsh -f
set -eu
umask 077
cd "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
    print -u2 'Set up this checkout first. Run uv sync --locked --extra voice from its root.'
    exit 1
fi
exec .venv/bin/python -IBu experiments/splash_demo.py "$@"
