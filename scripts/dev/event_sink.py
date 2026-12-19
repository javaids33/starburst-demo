"""Tiny HTTP sink for Trino HTTP event-listener posts (stdlib only).

Appends every POST body as one JSON line to $SINK_FILE (default /out/events.jsonl)
and answers 202. Listens on $SINK_PORT (default 8700).
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OUT = os.environ.get("SINK_FILE", "/out/events.jsonl")
PORT = int(os.environ.get("SINK_PORT", "8700"))


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        try:
            line = json.dumps(json.loads(raw), separators=(",", ":"))
        except ValueError:
            line = json.dumps({"_unparsed": raw.decode("utf-8", "replace")})
        with open(OUT, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        self.send_response(202)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


if __name__ == "__main__":
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
