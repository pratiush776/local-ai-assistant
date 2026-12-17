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
if [[ ${1:-} != --no-open ]]; then
    # exec keeps our PID. Only open a listener owned by this launch.
    server=$$
    (
        for attempt in {1..120}; do
            kill -0 "$server" 2>/dev/null || exit 0
            if /usr/sbin/lsof -nP -a -p "$server" -iTCP@"127.0.0.1:$port" -sTCP:LISTEN >/dev/null 2>&1; then
                /usr/bin/open "$url"
                exit 0
            fi
            sleep 0.5
        done
    ) &
fi
exec .venv/bin/python -IBu -m assistant.api
