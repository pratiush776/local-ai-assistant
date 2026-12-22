"""Stands in for `llama-server` in the tests of `assistant.models.server`: it takes the
same command line, listens on the socket file after `--host` and answers `/health` with
its process id. The words in its "model file" say how it behaves: `fail` (it ends at
once), `loading` (it never gets ready), `slowly` (it prints the line about the chip's
cache)."""

import json
import os
import socketserver
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path


class Answer(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"pid": os.getpid()}).encode()
        self.send_response(503 if "loading" in behaviour else 200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Listener(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self):
        request, _ = super().get_request()
        return request, ("splash", 0)


behaviour = Path(sys.argv[sys.argv.index("-m") + 1]).read_text().split()
print("the engine starts", file=sys.stderr, flush=True)
if "slowly" in behaviour:
    print("W MoE cache is disabled", file=sys.stderr, flush=True)
if "fail" in behaviour:
    sys.exit("no such format")
Listener(sys.argv[sys.argv.index("--host") + 1], Answer).serve_forever()
