"""MCP 传输层：stdio（带写锁）与可选 Streamable HTTP（纯标准库，零依赖）。"""
from __future__ import annotations

import json
import sys
import threading
from typing import Any, Callable


class StdoutTransport:
    """stdout 是协议通道：所有响应与通知共用一把锁，避免后台线程与主线程交错。"""

    def __init__(self, stream=None):
        self._stream = stream or sys.stdout
        self._lock = threading.Lock()

    def send(self, message: dict) -> None:
        line = json.dumps(message, ensure_ascii=False)
        with self._lock:
            self._stream.write(line + "\n")
            self._stream.flush()


def serve_http(handler: Callable[[dict], dict | None], *, port: int = 8765,
               token: str | None = None, host: str = "127.0.0.1") -> None:
    """启动单请求-单响应的 /mcp HTTP 端点，供远程 Agent / n8n 调用。

    不实现 SSE：进度通过 get_job 轮询。设置 token 后需在请求头带
    X-QuantCast-Token；默认只绑定回环地址，避免暴露到局域网。
    """
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def _json(self, code: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
            if self.path.rstrip("/") == "/healthz":
                self._json(200, {"ok": True, "transport": "http", "auth": bool(token)})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path.rstrip("/") != "/mcp":
                self._json(404, {"error": "not found"})
                return
            if token and self.headers.get("X-QuantCast-Token") != token:
                self._json(401, {"error": "unauthorized"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                message = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(message, dict):
                    raise ValueError("请求体必须是 JSON 对象")
            except Exception as exc:  # noqa: BLE001
                self._json(400, {"error": f"invalid request: {exc}"})
                return
            response = handler(message)
            self._json(200, response if response is not None else {"result": None})

        def log_message(self, fmt: str, *args: Any) -> None:
            print(f"[quant-cast-mcp-http] {fmt % args}", file=sys.stderr, flush=True)

    server = ThreadingHTTPServer((host, port), Handler)
    print(f"[quant-cast-mcp-http] listening on http://{host}:{port}/mcp "
          f"(token={'on' if token else 'off'})", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
