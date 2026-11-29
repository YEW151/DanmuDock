"""剪贴板监听 + 本地 HTTP（127.0.0.1 + token）+ 油猴接口。

HTTP 只绑回环地址；任何导入请求都必须带 token，且目标必须是 B 站地址。
真正的解析/加载不在这里做，通过 ``on_import(target)`` 交给 ``helper.app``。
"""

from __future__ import annotations

import hmac
import json
import logging
import threading
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from core.resolver import ResolveError, parse_target

from . import __version__

logger = logging.getLogger("bili.helper.bridge")

MAX_BODY = 8192
APP_NAME = "DanmuDock"
BILI_HOSTS = ("bilibili.com", "b23.tv")


def extract_target(text: str | None) -> str | None:
    """从任意文本里取第一个 B 站目标；不是 B 站返回 None。"""
    if not text or not isinstance(text, str):
        return None
    try:
        kind, value = parse_target(text)
    except ResolveError:
        return None
    if kind == "url":
        host = (urllib.parse.urlsplit(value).hostname or "").lower()
        if not any(host == h or host.endswith("." + h) for h in BILI_HOSTS):
            return None
    return value


class ClipboardWatcher:
    """轮询剪贴板；同一个目标只回调一次，读失败静默跳过。"""

    def __init__(self, reader: Callable[[], str],
                 on_target: Callable[[str], None], interval: float = 1.0):
        self.reader = reader
        self.on_target = on_target
        self.interval = max(0.2, float(interval))
        self._last: str | None = None

    def poll_once(self) -> str | None:
        try:
            raw = self.reader()
        except Exception:
            return None
        target = extract_target(raw if isinstance(raw, str) else None)
        if not target or target == self._last:
            return None
        self._last = target
        try:
            self.on_target(target)
        except Exception:
            logger.exception("clipboard callback failed")
        return target

    def reset(self) -> None:
        self._last = None


@dataclass
class HttpResult:
    status: int
    payload: dict
    content_type: str = "application/json; charset=utf-8"


def _error(status: int, message: str) -> HttpResult:
    return HttpResult(status, {"ok": False, "error": message})


class BridgeHandler:
    """纯逻辑层：不碰 socket，方便单测。"""

    def __init__(self, token: str, on_import: Callable[[str], None],
                 version: str = __version__, max_body: int = MAX_BODY):
        if not token:
            raise ValueError("本地 HTTP 需要 token")
        self.token = token
        self.on_import = on_import
        self.version = version
        self.max_body = max_body
        self.port = 0

    def health(self) -> HttpResult:
        return HttpResult(200, {"ok": True, "app": APP_NAME,
                                "version": self.version, "port": self.port})

    def handle(self, method: str, raw_path: str, headers: dict | None = None,
               body: bytes = b"") -> HttpResult:
        method = (method or "").upper()
        headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        sp = urllib.parse.urlsplit(raw_path or "/")
        route = sp.path
        query = urllib.parse.parse_qs(sp.query)

        if route == "/api/health":
            if method not in ("GET", "HEAD"):
                return _error(405, "只支持 GET")
            return self.health()

        if route != "/api/import":
            return _error(404, "没有这个接口")
        if method != "POST":
            return _error(405, "只支持 POST")
        if len(body) > self.max_body:
            return _error(413, "请求体太大")

        token = headers.get("x-bili-token") or (query.get("token") or [""])[0]
        if token and not self._token_ok(token):
            return _error(403, "token 不正确")

        payload: dict = {}
        text_body = ""
        if body:
            try:
                parsed = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                text_body = body.decode("utf-8", "replace").strip()
            else:
                if isinstance(parsed, dict):
                    payload = parsed
                else:
                    return _error(400, "请求体必须是 JSON 对象")
            if not token:
                token = str(payload.get("token") or "")
        if not token or not self._token_ok(token):
            return _error(403, "token 不正确")

        raw_target = (payload.get("target") or payload.get("url")
                      or payload.get("text") or text_body)
        target = extract_target(str(raw_target or ""))
        if not target:
            return _error(400, "不是 B 站链接 / BV 号")
        try:
            self.on_import(target)
        except Exception:
            logger.exception("import callback failed")
            return _error(500, "导入失败，详情见小助手日志")
        return HttpResult(200, {"ok": True, "target": target})

    def _token_ok(self, token: str) -> bool:
        # 用 bytes 比较，避免非 ASCII 的查询参数让 compare_digest 抛 TypeError
        return hmac.compare_digest(str(token).encode("utf-8"),
                                   str(self.token).encode("utf-8"))


def _make_handler(bridge: BridgeHandler):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler 约定
            self._dispatch("GET")

        def do_POST(self):  # noqa: N802
            self._dispatch("POST")

        def _dispatch(self, method: str) -> None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                length = 0
            length = max(0, length)
            if length > bridge.max_body:
                self.close_connection = True
                result = _error(413, "请求体太大")
            else:
                body = self.rfile.read(length) if length > 0 else b""
                result = bridge.handle(method, self.path, dict(self.headers.items()), body)
            data = json.dumps(result.payload, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(result.status)
                self.send_header("Content-Type", result.content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, fmt, *args):  # noqa: A003 - 基类签名
            logger.debug("%s - %s", self.address_string(), fmt % args)

    return Handler


class LocalBridge:
    """只绑 ``127.0.0.1`` 的小型 HTTP 服务。"""

    def __init__(self, token: str, on_import: Callable[[str], None],
                 port: int = 0, host: str = "127.0.0.1",
                 version: str = __version__):
        if host != "127.0.0.1":
            raise ValueError("本地 HTTP 只允许绑定 127.0.0.1")
        self.host = host
        self.port = int(port or 0)
        self.handler = BridgeHandler(token, on_import, version=version)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return "http://%s:%d" % (self.host, self.port)

    def start(self, port: int | None = None) -> int:
        if self._server is not None:
            return self.port
        bind_port = self.port if port is None else int(port)
        server = ThreadingHTTPServer((self.host, bind_port), _make_handler(self.handler))
        server.daemon_threads = True
        self._server = server
        self.port = server.server_address[1]
        self.handler.port = self.port
        self._thread = threading.Thread(target=server.serve_forever,
                                        name="bili-http", daemon=True)
        self._thread.start()
        logger.info("本地 HTTP 已启动：%s", self.url)
        return self.port

    def stop(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.shutdown()
            server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        logger.info("本地 HTTP 已停止")

