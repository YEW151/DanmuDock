"""检查 GitHub 上的最新 Release（只检查、只提示，绝不静默安装）。

不依赖第三方库；网络错误统一转成带中文提示的 :class:`UpdateError`，
UI 层只负责展示，不需要理解 urllib 的异常层级。
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

GITHUB_REPO = "YEW151/DanmuDock"
REPO_URL = "https://github.com/YEW151/DanmuDock"
RELEASES_URL = REPO_URL + "/releases"
LATEST_API = "https://api.github.com/repos/YEW151/DanmuDock/releases/latest"
CHANGELOG_URL = REPO_URL + "/blob/main/CHANGELOG.md"

USER_AGENT = "DanmuDock"
ACCEPT_HEADER = "application/vnd.github+json"


class UpdateError(Exception):
    """检查更新失败；消息已是可以直接展示给用户的中文。"""


@dataclass
class UpdateInfo:
    """一个 GitHub Release 的展示信息。

    ``newer`` 表示它是否比当前运行版本新；为 False 时仍然带回
    notes，关于页可以显示“当前已是最新”以及本版更新日志。
    """

    version: str
    url: str = RELEASES_URL
    notes: str = ""
    published_at: str = ""
    newer: bool = False
    assets: list = field(default_factory=list)   # GitHub Release 的 assets 原样带回


def parse_version(text) -> tuple[int, ...]:
    """把 ``v0.6.1`` / ``0.6.1`` 解析成 ``(0, 6, 1)``。

    只接受可选前缀 v/V 加数字点分；无法识别时抛 ValueError。
    """
    raw = str(text or "").strip()
    if raw[:1] in ("v", "V"):
        raw = raw[1:]
    parts = raw.split(".")
    if not raw or any(not part.isdigit() for part in parts):
        raise ValueError("无法识别的版本号：%r" % (text,))
    return tuple(int(part) for part in parts)


def _as_tuple(value) -> tuple[int, ...]:
    if isinstance(value, str):
        return parse_version(value)
    if isinstance(value, (tuple, list)):
        try:
            return tuple(int(part) for part in value)
        except (TypeError, ValueError):
            raise ValueError("无法识别的版本号：%r" % (value,)) from None
    raise ValueError("无法识别的版本号：%r" % (value,))


def is_newer(current, latest) -> bool:
    """latest 是否严格新于 current；缺省段补 0（0.6 == 0.6.0）。"""
    a = _as_tuple(current)
    b = _as_tuple(latest)
    width = max(len(a), len(b))
    return b + (0,) * (width - len(b)) > a + (0,) * (width - len(a))


def _friendly_http_error(exc: urllib.error.HTTPError) -> str:
    code = getattr(exc, "code", None)
    if code == 404:
        return "暂无更新日志：GitHub 上还没有发布 Release（或仓库暂不可用）"
    if code == 403:
        return "检查更新失败：GitHub 接口访问受限（HTTP 403），请稍后再试"
    if code == 429:
        return "检查更新失败：请求过于频繁（HTTP 429），请稍后再试"
    if isinstance(code, int) and 500 <= code < 600:
        return "检查更新失败：GitHub 服务暂时不可用（HTTP %d）" % code
    return "检查更新失败：GitHub 返回 HTTP %s" % (code or "未知")


def check_latest(current_version: str, timeout: float = 5) -> UpdateInfo:
    """读取 latest release；无论是否更新都返回 UpdateInfo（带 newer）。

    网络不可用、HTTP 错误、响应不是合法 JSON 等都会抛 UpdateError。
    404（仓库/Release 还没建）也抛 UpdateError，消息以“暂无更新日志”开头。
    """
    try:
        current = parse_version(current_version)
    except ValueError as e:
        raise UpdateError(str(e)) from None

    request = urllib.request.Request(
        LATEST_API,
        headers={
            "User-Agent": "%s/%s" % (USER_AGENT, current_version),
            "Accept": ACCEPT_HEADER,
        },
    )
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
        try:
            raw = response.read()
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()
    except urllib.error.HTTPError as e:
        raise UpdateError(_friendly_http_error(e)) from None
    except (socket.timeout, TimeoutError):
        raise UpdateError("检查更新超时，请检查网络后重试") from None
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", None)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise UpdateError("检查更新超时，请检查网络后重试") from None
        detail = str(reason or e).strip()
        message = "检查更新失败：网络不可用或连接失败"
        if detail:
            message += "（%s）" % detail
        raise UpdateError(message) from None
    except OSError as e:
        raise UpdateError("检查更新失败：网络不可用或连接失败（%s）" % e) from None

    try:
        if isinstance(raw, (bytes, bytearray)):
            text = raw.decode("utf-8", "replace")
        else:
            text = str(raw or "")
        payload = json.loads(text)
    except (TypeError, ValueError, UnicodeError):
        raise UpdateError("检查更新失败：服务器返回的数据无法解析") from None
    if not isinstance(payload, dict):
        raise UpdateError("检查更新失败：服务器返回的数据格式不正确")

    tag = str(payload.get("tag_name") or "").strip()
    if not tag:
        raise UpdateError("检查更新失败：服务器没有返回版本号")
    try:
        latest = parse_version(tag)
    except ValueError:
        raise UpdateError("检查更新失败：服务器返回的版本号无法识别（%s）" % tag) from None

    notes = payload.get("body")
    assets = payload.get("assets")
    if not isinstance(assets, list):
        assets = []
    return UpdateInfo(
        version=".".join(str(part) for part in latest),
        url=str(payload.get("html_url") or RELEASES_URL),
        notes=str(notes) if notes else "",
        published_at=str(payload.get("published_at") or ""),
        newer=is_newer(current, latest),
        assets=[item for item in assets if isinstance(item, dict)],
    )


# ---- 下载与校验 ----------------------------------------------------------

DOWNLOAD_HOST = "github.com"
DOWNLOAD_PATH_PREFIX = "/YEW151/DanmuDock/releases/download/"
SUMS_NAME = "SHA256SUMS.txt"
SETUP_SUFFIX = "-setup.exe"
CHUNK_SIZE = 64 * 1024
DOWNLOAD_TIMEOUT = 30


def _assert_official(url) -> str:
    """下载地址只允许本仓库的 Release 资源，别的一律拒绝。

    要求 https + github.com + ``/YEW151/DanmuDock/releases/download/`` 前缀；
    重定向后的最终地址也走这里校验。
    """
    raw = str(url or "").strip()
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme != "https":
        raise UpdateError("拒绝下载：安装包地址不是 https（%s）" % (raw or "空"))
    host = (parts.hostname or "").lower()
    if host != DOWNLOAD_HOST:
        raise UpdateError("拒绝下载：安装包不在 %s 上（%s）" % (DOWNLOAD_HOST, raw))
    if not parts.path.startswith(DOWNLOAD_PATH_PREFIX):
        raise UpdateError("拒绝下载：不是本项目的 Release 资源（%s）" % raw)
    return raw


# GitHub Release 的下载会 302 到 CDN；这两个是 GitHub 自己的资产域名。
REDIRECT_HOSTS = ("github.com", "release-assets.githubusercontent.com",
                  "objects.githubusercontent.com")


def _assert_redirect_target(url) -> str:
    """重定向后的最终地址只允许 GitHub 自己的下载域。

    初始地址由 :func:`_assert_official` 限定为本仓库的 Release；这里再挡一次
    302，避免被带到任意主机（真实链路是 release-assets.githubusercontent.com）。
    """
    raw = str(url or "").strip()
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme != "https":
        raise UpdateError("拒绝下载：重定向后的地址不是 https（%s）"
                          % (raw or "空"))
    host = (parts.hostname or "").lower()
    if host not in REDIRECT_HOSTS:
        raise UpdateError("拒绝下载：重定向到了非 GitHub 主机（%s）" % raw)
    return raw


def parse_sha256sums(text) -> dict[str, str]:
    """解析 ``sha256sum`` 格式：``<64 位十六进制>  <文件名>``。

    坏行（空行、注释、字段不足、哈希不是 64 位十六进制）直接跳过；
    同名文件出现多次时保留第一条。
    """
    out: dict[str, str] = {}
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("\\"):
            continue
        fields = line.split(None, 1)
        if len(fields) != 2:
            continue
        digest = fields[0].strip().lower()
        name = fields[1].strip()
        if name.startswith("*"):          # 二进制模式标记
            name = name[1:].strip()
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            continue
        if not name or name in out:
            continue
        out[name] = digest
    return out


def _asset_urls(release_json, names) -> dict[str, str]:
    """从 Release JSON（或 assets 列表）里取指定文件名的下载地址。"""
    if isinstance(release_json, dict):
        assets = release_json.get("assets")
    else:
        assets = release_json
    if not isinstance(assets, list) or not assets:
        raise UpdateError("这个版本没有可下载的资源")
    wanted = list(names)
    found: dict[str, str] = {}
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or "").strip()
        if name in wanted and url and name not in found:
            found[name] = url
    missing = [name for name in wanted if name not in found]
    if missing:
        raise UpdateError("这个版本缺少必要文件：%s" % "、".join(missing))
    return found


def pick_setup_asset(release_json, version) -> tuple[str, str]:
    """挑出 ``DanmuDock-<version>-setup.exe``，返回 (下载地址, 文件名)。

    同时要求 Release 里有 SHA256SUMS.txt：没有校验清单就不下载。
    """
    name = "DanmuDock-%s%s" % (str(version or "").strip(), SETUP_SUFFIX)
    urls = _asset_urls(release_json, (name, SUMS_NAME))
    _assert_official(urls[SUMS_NAME])
    return _assert_official(urls[name]), name


def pick_sums_url(release_json) -> str:
    """挑出 SHA256SUMS.txt 的下载地址并做白名单校验。"""
    urls = _asset_urls(release_json, (SUMS_NAME,))
    return _assert_official(urls[SUMS_NAME])


def _drop_file(path: str) -> None:
    """删掉临时/损坏文件；删不掉也不影响给用户报错。"""
    try:
        os.unlink(path)
    except OSError:
        pass


def download(url: str, dest: str, progress=None, cancel=None,
             timeout: float = DOWNLOAD_TIMEOUT) -> str:
    """流式下载到 ``dest``：先写 ``.part``，完整收完才 os.replace。

    中途失败或取消会删掉 ``.part``，不留半个安装包；``progress(percent)``
    只在服务器给了 Content-Length 时回调。
    """
    _assert_official(url)
    dest = os.path.abspath(dest)
    folder = os.path.dirname(dest)
    if folder:
        os.makedirs(folder, exist_ok=True)
    part = dest + ".part"
    _drop_file(part)
    done = 0
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "%s/%s" % (USER_AGENT, "download")})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final = url
            geturl = getattr(response, "geturl", None)
            if callable(geturl):
                final = geturl() or url
            _assert_redirect_target(final)   # 重定向后的最终地址也要在 GitHub 域内
            headers = getattr(response, "headers", None)
            length = 0
            if headers is not None:
                try:
                    length = int(headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    length = 0
            with open(part, "wb") as f:
                while True:
                    if cancel is not None and cancel():
                        raise UpdateError("下载已取消")
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if progress is not None and length > 0:
                        progress(min(100, int(done * 100 / length)))
        if done <= 0:
            raise UpdateError("下载失败：安装包是空的")
        os.replace(part, dest)
        if progress is not None:
            progress(100)
        return dest
    except UpdateError:
        _drop_file(part)
        raise
    except urllib.error.HTTPError as e:
        _drop_file(part)
        code = getattr(e, "code", None)
        raise UpdateError("下载失败：GitHub 返回 HTTP %s" % (code or "未知")) from None
    except (socket.timeout, TimeoutError):
        _drop_file(part)
        raise UpdateError("下载超时，请检查网络后重试") from None
    except urllib.error.URLError as e:
        _drop_file(part)
        reason = str(getattr(e, "reason", None) or e).strip()
        raise UpdateError("下载失败：网络不可用或连接失败（%s）"
                          % (reason or "未知")) from None
    except OSError as e:
        _drop_file(part)
        raise UpdateError("下载失败：写入文件出错（%s）" % e) from None


def verify_sha256(path: str, expected: str) -> bool:
    """流式算整个文件的 sha256（不整文件读进内存）。

    不一致时删掉该文件并抛 UpdateError：损坏的安装包不能留着。
    """
    want = str(expected or "").strip().lower()
    if len(want) != 64 or any(c not in "0123456789abcdef" for c in want):
        raise UpdateError("校验失败：SHA256SUMS.txt 里的校验值不合法")
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError as e:
        raise UpdateError("校验失败：读不到安装包（%s）" % e) from None
    if digest.hexdigest() != want:
        _drop_file(path)
        raise UpdateError("校验失败：安装包已损坏，已删除，请重试")
    return True


def fetch_sums(url: str, timeout: float = 10) -> dict[str, str]:
    """下载 SHA256SUMS.txt 并解析成 ``{文件名: sha256}``。"""
    _assert_official(url)
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "%s/%s" % (USER_AGENT, "sums")})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final = url
            geturl = getattr(response, "geturl", None)
            if callable(geturl):
                final = geturl() or url
            _assert_redirect_target(final)
            raw = response.read(256 * 1024)       # 清单很小，读这么多足够
    except urllib.error.HTTPError as e:
        raise UpdateError("下载校验清单失败：GitHub 返回 HTTP %s"
                          % (getattr(e, "code", None) or "未知")) from None
    except (socket.timeout, TimeoutError):
        raise UpdateError("下载校验清单超时，请检查网络后重试") from None
    except urllib.error.URLError as e:
        reason = str(getattr(e, "reason", None) or e).strip()
        raise UpdateError("下载校验清单失败：网络不可用（%s）"
                          % (reason or "未知")) from None
    sums = parse_sha256sums(raw.decode("utf-8", "replace"))
    if not sums:
        raise UpdateError("校验清单是空的或格式不对")
    return sums
