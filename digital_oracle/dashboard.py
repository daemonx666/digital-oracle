"""Loopback-only monitor. No cross-origin API or externally hosted assets."""
from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .monitor import Analyst, Worker
from .monitor_store import Store

ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript")}


def number(value):
    n = int(value)
    if not 0 < n <= 2**63-1:
        raise ValueError("无效记录编号")
    return n


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        logging.debug(fmt, *args)

    def send(self, data, status=200, mime="application/json"):
        if mime == "application/json":
            data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        self.end_headers()
        self.wfile.write(data)

    def handle_api(self):
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        port = self.server.server_port
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}") or (origin and origin != "http://" + host):
            return self.send({"error": "仅允许本机同源访问"}, 403)
        worker = self.server.worker
        store, ai = worker.store, worker.analyst
        path = urlsplit(self.path)
        args = {key: values[0] for key, values in parse_qs(path.query).items()}
        if self.command == "POST":
            if not origin or self.headers.get_content_type() != "application/json":
                return self.send({"error": "需要同源 JSON 请求"}, 403)
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 8192 or not path.path.startswith("/api/"):
                raise ValueError("请求无效")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("需要 JSON 对象")
            action = path.path[5:]
            if action == "analyze" and not ai.enabled:
                raise ValueError("尚未配置模型")
            return self.send({"key": store.change(action, data)})
        if path.path in ASSETS:
            name, mime = ASSETS[path.path]
            return self.send((Path(__file__).parent / "web" / name).read_bytes(), mime=mime)
        if path.path == "/api/state":
            return self.send({**store.state(), "ai": ai.model if ai.enabled else "", "auto": ai.auto,
                              "errors": worker.errors.copy()})
        if path.path == "/api/history":
            return self.send(store.history(args["key"], number(args.get("before", 2**63-1))))
        if path.path == "/api/run":
            return self.send(store.detail(number(args["id"])))
        if path.path == "/api/samples":
            return self.send(store.samples(args["key"], args["metric"], number(args["until"])))
        return self.send({"error": "未找到资源"}, 404)

    def do_GET(self):
        self.connection.settimeout(15)
        try:
            self.handle_api()
        except (KeyError, ValueError, TypeError, RecursionError) as exc:
            self.send({"error": str(exc)[:160]}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            logging.exception("dashboard request failed")
            self.send({"error": "服务异常，请查看本地日志"}, 500)

    do_POST = do_GET


@contextmanager
def ownership(db):
    path = Path(db).expanduser().resolve()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A separate SQLite lock keeps readers and writers on the actual database independent.
    with closing(sqlite3.connect(str(path) + ".lock", timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            raise ValueError("监测库无法独占，请检查文件权限和其他服务实例") from exc
        yield path


def serve(db, port):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    analyst = Analyst()
    if not 1 <= port <= 65535:
        raise ValueError("端口范围为 1 到 65535")
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server, ownership(db) as path:
        worker = server.worker = Worker(Store(path), analyst)
        worker.start()
        logging.info("http://127.0.0.1:%s/ database=%s", server.server_port, worker.store.path)
        try:
            server.serve_forever()
        finally:
            worker.stop.set()
            for thread in worker.threads:
                thread.join(timeout=2)
    return 0
