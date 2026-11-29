"""helper.update 单测：版本解析/比较、Release 解析、错误映射。

全部走 mock，不联网。
"""

import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from helper.update import (  # noqa: E402
    GITHUB_REPO, LATEST_API, RELEASES_URL, REPO_URL, UpdateError, UpdateInfo,
    check_latest, is_newer, parse_version,
)


class _Response:
    def __init__(self, payload):
        if isinstance(payload, bytes):
            self.body = payload
        else:
            self.body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ConstantsTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(GITHUB_REPO, "YEW151/DanmuDock")
        self.assertEqual(REPO_URL, "https://github.com/YEW151/DanmuDock")
        self.assertEqual(RELEASES_URL, REPO_URL + "/releases")
        self.assertEqual(
            LATEST_API,
            "https://api.github.com/repos/YEW151/DanmuDock/releases/latest")


class ParseVersionTest(unittest.TestCase):
    def test_accepts_v_prefix_and_plain(self):
        self.assertEqual(parse_version("v0.6.1"), (0, 6, 1))
        self.assertEqual(parse_version("0.6.1"), (0, 6, 1))
        self.assertEqual(parse_version(" V1.2 "), (1, 2))
        self.assertEqual(parse_version("1"), (1,))

    def test_rejects_garbage(self):
        for bad in ("", None, "v", "abc", "1.2.x", "v0.6.1-beta", ".1", "1..2"):
            with self.assertRaises(ValueError, msg=bad):
                parse_version(bad)


class IsNewerTest(unittest.TestCase):
    def test_compare(self):
        self.assertTrue(is_newer("0.6.1", "0.6.2"))
        self.assertTrue(is_newer("v0.6.1", "v0.7.0"))
        self.assertTrue(is_newer("0.9", "0.10"))
        self.assertFalse(is_newer("0.6.1", "0.6.1"))
        self.assertFalse(is_newer("0.6.2", "0.6.1"))
        self.assertFalse(is_newer("0.6", "0.6.0"))
        self.assertFalse(is_newer("0.6.0", "0.6"))
        self.assertTrue(is_newer("0.5.9", "0.6"))
        self.assertTrue(is_newer("0.6.1", "0.6.1.1"))  # 4 段可比较

    def test_accepts_tuples(self):
        self.assertTrue(is_newer((0, 6, 1), (0, 6, 2)))
        self.assertFalse(is_newer((0, 6, 1), (0, 6, 1)))

    def test_invalid_raises(self):
        with self.assertRaises(ValueError):
            is_newer("bad", "0.6.1")


class CheckLatestTest(unittest.TestCase):
    def _release(self, **overrides):
        data = {
            "tag_name": "v0.6.2",
            "html_url": "https://github.com/YEW151/DanmuDock/releases/tag/v0.6.2",
            "body": "## 修复\n- 一些修复",
            "published_at": "2026-11-30T00:00:00Z",
        }
        data.update(overrides)
        return data

    def test_newer_release(self):
        with mock.patch("urllib.request.urlopen",
                        return_value=_Response(self._release())) as op:
            info = check_latest("0.6.1", timeout=3)
        self.assertIsInstance(info, UpdateInfo)
        self.assertEqual(info.version, "0.6.2")
        self.assertTrue(info.newer)
        self.assertEqual(info.notes, "## 修复\n- 一些修复")
        self.assertEqual(info.published_at, "2026-11-30T00:00:00Z")
        self.assertIn("/releases/tag/v0.6.2", info.url)
        request = op.call_args.args[0]
        self.assertEqual(request.full_url, LATEST_API)
        self.assertEqual(request.get_header("User-agent"), "DanmuDock/0.6.1")
        self.assertEqual(request.get_header("Accept"),
                         "application/vnd.github+json")
        self.assertEqual(op.call_args.kwargs["timeout"], 3)

    def test_up_to_date_returns_info_with_newer_false(self):
        with mock.patch("urllib.request.urlopen",
                        return_value=_Response(self._release(
                            tag_name="v0.6.1", body="当前版本日志"))):
            info = check_latest("0.6.1")
        self.assertFalse(info.newer)
        self.assertEqual(info.version, "0.6.1")
        self.assertEqual(info.notes, "当前版本日志")

    def test_empty_notes_and_missing_url_fallback(self):
        with mock.patch("urllib.request.urlopen",
                        return_value=_Response(self._release(body="",
                                                             html_url=""))):
            info = check_latest("0.6.1")
        self.assertEqual(info.notes, "")
        self.assertEqual(info.url, RELEASES_URL)

    def test_markdown_and_none_body_kept_as_text(self):
        with mock.patch("urllib.request.urlopen",
                        return_value=_Response(self._release(body=None))):
            info = check_latest("0.6.1")
        self.assertEqual(info.notes, "")
        with mock.patch("urllib.request.urlopen",
                        return_value=_Response(self._release(
                            body="**加粗**\n[链接](https://example.com)"))):
            info = check_latest("0.6.1")
        self.assertIn("**加粗**", info.notes)

    def test_404_is_friendly(self):
        err = urllib.error.HTTPError(LATEST_API, 404, "Not Found", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(UpdateError) as ctx:
                check_latest("0.6.1")
        self.assertIn("暂无更新日志", str(ctx.exception))

    def test_http_500_is_friendly(self):
        err = urllib.error.HTTPError(LATEST_API, 500, "Server Error", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(UpdateError) as ctx:
                check_latest("0.6.1")
        self.assertIn("GitHub 服务暂时不可用", str(ctx.exception))

    def test_http_403_is_friendly(self):
        err = urllib.error.HTTPError(LATEST_API, 403, "Forbidden", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(UpdateError) as ctx:
                check_latest("0.6.1")
        self.assertIn("访问受限", str(ctx.exception))

    def test_url_error_is_friendly(self):
        err = urllib.error.URLError("name resolution failed")
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(UpdateError) as ctx:
                check_latest("0.6.1")
        message = str(ctx.exception)
        self.assertIn("网络不可用", message)
        self.assertIn("name resolution failed", message)

    def test_timeout_is_friendly(self):
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError):
            with self.assertRaises(UpdateError) as ctx:
                check_latest("0.6.1")
        self.assertIn("超时", str(ctx.exception))

    def test_bad_json_is_friendly(self):
        with mock.patch("urllib.request.urlopen",
                        return_value=_Response(b"<html>oops</html>")):
            with self.assertRaises(UpdateError) as ctx:
                check_latest("0.6.1")
        self.assertIn("无法解析", str(ctx.exception))

    def test_missing_tag_is_friendly(self):
        with mock.patch("urllib.request.urlopen",
                        return_value=_Response({"body": "x"})):
            with self.assertRaises(UpdateError) as ctx:
                check_latest("0.6.1")
        self.assertIn("没有返回版本号", str(ctx.exception))

    def test_bad_current_version(self):
        with self.assertRaises(UpdateError):
            check_latest("not-a-version")


if __name__ == "__main__":
    unittest.main()
