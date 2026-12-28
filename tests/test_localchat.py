import http.client
import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from localchat import __main__ as lc


class LocalChatTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.board = lc.Handler.board = lc.Board(self.dir, 1000)
        self.server = lc.Server(("127.0.0.1", 0), lc.Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            c.request(method, path, json.dumps(body) if isinstance(body, dict) else body, headers or {})
            r = c.getresponse()
            return r.status, r.read(), r.headers
        finally:
            c.close()

    def stored(self):
        return [p.name for p in (self.dir / "files").iterdir()]

    def test_text_persists_and_deletes(self):
        for t in ("one", "two"):
            self.assertEqual(self.req("POST", "/p", {"name": "a\n", "text": t})[0], 200)
        saved = lc.Board(self.dir, 1000).messages
        self.assertEqual([(m["name"], m["text"]) for m in saved], [("a", "one"), ("a", "two")])
        self.req("POST", "/d", {"id": saved[0]["id"]})
        self.assertEqual([m["text"] for m in self.board.messages], ["two"])
        self.req("POST", "/d", {})
        self.assertEqual(len(self.board.messages), 1)
        self.req("POST", "/x")
        self.assertEqual(self.board.messages, [])

    def test_bad_text(self):
        self.assertEqual(self.req("POST", "/p", {"text": " "})[0], 400)
        self.assertEqual(self.req("POST", "/p", "[1]")[0], 400)
        self.assertEqual(self.req("POST", "/p", {"text": "x" * (lc.MAX_TEXT + 1)})[0], 413)

    def test_file_round_trip(self):
        for name, ctype, disp in (("a.svg", "application/octet-stream", "attachment"), ("b.PNG", "image/png", "inline")):
            self.assertEqual(self.req("POST", "/u", b"data", {"X-Filename": name})[0], 200)
            code, body, headers = self.req("GET", "/f/" + self.board.messages[-1]["file"]["id"])
            self.assertEqual((code, body, headers["Content-Type"]), (200, b"data", ctype))
            self.assertTrue(headers["Content-Disposition"].startswith(disp))
        self.req("POST", "/x")
        self.assertEqual(self.stored(), [])
        self.assertEqual(self.req("GET", "/f/../messages.json")[0], 404)

    def test_upload_limits(self):
        self.assertEqual(self.req("POST", "/u", b"", {"Content-Length": "1001"})[0], 413)
        self.assertEqual(self.req("POST", "/u", b"", {"Content-Length": "-1"})[0], 411)

    def test_aborted_upload_leaves_no_file(self):
        with socket.create_connection(("127.0.0.1", self.port)) as s:
            s.sendall(b"POST /u HTTP/1.0\r\nContent-Length: 100\r\n\r\npartial")
            s.shutdown(socket.SHUT_WR)
            self.assertIn(b" 400 ", s.recv(100))
        self.assertEqual((self.stored(), self.board.messages), ([], []))

    def test_cross_origin_post_rejected(self):
        self.req("POST", "/p", {"text": "keep"})
        self.assertEqual(self.req("POST", "/x", headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(len(self.board.messages), 1)
        self.assertEqual(self.req("POST", "/x", headers={"Origin": f"http://127.0.0.1:{self.port}"})[0], 200)

    def test_history_limit_evicts_files(self):
        self.req("POST", "/u", b"data", {"X-Filename": "old"})
        for i in range(lc.MAX_HISTORY):
            self.board.add("a", text=str(i))
        self.assertEqual((len(self.board.messages), self.stored()), (lc.MAX_HISTORY, []))

    def test_startup_keeps_corrupt_history_and_sweeps_orphans(self):
        orphan = self.dir / "files" / ("0" * 36)
        other = self.dir / "files" / "notes.txt"
        orphan.touch()
        other.touch()
        self.board.add("a", text="x")
        lc.Board(self.dir, 1000)
        self.assertEqual(self.stored(), ["notes.txt"])
        (self.dir / "messages.json").write_text("{broken")
        self.assertEqual(lc.Board(self.dir, 1000).messages, [])
        self.assertEqual((self.dir / "messages.bad").read_text(), "{broken")

    def test_events(self):
        self.board.add("a", text="before")
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(c.close)
        c.request("GET", "/s")
        r = c.getresponse()
        self.addCleanup(r.close)

        def event():
            lines = [r.readline().decode().strip() for _ in range(3)]
            return lines[0][7:], json.loads(lines[1][6:])

        kind, history = event()
        self.assertEqual((kind, history[0]["text"]), ("history", "before"))
        self.board.add("a", text="live")
        self.assertEqual(event()[1]["text"], "live")
        self.board.delete(history[0]["id"])
        self.assertEqual(event(), ("delete", history[0]["id"]))


if __name__ == "__main__":
    unittest.main()
