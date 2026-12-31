"""更新流程，用本機的假伺服器，不會連到 GitHub。"""
import hashlib
import http.server
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import updater  # noqa: E402

NEW = b"new version" * 50000


class Server(http.server.BaseHTTPRequestHandler):
    tag, digest = "v9.0.0", "sha256:" + hashlib.sha256(NEW).hexdigest()

    def do_GET(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        body = NEW if self.path == "/new.exe" else json.dumps({"tag_name": self.tag, "assets": [
            {"name": "a.exe", "browser_download_url": base + "/new.exe", "size": len(NEW), "digest": self.digest}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Update(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.api = f"http://127.0.0.1:{self.server.server_port}/latest"
        self.folder = tempfile.TemporaryDirectory()
        self.exe = Path(self.folder.name) / "tool.exe"
        self.exe.write_bytes(b"old")
        Server.tag = "v9.0.0"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.folder.cleanup()

    def test_replaces_the_exe(self):
        seen = []
        updater.install(updater.check(self.api), seen.append, str(self.exe))
        self.assertEqual(self.exe.read_bytes(), NEW)
        self.assertEqual(Path(str(self.exe) + ".old").read_bytes(), b"old")
        self.assertEqual(seen[-1], 1)
        updater.remove_old(str(self.exe))
        self.assertEqual([f.name for f in Path(self.folder.name).iterdir()], ["tool.exe"])

    def test_puts_the_old_one_back(self):
        """新版打不開（例如被防毒軟體刪掉）時，要有舊版可以用。"""
        for gone in (False, True):
            self.exe.write_bytes(b"old")
            updater.install(updater.check(self.api), lambda _: None, str(self.exe))
            if gone:
                self.exe.unlink()
            updater.put_back(str(self.exe))
            self.assertEqual({f.name: f.read_bytes() for f in Path(self.folder.name).iterdir()}, {"tool.exe": b"old"})

    def test_same_or_older_version_is_ignored(self):
        for tag in ("v" + updater.VERSION, "v0.9.9"):
            Server.tag = tag
            self.assertIsNone(updater.check(self.api))

    def test_does_not_depend_on_the_list_of_windows(self):
        """Windows 的憑證清單是空的時候，也要有自己帶的那一份。"""
        updater._trust.cache_clear()
        self.addCleanup(updater._trust.cache_clear)
        with mock.patch.object(updater.ssl.SSLContext, "load_default_certs"):
            self.assertGreater(len(updater._trust().get_ca_certs()), 100)

    def test_versions_compare_as_numbers(self):
        self.assertGreater(updater.as_tuple("v1.10.0"), updater.as_tuple("1.9.0"))

    def test_broken_download_keeps_the_old_one(self):
        info = {**updater.check(self.api), "sha256": "0" * 64}
        with self.assertRaises(OSError):
            updater.install(info, lambda _: None, str(self.exe))
        self.assertEqual(self.exe.read_bytes(), b"old")
        self.assertEqual([f.name for f in Path(self.folder.name).iterdir()], ["tool.exe"])


if __name__ == "__main__":
    unittest.main()
