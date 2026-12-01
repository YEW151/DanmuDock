"""helper.update 的下载/校验单测：sha256sums 解析、资产挑选、URL 白名单。

全部走 mock，不联网；只在自己建的临时目录里写文件。
"""

import hashlib
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from helper.update import (  # noqa: E402
    SUMS_NAME, UpdateError, _assert_official, download, fetch_sums,
    parse_sha256sums, pick_setup_asset, pick_sums_url, verify_sha256,
)

EXE = "DanmuDock-0.7.1-setup.exe"
BASE = "https://github.com/YEW151/DanmuDock/releases/download/v0.7.1/"
EXE_URL = BASE + EXE
SUMS_URL = BASE + SUMS_NAME
GOOD = "a" * 64


class _Body:
    """假的 urlopen 响应：可指定最终地址与 Content-Length。"""

    def __init__(self, body, url=EXE_URL):
        self.body = body
        self.url = url
        self.headers = {"Content-Length": str(len(body))}

    def read(self, size=-1):
        if size is None or size < 0:
            chunk, self.body = self.body, b""
            return chunk
        chunk, self.body = self.body[:size], self.body[size:]
        return chunk

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _release(**extra):
    items = [
        {"name": EXE, "browser_download_url": EXE_URL},
        {"name": SUMS_NAME, "browser_download_url": SUMS_URL},
    ]
    items.extend(extra.values())
    return {"assets": items}


class Sha256SumsTest(unittest.TestCase):
    def test_parses_normal_lines(self):
        text = "%s  %s\n%s *other.exe\n" % (GOOD, EXE, "b" * 64)
        sums = parse_sha256sums(text)
        self.assertEqual(sums[EXE], GOOD)
        self.assertEqual(sums["other.exe"], "b" * 64)   # * 二进制标记被去掉

    def test_skips_broken_lines(self):
        text = "\n".join([
            "",
            "   ",
            "# 注释",
            "\\hash  file",
            "只有一列",
            "c" * 63,                        # 哈希不够长
            "%s  bad.exe" % ("z" * 64),       # 不是十六进制
            "%s  %s" % (GOOD, EXE),
        ])
        self.assertEqual(parse_sha256sums(text), {EXE: GOOD})

    def test_first_duplicate_wins(self):
        text = "%s  dup.exe\n%s  dup.exe\n" % ("1" * 64, "2" * 64)
        self.assertEqual(parse_sha256sums(text), {"dup.exe": "1" * 64})

    def test_empty_text(self):
        self.assertEqual(parse_sha256sums(""), {})
        self.assertEqual(parse_sha256sums(None), {})


class OfficialUrlTest(unittest.TestCase):
    def test_accepts_release_asset(self):
        self.assertEqual(_assert_official(EXE_URL), EXE_URL)

    def test_rejects_http(self):
        with self.assertRaises(UpdateError):
            _assert_official("http://github.com/YEW151/DanmuDock/releases/"
                             "download/v0.7.1/%s" % EXE)

    def test_rejects_other_host(self):
        with self.assertRaises(UpdateError):
            _assert_official("https://evil.example.com/YEW151/DanmuDock/"
                             "releases/download/v0.7.1/%s" % EXE)

    def test_rejects_other_path(self):
        with self.assertRaises(UpdateError):
            _assert_official("https://github.com/other/repo/releases/"
                             "download/v0.7.1/a.exe")

    def test_rejects_empty(self):
        with self.assertRaises(UpdateError):
            _assert_official("")


class PickAssetTest(unittest.TestCase):
    def test_picks_setup_and_sums(self):
        url, name = pick_setup_asset(_release(), "0.7.1")
        self.assertEqual(name, EXE)
        self.assertEqual(url, EXE_URL)
        self.assertEqual(pick_sums_url(_release()), SUMS_URL)

    def test_missing_setup(self):
        payload = {"assets": [{"name": SUMS_NAME,
                               "browser_download_url": SUMS_URL}]}
        with self.assertRaises(UpdateError) as ctx:
            pick_setup_asset(payload, "0.7.1")
        self.assertIn("缺少必要文件", str(ctx.exception))

    def test_missing_sums(self):
        payload = {"assets": [{"name": EXE,
                               "browser_download_url": EXE_URL}]}
        with self.assertRaises(UpdateError):
            pick_setup_asset(payload, "0.7.1")
        with self.assertRaises(UpdateError):
            pick_sums_url(payload)

    def test_rejects_foreign_download_url(self):
        payload = {"assets": [
            {"name": EXE, "browser_download_url": "https://evil/a.exe"},
            {"name": SUMS_NAME, "browser_download_url": SUMS_URL},
        ]}
        with self.assertRaises(UpdateError):
            pick_setup_asset(payload, "0.7.1")

    def test_empty_assets(self):
        with self.assertRaises(UpdateError):
            pick_setup_asset({"assets": []}, "0.7.1")
        with self.assertRaises(UpdateError):
            pick_setup_asset({}, "0.7.1")


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.dest = os.path.join(self.dir.name, EXE)

    def test_writes_file_and_reports_progress(self):
        body = b"x" * 1000
        seen = []
        with mock.patch("urllib.request.urlopen", return_value=_Body(body)):
            path = download(EXE_URL, self.dest, progress=seen.append)
        self.assertEqual(path, os.path.abspath(self.dest))
        self.assertEqual(Path(self.dest).read_bytes(), body)
        self.assertFalse(os.path.exists(self.dest + ".part"))
        self.assertEqual(seen[-1], 100)
        self.assertTrue(all(0 <= v <= 100 for v in seen))

    def test_cancel_removes_part_file(self):
        with mock.patch("urllib.request.urlopen", return_value=_Body(b"y" * 200)):
            with self.assertRaises(UpdateError) as ctx:
                download(EXE_URL, self.dest, cancel=lambda: True)
        self.assertIn("已取消", str(ctx.exception))
        self.assertFalse(os.path.exists(self.dest))
        self.assertFalse(os.path.exists(self.dest + ".part"))

    def test_http_error_is_friendly(self):
        err = urllib.error.HTTPError(EXE_URL, 404, "Not Found", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(UpdateError) as ctx:
                download(EXE_URL, self.dest)
        self.assertIn("HTTP 404", str(ctx.exception))
        self.assertFalse(os.path.exists(self.dest + ".part"))

    def test_empty_body_rejected(self):
        with mock.patch("urllib.request.urlopen", return_value=_Body(b"")):
            with self.assertRaises(UpdateError) as ctx:
                download(EXE_URL, self.dest)
        self.assertIn("空的", str(ctx.exception))
        self.assertFalse(os.path.exists(self.dest))

    def test_redirect_to_foreign_host_rejected(self):
        with mock.patch("urllib.request.urlopen",
                        return_value=_Body(b"z" * 10, url="https://evil/x.exe")):
            with self.assertRaises(UpdateError) as ctx:
                download(EXE_URL, self.dest)
        self.assertIn("拒绝下载", str(ctx.exception))
        self.assertFalse(os.path.exists(self.dest))

    def test_redirect_to_github_cdn_allowed(self):
        # 真实链路：github.com 302 到 release-assets.githubusercontent.com
        cdn = ("https://release-assets.githubusercontent.com/"
               "github-production-release-asset/1/2?fn=" + EXE)
        with mock.patch("urllib.request.urlopen",
                        return_value=_Body(b"z" * 10, url=cdn)):
            path = download(EXE_URL, self.dest)
        self.assertEqual(path, os.path.abspath(self.dest))
        with open(self.dest, "rb") as f:
            self.assertEqual(f.read(), b"z" * 10)

    def test_network_error_is_friendly(self):
        with mock.patch("urllib.request.urlopen",
                        side_effect=urllib.error.URLError("boom")):
            with self.assertRaises(UpdateError) as ctx:
                download(EXE_URL, self.dest)
        self.assertIn("网络", str(ctx.exception))

    def test_foreign_url_rejected_before_network(self):
        with mock.patch("urllib.request.urlopen") as op:
            with self.assertRaises(UpdateError):
                download("https://evil/x.exe", self.dest)
        self.assertFalse(op.called)


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, EXE)

    def _write(self, data=b"payload"):
        Path(self.path).write_bytes(data)
        return self.path

    def test_ok_keeps_file(self):
        path = self._write(b"payload")
        want = hashlib.sha256(b"payload").hexdigest()
        self.assertTrue(verify_sha256(path, want))
        self.assertTrue(os.path.exists(path))

    def test_mismatch_deletes_file(self):
        path = self._write(b"payload")
        with self.assertRaises(UpdateError) as ctx:
            verify_sha256(path, "d" * 64)
        self.assertIn("已删除", str(ctx.exception))
        self.assertFalse(os.path.exists(path))

    def test_bad_expected_hash(self):
        path = self._write(b"payload")
        for bad in ("", "abc", "z" * 64, GOOD[:-1]):
            with self.assertRaises(UpdateError, msg=bad):
                verify_sha256(path, bad)
        self.assertTrue(os.path.exists(path))     # 格式不合法不动文件

    def test_missing_file(self):
        with self.assertRaises(UpdateError) as ctx:
            verify_sha256(self.path, GOOD)
        self.assertIn("读不到安装包", str(ctx.exception))


class FetchSumsTest(unittest.TestCase):
    def test_parses(self):
        text = ("%s  %s\n" % (GOOD, EXE)).encode("utf-8")
        with mock.patch("urllib.request.urlopen",
                        return_value=_Body(text, url=SUMS_URL)):
            self.assertEqual(fetch_sums(SUMS_URL), {EXE: GOOD})

    def test_empty_sums_rejected(self):
        with mock.patch("urllib.request.urlopen",
                        return_value=_Body(b"", url=SUMS_URL)):
            with self.assertRaises(UpdateError):
                fetch_sums(SUMS_URL)

    def test_http_error(self):
        err = urllib.error.HTTPError(SUMS_URL, 403, "Forbidden", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(UpdateError) as ctx:
                fetch_sums(SUMS_URL)
        self.assertIn("校验清单", str(ctx.exception))

    def test_rejects_foreign_url(self):
        with self.assertRaises(UpdateError):
            fetch_sums("https://evil/SHA256SUMS.txt")

    def test_redirect_to_github_cdn_allowed(self):
        body = ("%s  %s\n" % ("a" * 64, SUMS_NAME)).encode()
        cdn = "https://release-assets.githubusercontent.com/x?sig=1"
        with mock.patch("urllib.request.urlopen",
                        return_value=_Body(body, url=cdn)):
            sums = fetch_sums(SUMS_URL)
        self.assertEqual(sums[SUMS_NAME], "a" * 64)


if __name__ == "__main__":
    unittest.main()