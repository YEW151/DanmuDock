"""检查 GitHub 上的最新 Release（只检查、只提示，绝不静默安装）。

不依赖第三方库；网络错误统一转成带中文提示的 :class:`UpdateError`，
UI 层只负责展示，不需要理解 urllib 的异常层级。
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass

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
    return UpdateInfo(
        version=".".join(str(part) for part in latest),
        url=str(payload.get("html_url") or RELEASES_URL),
        notes=str(notes) if notes else "",
        published_at=str(payload.get("published_at") or ""),
        newer=is_newer(current, latest),
    )
