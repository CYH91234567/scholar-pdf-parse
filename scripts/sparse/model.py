"""基础工具：几何、文本规范化、标识符。所有模块共用，不做 I/O。"""

from __future__ import annotations

import re

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff]")
PUA_RE = re.compile(r"[\ue000-\uf8ff]")
LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "ft",
    "\ufb06": "st",
    "\u00ad": "",          # soft hyphen
    "\u200b": "",          # zero width space
    "\u200c": "",
    "\u200d": "",
    "\u2060": "",
    "\ufeff": "",
}


def rect(b) -> list[float]:
    return [round(float(v), 2) for v in (b[0], b[1], b[2], b[3])]


def width(b) -> float:
    return max(0.0, b[2] - b[0])


def height(b) -> float:
    return max(0.0, b[3] - b[1])


def area(b) -> float:
    return width(b) * height(b)


def inter_area(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def overlap_ratio(inner, outer) -> float:
    """inner 被 outer 覆盖的面积比例。"""
    a = area(inner)
    return inter_area(inner, outer) / a if a else 0.0


def iou(a, b) -> float:
    ia = inter_area(a, b)
    if not ia:
        return 0.0
    return ia / (area(a) + area(b) - ia)


def cx(b) -> float:
    return (b[0] + b[2]) / 2


def cy(b) -> float:
    return (b[1] + b[3]) / 2


def union(rs) -> list[float]:
    rs = list(rs)
    if not rs:
        return [0.0, 0.0, 0.0, 0.0]
    return [
        min(r[0] for r in rs),
        min(r[1] for r in rs),
        max(r[2] for r in rs),
        max(r[3] for r in rs),
    ]


def merge_intervals(intervals, tol: float = 1.0):
    out = []
    for lo, hi in sorted(intervals):
        if out and lo <= out[-1][1] + tol:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return out


def clean_text(s: str) -> str:
    """无损/惯例化清洗：连字、软连字符、零宽字符、不换行空格。不删除任何可见字符。"""
    for src, dst in LIGATURES.items():
        s = s.replace(src, dst)
    s = s.replace("\u00a0", " ").replace("\u3000", " ")
    return s


def norm_key(s: str) -> str:
    """页眉页脚比对键：小写、数字归一、去空白与标点。"""
    s = clean_text(s).lower()
    s = re.sub(r"\d", "#", s)
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff#]+", "", s)
    return s


def cjk_ratio(s: str) -> float:
    if not s:
        return 0.0
    chars = [c for c in s if not c.isspace()]
    if not chars:
        return 0.0
    return sum(1 for c in chars if CJK_RE.match(c)) / len(chars)


def visible_chars(s: str) -> str:
    """用于覆盖度核算：保留字母/数字/汉字，去掉空白与标点。"""
    return "".join(c for c in clean_text(s) if c.isalnum() or CJK_RE.match(c))


def guess_lang(text: str) -> str:
    return "zh" if cjk_ratio(text) >= 0.25 else "en"


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))
