"""LocalChat: zero-dependency LAN text and small-file board.

Run: uvx --from git+https://github.com/JustinTzeJi/localchat localchat
Options (or env vars): --port PORT, --host HOST, --max-mb MAX_MB, --data-dir DATA_DIR
"""
import argparse
import json
import os
import queue
import re
import shutil
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

MAX_TEXT = 100_000
MAX_HISTORY = 500
INDEX = (Path(__file__).parent / "index.html").read_bytes()
FILE_URL = re.compile(r"^/files/([0-9a-f-]{36})$")


def clean(s, n):
    return re.sub(r"[\x00-\x1f\x7f]", "", str(s or "")).strip()[:n]


class Board:
    def __init__(self, data_dir, max_bytes):
        self.dir = Path(data_dir).resolve()
        self.files = self.dir / "files"
        self.files.mkdir(parents=True, exist_ok=True)
        self.db = self.dir / "messages.json"
        self.max_bytes = max_bytes
        self.lock = threading.Lock()
        self.clients = set()
        try:
            self.messages = json.loads(self.db.read_text("utf-8"))
        except (OSError, ValueError):
            self.messages = []

    def _save(self):
        tmp = self.db.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.messages), "utf-8")
        os.replace(tmp, self.db)

    def broadcast(self, event, data):
        payload = f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()
        for q in list(self.clients):
            q.put(payload)

    def add(self, msg):
        with self.lock:
            self.messages.append(msg)
            while len(self.messages) > MAX_HISTORY:
                old = self.messages.pop(0)
                if "file" in old:
                    (self.files / old["file"]["id"]).unlink(missing_ok=True)
            self._save()
        self.broadcast("message", msg)

    def clear(self):
        with self.lock:
            for m in self.messages:
                if "file" in m:
                    (self.files / m["file"]["id"]).unlink(missing_ok=True)
            self.messages = []
            self._save()
        self.broadcast("clear", {})

    def find_file(self, fid):
        with self.lock:
            return next((m["file"] for m in self.messages if m.get("file", {}).get("id") == fid), None)


class Handler(BaseHTTPRequestHandler):
    board: Board

    def log_message(self, *args):
        pass

    def send(self, code, body=b"", ctype="text/plain", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def json(self, code, obj):
        self.send(code, json.dumps(obj).encode(), "application/json")

    def length(self):
        try:
            return int(self.headers.get("Content-Length", ""))
        except ValueError:
            return None

    def do_GET(self):
        p = urlparse(self.path).path
        if p in ("/", "/index.html"):
            return self.send(200, INDEX, "text/html; charset=utf-8")
        if p == "/api/config":
            return self.json(200, {"maxBytes": self.board.max_bytes})
        if p == "/api/events":
            return self.events()
        m = FILE_URL.match(p)
        if m:
            f = self.board.find_file(m[1])
            fp = self.board.files / m[1]
            if not f or not fp.exists():
                return self.send(404, b"Not found")
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(fp.stat().st_size))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(f['filename'])}")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            with open(fp, "rb") as fh:
                shutil.copyfileobj(fh, self.wfile)
            return
        self.send(404, b"Not found")

    def events(self):
        q = queue.Queue()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        with self.board.lock:
            history = json.dumps(self.board.messages)
            self.board.clients.add(q)
        try:
            self.wfile.write(f"event: history\ndata: {history}\n\n".encode())
            self.wfile.flush()
            while True:
                try:
                    chunk = q.get(timeout=25)
                except queue.Empty:
                    chunk = b": ping\n\n"
                self.wfile.write(chunk)
                self.wfile.flush()
        except OSError:
            pass
        finally:
            self.board.clients.discard(q)

    def do_POST(self):
        p = urlparse(self.path).path
        n = self.length()
        if p == "/api/message":
            if n is None or n > MAX_TEXT * 4:
                return self.json(413, {"error": "Too large"})
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8", "replace"))
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self.json(400, {"error": "Bad JSON"})
            text = str(body.get("text") or "")[:MAX_TEXT]
            if not text.strip():
                return self.json(400, {"error": "Empty"})
            self.board.add({"id": str(uuid.uuid4()), "name": clean(body.get("name"), 40) or "anon",
                            "text": text, "ts": int(time.time() * 1000)})
            return self.json(200, {"ok": True})
        if p == "/api/upload":
            if n is None:
                return self.json(411, {"error": "Length required"})
            if n > self.board.max_bytes:
                return self.json(413, {"error": "File too large"})
            filename = clean(unquote(self.headers.get("X-Filename", "file")), 200).replace("/", "_").replace("\\", "_") or "file"
            name = clean(unquote(self.headers.get("X-Name", "")), 40) or "anon"
            fid = str(uuid.uuid4())
            fp = self.board.files / fid
            remaining = n
            with open(fp, "wb") as fh:
                while remaining:
                    chunk = self.rfile.read(min(remaining, 1 << 16))
                    if not chunk:
                        break
                    fh.write(chunk)
                    remaining -= len(chunk)
            if remaining:
                fp.unlink(missing_ok=True)
                return self.json(400, {"error": "Upload incomplete"})
            self.board.add({"id": str(uuid.uuid4()), "name": name, "ts": int(time.time() * 1000),
                            "file": {"id": fid, "filename": filename, "size": n}})
            return self.json(200, {"ok": True})
        if p == "/api/clear":
            self.board.clear()
            return self.json(200, {"ok": True})
        self.send(404, b"Not found")


def lan_ips():
    ips = set()
    try:
        ips.update(a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    try:  # finds the outbound interface; sends no packets
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def main():
    env = os.environ.get
    ap = argparse.ArgumentParser(prog="localchat", description="LAN text and small-file board")
    ap.add_argument("--port", type=int, default=int(env("PORT", 8080)))
    ap.add_argument("--host", default=env("HOST", "0.0.0.0"))
    ap.add_argument("--max-mb", type=float, default=float(env("MAX_MB", 25)))
    ap.add_argument("--data-dir", default=env("DATA_DIR", "localchat-data"))
    a = ap.parse_args()

    Handler.board = Board(a.data_dir, int(a.max_mb * 1024 * 1024))
    server = ThreadingHTTPServer((a.host, a.port), Handler)
    server.daemon_threads = True
    print("LocalChat running. Open on any device on your network:")
    print(f"  http://localhost:{a.port}")
    for ip in lan_ips():
        print(f"  http://{ip}:{a.port}")
    print(f"Max file size: {a.max_mb:g} MB. Data stored in {Handler.board.dir}")
    print("Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
