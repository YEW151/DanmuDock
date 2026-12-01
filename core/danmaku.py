"""弹幕获取与解析：XML + seg.so 双通道，纯标准库。

- ``fetch_xml`` / ``parse_xml``：``comment.bilibili.com/{cid}.xml``（gzip/zlib/deflate）。
- ``fetch_seg`` / ``parse_seg``：``x/v2/dm/web/seg.so``，手写 varint 解 protobuf。
- ``merge``：按 dmid 去重，XML 优先；``collect``：两边都拉再合并。

接口结论见 ``docs/research/danmaku2/bili/REPORT.md`` §5。
"""

from __future__ import annotations

import gzip
import json
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field

from .resolver import HttpClient

XML_URL = "https://comment.bilibili.com/%d.xml"
SEG_URL = "https://api.bilibili.com/x/v2/dm/web/seg.so?type=1&oid=%d&segment_index=%d"


class DanmakuError(Exception):
    """弹幕请求/解析失败。"""


@dataclass
class Danmaku:
    time: float
    mode: int
    size: int
    color: int
    text: str
    dmid: str = ""
    user: str = ""      # 用户哈希：XML p[6] / seg 字段 6（midHash）


@dataclass
class Collected:
    danmakus: list[Danmaku] = field(default_factory=list)
    xml_count: int = 0
    seg_count: int = 0
    # seg 分段容错：失败/坏段计数与明细（不阻断主流程，供日志与诊断用）
    seg_failed: int = 0
    seg_bad: int = 0
    seg_errors: list[str] = field(default_factory=list)

    @property
    def seg_degraded(self) -> bool:
        return bool(self.seg_failed or self.seg_bad)


def _decompress(raw: bytes) -> bytes:
    """XML 可能 gzip / zlib / 裸 deflate。"""
    if raw[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(raw)
        except OSError:
            return raw
    if raw[:1] == b"x":
        try:
            return zlib.decompress(raw)
        except zlib.error:
            pass
    try:
        return zlib.decompress(raw, -15)
    except zlib.error:
        return raw


def parse_xml(raw: bytes) -> list[Danmaku]:
    raw = _decompress(raw)
    if raw.lstrip()[:1] != b"<":
        raise DanmakuError("弹幕 XML 不是 XML（可能被风控）：%s" % raw[:80])
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise DanmakuError("解析弹幕 XML 失败：%s" % e) from None
    if root.tag != "i":
        raise DanmakuError("弹幕 XML 根节点不是 <i>，可能被风控：%s" % raw[:120])
    out: list[Danmaku] = []
    for d in root.findall("d"):
        ps = (d.get("p") or "").split(",")
        if len(ps) < 4:
            continue
        try:
            t, mode, size, color = float(ps[0]), int(ps[1]), int(ps[2]), int(ps[3])
        except ValueError:
            continue
        text = (d.text or "").strip()
        if not text:
            continue
        user = ps[6] if len(ps) > 6 else ""
        dmid = ps[7] if len(ps) > 7 else ""
        out.append(Danmaku(t, mode, size, color, text, dmid, user))
    return out


def fetch_xml(cid: int, http: HttpClient) -> list[Danmaku]:
    resp = http.request("GET", XML_URL % cid)
    if resp.status != 200:
        raise DanmakuError("弹幕 XML 请求失败 HTTP %d：%s" % (resp.status, XML_URL % cid))
    return parse_xml(resp.body)


# ---- seg.so：手写 protobuf ------------------------------------------------

def _varint(buf: bytes, i: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        if i >= len(buf):
            raise DanmakuError("seg 数据截断（varint）")
        b = buf[i]
        i += 1
        val |= (b & 0x7F) << shift
        if not b & 0x80:
            return val, i
        shift += 7
        if shift > 63:
            raise DanmakuError("seg varint 过长")


def _fields(buf: bytes):
    i = 0
    while i < len(buf):
        key, i = _varint(buf, i)
        fn, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(buf, i)
            yield fn, wt, v
        elif wt == 2:
            n, i = _varint(buf, i)
            if i + n > len(buf):
                raise DanmakuError("seg 数据截断（length-delimited）")
            yield fn, wt, buf[i:i + n]
            i += n
        elif wt == 5:
            yield fn, wt, buf[i:i + 4]
            i += 4
        elif wt == 1:
            yield fn, wt, buf[i:i + 8]
            i += 8
        else:
            raise DanmakuError("seg 未知 wire type %d" % wt)


def _elem(buf: bytes) -> Danmaku | None:
    vals: dict[int, int | str] = {}
    for fn, wt, v in _fields(buf):
        if fn in (1, 2, 3, 4, 5) and wt == 0:
            vals[fn] = v
        elif fn in (6, 7, 12) and wt == 2:
            vals[fn] = v.decode("utf-8", "replace")
    text = str(vals.get(7) or "").strip()
    if not text:
        return None
    dmid = str(vals.get(12) or vals.get(1) or "")
    return Danmaku(time=int(vals.get(2, 0)) / 1000.0,
                   mode=int(vals.get(3, 0)), size=int(vals.get(4, 0)),
                   color=int(vals.get(5, 0)), text=text, dmid=dmid,
                   user=str(vals.get(6) or ""))


def parse_seg(data: bytes) -> list[Danmaku]:
    if not data:
        return []
    if data.lstrip()[:1] == b"{":
        try:
            payload = json.loads(data.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            payload = {}
        raise DanmakuError("seg 接口返回错误 %s：%s"
                           % (payload.get("code"), payload.get("message")))
    out: list[Danmaku] = []
    for fn, wt, v in _fields(data):
        if fn == 1 and wt == 2:
            d = _elem(v)
            if d is not None:
                out.append(d)
    return out


SEG_MAX_EMPTY_STREAK = 5   # 连续这么多段**成功但没新弹幕**，才认为确实到底了
SEG_MAX_FAIL_STREAK = 10   # 连续这么多段请求/解析失败才放弃（不与空段共用阈值）
SEG_RETRY = 1               # 单段失败重试次数（含首次共 SEG_RETRY + 1 次请求）


@dataclass
class SegReport:
    """seg 拉取过程记录；只用于日志/诊断，不改变主流程返回值。"""

    segments_ok: int = 0
    segments_failed: int = 0    # 网络失败 / 非 200
    segments_bad: int = 0       # 解析失败（截断、乱序、风控 JSON）
    errors: list[str] = field(default_factory=list)

    @property
    def degraded(self) -> bool:
        return bool(self.segments_failed or self.segments_bad)


def _seg_request(http: HttpClient, url: str, retry: int = SEG_RETRY):
    """单段请求：网络异常与非 200/304 都重试一次，仍失败抛 DanmakuError。"""
    last: object = "unknown"
    for _ in range(retry + 1):
        try:
            resp = http.request("GET", url)
        except Exception as e:                      # 连接重置/超时都算这一段失败
            last = e
            continue
        if resp.status in (200, 304):
            return resp
        last = "HTTP %d" % resp.status
    raise DanmakuError("seg 请求失败：%s（%s）" % (url, last))


def fetch_seg(cid: int, http: HttpClient, max_segments: int = 400,
              report: SegReport | None = None) -> list[Danmaku]:
    """分段拉 seg.so，坏段跳过而不是整体崩掉。

    与 0.6.1 的差别（0.6.2「坏数据不崩」）：
    - 304 仍然等于正常到底；
    - 单段请求失败先重试，仍失败就**跳过这一段继续**，已拉到的部分保留；
    - 单段解析失败（截断/乱序/风控 JSON）同样跳过，不抛给上层；
    - **连续 ``SEG_MAX_EMPTY_STREAK`` 段成功但没新弹幕**才停（偶发空段不提前收尾）；
    - 连续 ``SEG_MAX_FAIL_STREAK`` 段请求/解析失败才放弃——失败段单独计数，
      不会因为几段网络抖动就把整次拉取判成“到底了”；
    - 全程去重（同一 dmid 只留第一次出现），乱序也能合并。
    """
    rep = report if report is not None else SegReport()
    out: list[Danmaku] = []
    seen: set[str] = set()
    empty_streak = 0
    fail_streak = 0
    for idx in range(1, max_segments + 1):
        url = SEG_URL % (cid, idx)
        try:
            resp = _seg_request(http, url)
        except DanmakuError as e:
            rep.segments_failed += 1
            rep.errors.append(str(e))
            fail_streak += 1          # 失败段单独计数：不占用“空段”额度
            if fail_streak >= SEG_MAX_FAIL_STREAK:
                break
            continue
        if resp.status == 304:
            break
        try:
            items = parse_seg(resp.body)
        except DanmakuError as e:
            rep.segments_bad += 1
            rep.errors.append("seg %d 解析失败：%s" % (idx, e))
            fail_streak += 1
            if fail_streak >= SEG_MAX_FAIL_STREAK:
                break
            continue
        rep.segments_ok += 1
        fail_streak = 0
        fresh = [d for d in items if _key(d) not in seen]
        if not fresh:
            empty_streak += 1
            if empty_streak >= SEG_MAX_EMPTY_STREAK:
                break
            continue
        empty_streak = 0
        for d in fresh:
            seen.add(_key(d))
        out.extend(fresh)
    return out


# ---- 合并 ----------------------------------------------------------------

def _key(d: Danmaku) -> str:
    return d.dmid or "%.3f|%d|%s" % (d.time, d.mode, d.text)


def merge(xml_items: list[Danmaku], seg_items: list[Danmaku]) -> list[Danmaku]:
    """按 dmid 去重；同一条两边都有时保留 XML 字段（XML 优先）。"""
    seen: dict[str, Danmaku] = {}
    for d in xml_items:
        seen.setdefault(_key(d), d)
    for d in seg_items:
        seen.setdefault(_key(d), d)
    return sorted(seen.values(), key=lambda d: (d.time, d.dmid))


def collect(cid: int, http: HttpClient, with_seg: bool = True,
            report: SegReport | None = None) -> Collected:
    """XML 为主、seg 补充；两边都空才抛错。

    seg 侧的部分失败不会让整次加载失败（0.6.2）：能拉到多少用多少，
    失败明细进 ``Collected.seg_*``，上层写日志并照常出弹幕。
    """
    xml_items: list[Danmaku] = []
    seg_items: list[Danmaku] = []
    rep = report if report is not None else SegReport()
    err: Exception | None = None
    try:
        xml_items = fetch_xml(cid, http)
    except DanmakuError as e:
        err = e
    if with_seg:
        try:
            seg_items = fetch_seg(cid, http, report=rep)
        except DanmakuError as e:
            err = err or e
    if not xml_items and not seg_items and err:
        raise err
    return Collected(merge(xml_items, seg_items), len(xml_items), len(seg_items),
                     rep.segments_failed, rep.segments_bad, list(rep.errors))
