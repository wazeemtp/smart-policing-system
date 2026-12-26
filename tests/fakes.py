"""A small real-socket HTTP server used to mock Ollama and cloud LLM APIs in tests."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeLLMServer:
    """Routes: {(method, path): handler(request) -> (status, headers, body)}.

    ``body`` may be bytes/str/dict (JSON) or an iterable of byte chunks (streamed).
    ``request`` is a dict with method, path, headers, json.
    """

    def __init__(self):
        self.routes = {}
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # silence
                pass

            def _handle(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    payload = json.loads(raw) if raw else None
                except ValueError:
                    payload = None
                path = self.path.split("?")[0]
                req = {"method": method, "path": path, "full_path": self.path, "headers": dict(self.headers),
                       "json": payload}
                outer.requests.append(req)
                handler = outer.routes.get((method, path))
                if handler is None:
                    status, headers, body = 404, {}, {"error": "not found"}
                else:
                    status, headers, body = handler(req)
                if isinstance(body, (dict, list)):
                    body = json.dumps(body).encode()
                    headers = {"Content-Type": "application/json", **headers}
                if isinstance(body, str):
                    body = body.encode()
                if isinstance(body, (bytes, bytearray)):
                    self.send_response(status)
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                # streamed body
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    for chunk in body:
                        if isinstance(chunk, str):
                            chunk = chunk.encode()
                        self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                        self.wfile.flush()
                    self.wfile.write(b"0\r\n\r\n")
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda request, client_address: None   # client hang-ups are expected in timeout tests
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def route(self, method, path, handler):
        self.routes[(method, path)] = handler

    def json_route(self, method, path, body, status=200):
        self.routes[(method, path)] = lambda req: (status, {}, body)


def ollama_tags(*names):
    return {"models": [{"name": n, "model": n, "size": 1000, "details": {"parameter_size": "1B", "family": "llama",
                                                                         "quantization_level": "Q4_0"}} for n in names]}


def install_ollama(fake, models=("tinyllama:latest",), chat_reply="Hello from the fake model.", analysis_reply=None,
                   delay_s=0.0):
    fake.json_route("GET", "/api/version", {"version": "0.0.0-test"})
    fake.json_route("GET", "/api/tags", ollama_tags(*models))

    def chat(req):
        body = req["json"] or {}
        if delay_s:
            time.sleep(delay_s)
        if body.get("model") not in models and f"{body.get('model')}:latest" not in models:
            return 404, {}, {"error": f"model '{body.get('model')}' not found"}
        if body.get("stream"):
            words = chat_reply.split(" ")

            def gen():
                for i, w in enumerate(words):
                    yield json.dumps({"message": {"role": "assistant", "content": (w if i == 0 else " " + w)},
                                      "done": False}) + "\n"
                yield json.dumps({"message": {"role": "assistant", "content": ""}, "done": True}) + "\n"
            return 200, {"Content-Type": "application/x-ndjson"}, gen()
        reply = analysis_reply(body) if callable(analysis_reply) else (analysis_reply or chat_reply)
        return 200, {}, {"message": {"role": "assistant", "content": reply}, "done": True}

    fake.route("POST", "/api/chat", chat)
    return fake
