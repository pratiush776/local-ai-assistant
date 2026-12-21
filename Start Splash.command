#!/bin/zsh -f
set -eu
umask 077
cd "${0:A:h}"
# Finder may start Terminal without the Homebrew paths needed for ffmpeg.
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
if [[ ! -x .venv/bin/python || ! -f web/dist/index.html ]]; then
    print -u2 'Finish setup first. See Run it in README.md.'
    exit 1
fi

port=${ASSISTANT_API_PORT:-8000}
url="http://127.0.0.1:$port/today"
print "Starting Splash at $url. Leave this window open. Control-C stops the app."
# The app opens the browser itself, with this launch's secret, once it listens.
if [[ ${1:-} == --no-open ]]; then
    exec .venv/bin/python -IBu -m assistant.api --no-open
fi
exec .venv/bin/python -IBu -m assistant.api
