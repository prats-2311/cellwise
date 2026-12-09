"""The page server: static files, plus /llm/ passed through to a model server on this machine (LM Studio),
so the page can ask a local model without LM Studio's CORS switch, and nothing goes anywhere else."""
import http.server
import json
import threading
import urllib.error
import urllib.request

import pytest

from cellwise.webserve import make_server


class FakeLLM(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self._send({"data": [{"id": "fake-model"}], "path": self.path})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self._send({"choices": [{"message": {"role": "assistant", "content": f"echo {body['messages'][-1]['content']}"}}],
                    "path": self.path})

    def _send(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve(httpd):
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{httpd.server_address[1]}"


@pytest.fixture()
def llm():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeLLM)
    yield serve(httpd)
    httpd.shutdown()


def test_llm_requests_pass_through_to_the_local_model_server(tmp_path, llm):
    (tmp_path / "index.html").write_text("hi")
    web = serve(make_server(tmp_path, 0, llm_url=llm))
    models = json.load(urllib.request.urlopen(f"{web}/llm/v1/models"))
    assert models["data"][0]["id"] == "fake-model" and models["path"] == "/v1/models"
    req = urllib.request.Request(f"{web}/llm/v1/chat/completions", method="POST",
                                 data=json.dumps({"messages": [{"role": "user", "content": "ping"}]}).encode(),
                                 headers={"Content-Type": "application/json"})
    out = json.load(urllib.request.urlopen(req))
    assert out["choices"][0]["message"]["content"] == "echo ping" and out["path"] == "/v1/chat/completions"
    assert urllib.request.urlopen(f"{web}/index.html").read() == b"hi"  # static files as before


def test_no_model_server_is_a_clear_502_not_a_hang(tmp_path):
    web = serve(make_server(tmp_path, 0, llm_url="http://127.0.0.1:9"))
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(f"{web}/llm/v1/models", timeout=10)
    assert e.value.code == 502 and b"LM Studio" in e.value.read()


def test_only_a_model_server_on_this_machine_is_allowed(tmp_path):
    with pytest.raises(ValueError):
        make_server(tmp_path, 0, llm_url="https://api.example.com")


def test_another_website_cannot_use_the_model_route(tmp_path, llm):
    web = serve(make_server(tmp_path, 0, llm_url=llm))
    def post(headers):
        req = urllib.request.Request(f"{web}/llm/v1/chat/completions", method="POST",
                                     data=json.dumps({"messages": [{"role": "user", "content": "x"}]}).encode(),
                                     headers={"Content-Type": "application/json", **headers})
        return urllib.request.urlopen(req)
    assert post({}).status == 200  # the page itself, same origin
    assert post({"Origin": web}).status == 200
    for bad in ({"Origin": "https://evil.example"}, {"Host": "evil.example"}):
        with pytest.raises(urllib.error.HTTPError) as e:
            post(bad)
        assert e.value.code == 403
