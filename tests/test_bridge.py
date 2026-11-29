"""helper.bridge 单测：目标识别、剪贴板去重、本地 HTTP 鉴权（不绑端口）。"""

import logging
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
logging.disable(logging.CRITICAL)

from helper.bridge import (  # noqa: E402
    BridgeHandler, ClipboardWatcher, LocalBridge, extract_target,
)

TOKEN = "test-token-123"


class ExtractTest(unittest.TestCase):
    def test_bv_and_av(self):
        self.assertEqual(extract_target("BV1GJ411x7h7"), "BV1GJ411x7h7")
        self.assertEqual(extract_target("av170001"), "av170001")

    def test_url_and_share_text(self):
        url = "https://www.bilibili.com/video/BV1GJ411x7h7?p=2"
        self.assertEqual(extract_target(url), url)
        self.assertEqual(extract_target("【分享】 " + url + " 复制打开"), url)

    def test_b23(self):
        self.assertEqual(extract_target("https://b23.tv/abc123"), "https://b23.tv/abc123")
        self.assertEqual(extract_target("b23.tv/abc123 复制"), "https://b23.tv/abc123")

    def test_rejects_foreign_and_garbage(self):
        self.assertIsNone(extract_target("https://example.com/video/BV1GJ411x7h7"))
        self.assertIsNone(extract_target("这不是链接"))
        self.assertIsNone(extract_target(""))
        self.assertIsNone(extract_target(None))


class ClipboardTest(unittest.TestCase):
    def test_dedupe_same_target(self):
        seen = []
        watcher = ClipboardWatcher(lambda: "BV1GJ411x7h7",
                                   seen.append)
        self.assertEqual(watcher.poll_once(), "BV1GJ411x7h7")
        self.assertIsNone(watcher.poll_once())
        watcher.reset()
        self.assertEqual(watcher.poll_once(), "BV1GJ411x7h7")
        self.assertEqual(seen, ["BV1GJ411x7h7", "BV1GJ411x7h7"])

    def test_ignore_non_bili(self):
        seen = []
        watcher = ClipboardWatcher(lambda: "hello", seen.append)
        self.assertIsNone(watcher.poll_once())
        self.assertEqual(seen, [])

    def test_reader_exception_silent(self):
        def boom():
            raise RuntimeError("no clipboard")
        watcher = ClipboardWatcher(boom, lambda t: None)
        self.assertIsNone(watcher.poll_once())


class BridgeHandlerTest(unittest.TestCase):
    def setUp(self):
        self.imports = []
        self.handler = BridgeHandler(TOKEN, self.imports.append)

    def post(self, body=b"", headers=None, path="/api/import", method="POST"):
        return self.handler.handle(method, path, headers or {}, body)

    def test_health_no_token(self):
        res = self.handler.handle("GET", "/api/health")
        self.assertEqual(res.status, 200)
        self.assertTrue(res.payload["ok"])
        self.assertEqual(res.payload["port"], 0)

    def test_import_header_token(self):
        body = b'{"target": "BV1GJ411x7h7"}'
        res = self.post(body, {"X-Bili-Token": TOKEN})
        self.assertEqual(res.status, 200)
        self.assertEqual(res.payload["target"], "BV1GJ411x7h7")
        self.assertEqual(self.imports, ["BV1GJ411x7h7"])

    def test_import_body_token(self):
        body = b'{"target": "av170001", "token": "' + TOKEN.encode() + b'"}'
        self.assertEqual(self.post(body).status, 200)

    def test_import_query_token(self):
        body = b'{"target": "BV1GJ411x7h7"}'
        self.assertEqual(self.post(body, path="/api/import?token=" + TOKEN).status, 200)

    def test_import_plain_text(self):
        res = self.post(b"https://www.bilibili.com/video/BV1GJ411x7h7",
                        {"X-Bili-Token": TOKEN})
        self.assertEqual(res.status, 200)
        self.assertEqual(res.payload["target"],
                         "https://www.bilibili.com/video/BV1GJ411x7h7")

    def test_bad_token(self):
        res = self.post(b'{"target": "BV1GJ411x7h7"}', {"X-Bili-Token": "wrong"})
        self.assertEqual(res.status, 403)
        self.assertEqual(self.imports, [])

    def test_missing_token(self):
        res = self.post(b'{"target": "BV1GJ411x7h7"}')
        self.assertEqual(res.status, 403)

    def test_non_ascii_token_rejected(self):
        res = self.post(b'{"target": "BV1GJ411x7h7"}', {"X-Bili-Token": "令牌"})
        self.assertEqual(res.status, 403)

    def test_invalid_target(self):
        res = self.post(b'{"target": "https://example.com/x"}',
                        {"X-Bili-Token": TOKEN})
        self.assertEqual(res.status, 400)
        self.assertEqual(self.imports, [])

    def test_wrong_method(self):
        self.assertEqual(self.post(method="GET").status, 405)

    def test_unknown_path(self):
        self.assertEqual(self.post(path="/api/nope").status, 404)

    def test_body_too_large(self):
        res = self.post(b"x" * 9000, {"X-Bili-Token": TOKEN})
        self.assertEqual(res.status, 413)

    def test_not_object_json(self):
        res = self.post(b"[1,2]", {"X-Bili-Token": TOKEN})
        self.assertEqual(res.status, 400)

    def test_callback_error_returns_500(self):
        def boom(_target):
            raise RuntimeError("load failed")
        handler = BridgeHandler(TOKEN, boom)
        res = handler.handle("POST", "/api/import", {"X-Bili-Token": TOKEN},
                             b'{"target": "BV1GJ411x7h7"}')
        self.assertEqual(res.status, 500)

    def test_token_required_at_construction(self):
        with self.assertRaises(ValueError):
            BridgeHandler("", lambda t: None)

    def test_local_bridge_only_loopback(self):
        with self.assertRaises(ValueError):
            LocalBridge(TOKEN, lambda t: None, host="0.0.0.0")
        bridge = LocalBridge(TOKEN, lambda t: None, port=18920)
        self.assertEqual(bridge.url, "http://127.0.0.1:18920")


if __name__ == "__main__":
    unittest.main()
