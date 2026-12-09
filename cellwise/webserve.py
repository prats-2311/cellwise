"""The page server for `cellwise web`: the static page, plus /llm/ passed through to a model server on this
machine (LM Studio's OpenAI-compatible API by default). The page can then ask a local model without turning
on LM Studio's CORS switch, and the server refuses any model address that isn't this machine."""
from __future__ import annotations

import functools
import http.server
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_LLM_URL = "http://127.0.0.1:1235"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


class Handler(http.server.SimpleHTTPRequestHandler):
    llm_url = DEFAULT_LLM_URL

    def do_GET(self):
        if self.path.startswith("/llm/"):
            return self._relay("GET")
        return super().do_GET()

    def do_POST(self):
        if self.path.startswith("/llm/"):
            return self._relay("POST")
        self.send_error(405)

    def _from_this_machine(self) -> bool:
        # another website open in the browser must not reach the local model through this page's route
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        if host not in {h.strip("[]") for h in LOCAL_HOSTS}:
            return False
        origin = self.headers.get("Origin")
        return origin is None or urllib.parse.urlparse(origin).hostname in {h.strip("[]") for h in LOCAL_HOSTS}

    def _relay(self, method: str):
        if not self._from_this_machine():
            self.send_error(403, "the model route answers only pages served from this machine")
            return
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) if method == "POST" else None
        req = urllib.request.Request(self.llm_url + self.path[len("/llm"):], data=body, method=method,
                                     headers={"Content-Type": self.headers.get("Content-Type", "application/json")})
        try:
            with urllib.request.urlopen(req, timeout=600) as res:
                status, data, ctype = res.status, res.read(), res.headers.get("Content-Type", "application/json")
        except urllib.error.HTTPError as e:
            status, data, ctype = e.code, e.read(), e.headers.get("Content-Type", "application/json")
        except (urllib.error.URLError, OSError) as e:
            status, ctype = 502, "text/plain; charset=utf-8"
            data = f"No model server at {self.llm_url} ({getattr(e, 'reason', e)}). Start LM Studio's local server.".encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def make_server(directory: Path, port: int, llm_url: str | None = None) -> http.server.ThreadingHTTPServer:
    url = (llm_url or os.environ.get("CELLWISE_LLM_URL") or DEFAULT_LLM_URL).rstrip("/")
    if urllib.parse.urlparse(url).hostname not in {h.strip("[]") for h in LOCAL_HOSTS}:
        raise ValueError(f"the model server must be on this machine, not {url}")
    handler = functools.partial(type("CellwiseHandler", (Handler,), {"llm_url": url}), directory=str(directory))
    return http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
