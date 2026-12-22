"""Stands in for `llama-server` in the tests of `assistant.models.server`: it takes the
same command line, listens on the socket file after `--host`, answers `/health` with its
process id and every message with "ok". The words in its "model file" say how it behaves:
`fail` (it ends at once), `loading` (it never gets ready), `slowly` (it prints the line
about the chip's cache), `writes` (it writes a file in the folder after
`--slot-save-path`, as when it keeps what it has read), `reading` (it says nothing to a
message, as while it reads a long one, and prints `the caller left` when the connection
is closed)."""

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

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if "reading" in behaviour:
            print("a message came", file=sys.stderr, flush=True)
            self.connection.recv(1)
            print("the caller left", file=sys.stderr, flush=True)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'data: {"choices": [{"delta": {"content": "ok"}}]}\n\n')
        self.wfile.write(b"data: [DONE]\n\n")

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
if "writes" in behaviour:
    folder = sys.argv[sys.argv.index("--slot-save-path") + 1]
    Path(f"{folder}1-a.bin").write_text("what it has read")
if "fail" in behaviour:
    sys.exit("no such format")
Listener(sys.argv[sys.argv.index("--host") + 1], Answer).serve_forever()
