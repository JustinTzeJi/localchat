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
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

MAX_TEXT = 100_000
MAX_HISTORY = 500
INDEX = (Path(__file__).parent / "index.html").read_bytes()
FILE_ID = re.compile(r"[0-9a-f-]{36}")
# Shown inline by the page. No SVG or HTML here: those could run scripts on our origin.
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}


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
        self.messages = self._load()

    def _load(self):
        try:
            messages = json.loads(self.db.read_text("utf-8"))
            if not isinstance(messages, list):
                raise ValueError
        except FileNotFoundError:
            return []
        except ValueError:
            bad = self.db.with_suffix(".bad")
            os.replace(self.db, bad)
            print(f"Unreadable history moved to {bad}; starting empty.", file=sys.stderr)
            return []
        # Sweep files left by a crash, or that were still open when deleted (Windows).
        keep = {m["file"]["id"] for m in messages if "file" in m}
        for fp in self.files.iterdir():
            if FILE_ID.fullmatch(fp.name) and fp.name not in keep:
                self._unlink(fp.name)
        return messages

    def _unlink(self, fid):
        try:
            (self.files / fid).unlink(missing_ok=True)
        except OSError:
            pass  # Windows: still being downloaded; swept at next start

    def _save(self):
        tmp = self.db.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.messages), "utf-8")
        os.replace(tmp, self.db)

    # Callers of the _methods hold the lock, so every client sees events in order.
    def _broadcast(self, event, data):
        payload = f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()
        for q in self.clients:
            q.put(payload)

    def _remove(self, gone):
        ids = {m["id"] for m in gone}
        self.messages = [m for m in self.messages if m["id"] not in ids]
        self._save()
        for m in gone:
            if "file" in m:
                self._unlink(m["file"]["id"])
            self._broadcast("delete", m["id"])

    def add(self, name, **content):
        msg = {"id": str(uuid.uuid4()), "name": name, "ts": int(time.time() * 1000), **content}
        with self.lock:
            self.messages.append(msg)
            self._remove(self.messages[:-MAX_HISTORY])
            self._broadcast("message", msg)

    def delete(self, mid=None):
        """Delete one message, or all of them when mid is None."""
        with self.lock:
            self._remove([m for m in self.messages if mid in (None, m["id"])])

    def find_file(self, fid):
        with self.lock:
            return next((m["file"] for m in self.messages if m.get("file", {}).get("id") == fid), None)


class Handler(BaseHTTPRequestHandler):
    board: Board
    timeout = 120  # seconds without socket progress before a dead peer is dropped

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
        v = self.headers.get("Content-Length", "")
        return int(v) if v.isascii() and v.isdigit() else None

    def same_origin(self):
        """False if another website is making the visitor's browser post here."""
        origin = self.headers.get("Origin")
        return origin is None or urlparse(origin).netloc == self.headers.get("Host")

    def body(self, limit):
        """Read a JSON object, or answer with an error and return None."""
        n = self.length()
        if n is None:
            return self.json(411, {"error": "Length required"})
        if n > limit:
            return self.json(413, {"error": "Too large"})
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8", "replace"))
        except ValueError:
            body = None
        return body if isinstance(body, dict) else self.json(400, {"error": "Bad JSON"})

    def do_GET(self):
        p = urlparse(self.path).path
        if p in ("/", "/index.html"):
            return self.send(200, INDEX, "text/html; charset=utf-8", {"Cache-Control": "no-cache"})
        if p == "/c":
            return self.json(200, {"maxBytes": self.board.max_bytes, "maxText": MAX_TEXT})
        if p == "/s":
            return self.events()
        if p.startswith("/f/"):
            return self.download(p[3:])
        self.send(404, b"Not found")

    def download(self, fid):
        f = self.board.find_file(fid)
        try:
            fh = open(self.board.files / f["id"], "rb") if f else None
        except OSError:
            fh = None
        if not fh:
            return self.send(404, b"Not found")
        with fh:
            image = IMAGES.get(Path(f["filename"]).suffix.lower())
            self.send_response(200)
            self.send_header("Content-Type", image or "application/octet-stream")
            self.send_header("Content-Length", str(os.fstat(fh.fileno()).st_size))
            self.send_header("Content-Disposition",
                             f"{'inline' if image else 'attachment'}; filename*=UTF-8''{quote(f['filename'], safe='')}")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "private, max-age=3600")
            self.end_headers()
            shutil.copyfileobj(fh, self.wfile)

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
            with self.board.lock:
                self.board.clients.discard(q)

    def do_POST(self):
        if not self.same_origin():
            return self.json(403, {"error": "Cross-origin request"})
        p = urlparse(self.path).path
        if p == "/p":
            return self.post_text()
        if p == "/u":
            return self.upload()
        if p == "/d":
            body = self.body(1000)
            if body is None:
                return
            self.board.delete(str(body.get("id")))
            return self.json(200, {"ok": True})
        if p == "/x":
            self.board.delete()
            return self.json(200, {"ok": True})
        self.send(404, b"Not found")

    def post_text(self):
        body = self.body(MAX_TEXT * 6)  # JSON escapes can take 6 bytes per character
        if body is None:
            return
        text = str(body.get("text") or "")
        if not text.strip():
            return self.json(400, {"error": "Empty"})
        if len(text) > MAX_TEXT:
            return self.json(413, {"error": "Text too long"})
        self.board.add(clean(body.get("name"), 40) or "anon", text=text)
        self.json(200, {"ok": True})

    def upload(self):
        n = self.length()
        if n is None:
            return self.json(411, {"error": "Length required"})
        if n > self.board.max_bytes:
            return self.json(413, {"error": "File too large"})
        filename = re.sub(r"[/\\]", "_", clean(unquote(self.headers.get("X-Filename", "")), 200)) or "file"
        name = clean(unquote(self.headers.get("X-Name", "")), 40) or "anon"
        fid = str(uuid.uuid4())
        remaining = n
        try:
            with open(self.board.files / fid, "wb") as fh:
                while remaining and (chunk := self.rfile.read(min(remaining, 1 << 16))):
                    fh.write(chunk)
                    remaining -= len(chunk)
        except BaseException:
            self.board._unlink(fid)
            raise
        if remaining:
            self.board._unlink(fid)
            return self.json(400, {"error": "Upload incomplete"})
        self.board.add(name, file={"id": fid, "filename": filename, "size": n})
        self.json(200, {"ok": True})


class Server(ThreadingHTTPServer):
    # On Windows, reuse lets a second instance silently share a port that is in use.
    allow_reuse_address = os.name != "nt"

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


def lan_ips():
    """This machine's addresses, the one other devices most likely reach first."""
    ips = []
    try:  # finds the outbound interface; sends no packets
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        ips += sorted(a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    return [ip for ip in dict.fromkeys(ips) if not ip.startswith("127.")]


def main():
    env = os.environ.get
    ap = argparse.ArgumentParser(prog="localchat", description="LAN text and small-file board")
    ap.add_argument("--port", type=int, default=int(env("PORT", 8080)))
    ap.add_argument("--host", default=env("HOST", "0.0.0.0"))
    ap.add_argument("--max-mb", type=float, default=float(env("MAX_MB", 25)))
    ap.add_argument("--data-dir", default=env("DATA_DIR", "localchat-data"))
    a = ap.parse_args()

    try:  # bind first, so a second instance fails before it touches the data
        server = Server((a.host, a.port), Handler)
    except OSError as e:
        sys.exit(f"Cannot listen on {a.host}:{a.port} ({e.strerror or e}). Try another --port.")
    Handler.board = Board(a.data_dir, int(a.max_mb * 1024 * 1024))
    print("LocalChat running. Open on any device on your network:")
    for host in ["localhost", *lan_ips()] if a.host in ("", "0.0.0.0") else [a.host]:
        print(f"  http://{host}:{server.server_port}")
    print(f"Max file size: {a.max_mb:g} MB. Data stored in {Handler.board.dir}")
    print("Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
