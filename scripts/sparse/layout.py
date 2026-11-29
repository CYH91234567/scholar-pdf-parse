"""版面层：文档打开、行模型、页眉页脚/脚注剔除、栏检测、段落重组、阅读顺序。"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter

import pymupdf

from . import formulas, model as M, textnorm

TERMINAL = "。．.!！?？:：;；"
LIST_START = re.compile(
    r"^\s*(?:[·•▪◦‣●○◆◇※]|[-–—](?=\s)|\d+[\.、)]\s?|[（(]\d+[）)]|[①-⑳]|\[\d+\])"
)
FOOTNOTE_MARK = re.compile(
    r"^(收稿日期|修回日期|基金项目|作者简介|通信作者|引用格式|DOI|doi|E-mail|"
    r"Manuscript\s+received|This\s+work\s+was\s+supported|Copyright|©|†|‡|\*|∗)"
)
DATE_LIKE = re.compile(r"^\s*[-–—]?\s*(?:\d{1,4}|[ivxlcdmIVXLCDM]{1,6})\s*[-–—]?\s*$")
PAGENO_PAIR = re.compile(r"^\s*\d+\s*/\s*\d+\s*$")
# arXiv 侧边戳：整行只有 “arXiv:1810.04805v2 [cs.CL] 3 Nov 2018” 这类内容
STAMP_RE = re.compile(
    r"^\s*arXiv:\d{4}\.\d{4,5}(?:v\d+)?\s*(?:\[[^\]]+\])?\s*(?:\d{1,2}\s+\w+\s+\d{4})?\s*$",
    re.I,
)
BARE_STAMP_RE = re.compile(r"^\s*arxiv\s*$", re.I)


def is_stamp(text: str, width: float = 999.0) -> bool:
    t = text.strip()
    if STAMP_RE.match(t):
        return True
    # 竖排戳被拆成单行时只剩一个 “arXiv”，只认贴边窄行，避免误伤正文里的 arXiv 提及
    return bool(BARE_STAMP_RE.match(t) and width < 70)


class DocumentError(RuntimeError):
    """无法继续解析的文档级错误（加密、损坏、空文档）。"""


def open_document(path: str):
    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(f"cannot open pdf: {exc}") from exc
    info = {
        "pages": doc.page_count,
        "encrypted": bool(doc.is_encrypted),
        "decrypted": False,
        "needs_pass": bool(doc.needs_pass),
        "metadata": {k: v for k, v in (doc.metadata or {}).items() if v},
    }
    if doc.needs_pass:
        if doc.authenticate(""):
            info["decrypted"] = True
            info["decrypted_with"] = "empty_user_password"
        else:
            raise DocumentError("encrypted pdf requires a password")
    if doc.page_count == 0:
        raise DocumentError("pdf has zero pages")
    return doc, info


def printed_labels(doc) -> list[str]:
    """从页脚/页眉的纯数字行反推印刷页码；不一致时退回 PDF 物理页码。"""
    raw = []
    for page in doc:
        h = page.rect.height
        cands = None
        for band in ((0.0, 0.06 * h), (0.94 * h, h)):
            for blk in page.get_text("dict")["blocks"]:
                if blk["type"] != 0:
                    continue
                for ln in blk["lines"]:
                    y0, y1 = ln["bbox"][1], ln["bbox"][3]
                    if not (y0 >= band[0] - 1 and y1 <= band[1] + 1):
                        continue
                    txt = "".join(s["text"] for s in ln["spans"]).strip()
                    if DATE_LIKE.match(txt) or PAGENO_PAIR.match(txt):
                        cands = txt
        raw.append(cands)
    nums = []
    for r in raw:
        m = re.search(r"\d+", r.replace(" ", "")) if r else None
        nums.append(int(m.group()) if m else None)
    valid = [n for n in nums if n is not None]
    offsets = [n - (i + 1) for i, n in enumerate(nums) if n is not None]
    if len(valid) >= max(2, int(0.5 * len(nums))) and len(set(offsets)) == 1:
        off = offsets[0]
        if off >= -1:
            return [str(i + 1 + off) for i in range(len(nums))]
    return [str(i + 1) for i in range(len(nums))]


def _join_spans(spans) -> str:
    out = ""
    prev = None
    for sp in spans:
        txt = sp["text"]
        if not txt:
            continue
        if prev is not None and out and not out.endswith((" ", "-", "／", "/")):
            gap = sp["bbox"][0] - prev["bbox"][2]
            size = max(sp["size"], 1.0)
            if gap > 0.28 * size and txt[:1].isalnum() and out[-1:].isalnum():
                out += " "
        out += txt
        prev = sp
    return out


def page_lines(page, pidx: int, pwidth: float, pheight: float) -> dict:
    """把页面拆成行模型 + 图像块。坐标统一到页面坐标系。"""
    d = page.get_text("dict")
    lines, images = [], []
    for bi, blk in enumerate(d["blocks"]):
        if blk["type"] == 1:
            images.append({"bbox": M.rect(blk["bbox"]), "px": [blk.get("width"), blk.get("height")]})
            continue
        for ln in blk["lines"]:
            dx, dy = ln.get("dir", (1.0, 0.0))
            if abs(dy) > 0.02:
                continue  # 竖排/旋转文字另计，不混入横排流
            spans = [s for s in ln["spans"] if s["text"]]
            # 空格可能是独立 span：不能按“去掉空白”过滤，否则整行单词会粘成一串
            while spans and not spans[0]["text"].strip(" \t\r\n"):
                spans.pop(0)
            while spans and not spans[-1]["text"].strip(" \t\r\n"):
                spans.pop()
            if not spans:
                continue
            text = _join_spans(spans)
            if not text.strip():
                continue
            nchars = max(1, len(text))
            bbox = M.rect(ln["bbox"])
            stamp = is_stamp(text, M.width(bbox))
            size = sum(s["size"] * len(s["text"]) for s in spans) / sum(len(s["text"]) for s in spans)
            bold = sum(len(s["text"]) for s in spans if s["flags"] & 16) / nchars > 0.5
            italic = sum(len(s["text"]) for s in spans if s["flags"] & 2) / nchars > 0.5
            lines.append(
                {
                    "id": f"p{pidx + 1}_l{len(lines) + 1}",
                    "page": pidx + 1,
                    "bbox": M.rect(ln["bbox"]),
                    "text": M.clean_text(text),
                    "text_rich": M.clean_text(formulas.render_spans(spans, size)),
                    "blk": bi,
                    "size": round(size, 2),
                    "bold": bold,
                    "italic": italic,
                    "font": Counter(s["font"] for s in spans).most_common(1)[0][0],
                    "spans": [
                        {
                            "text": s["text"],
                            "bbox": M.rect(s["bbox"]),
                            "size": round(s["size"], 2),
                            "flags": s["flags"],
                            "font": s["font"],
                        }
                        for s in spans
                    ],
                    "chrome": False,
                    "stamp": stamp,
                    "footnote": False,
                    "in_table": False,
                    "column": None,
                    "spanning": False,
                    "rotated": False,
                }
            )
    return {"lines": lines, "images": images, "width": pwidth, "height": pheight}


def vector_clusters(page, width: float, height: float) -> list[tuple]:
    """整页没有位图时，返回候选的矢量绘图簇（示意图/流程图/曲线图），按面积从大到小。"""
    rects = []
    for d in page.get_drawings():
        r = d["rect"]
        if r.width < 0.5 or r.height < 0.5:
            continue
        if r.width > 0.96 * width and r.height > 0.96 * height:
            continue
        rects.append([r.x0, r.y0, r.x1, r.y1])
    if len(rects) < 12:
        return []
    rects.sort(key=lambda b: (b[1], b[0]))
    clusters: list[dict] = []
    for b in rects:
        placed = False
        for cl in clusters:
            c = cl["bbox"]
            if not (b[2] < c[0] - 8 or b[0] > c[2] + 8 or b[3] < c[1] - 8 or b[1] > c[3] + 8):
                cl["bbox"] = [min(c[0], b[0]), min(c[1], b[1]), max(c[2], b[2]), max(c[3], b[3])]
                cl["n"] += 1
                placed = True
                break
        if not placed:
            clusters.append({"bbox": list(b), "n": 1})
    out = []
    for cl in clusters:
        b = cl["bbox"]
        w, h = b[2] - b[0], b[3] - b[1]
        if cl["n"] < 12 or w < 0.18 * width or h < 0.05 * height:
            continue
        if w * h < 0.01 * width * height:
            continue
        out.append(tuple(round(v, 1) for v in b))
    out.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
    return out


def merge_margin_numbers(pages: list[dict]) -> int:
    """把“挂空编号”（文献条目的 1–4 位编号排在正文左外侧、与首行同一基线）并回首行。

    中文期刊常见排版：编号单独成一个文本对象，和条目文字同基线但 x 起点更靠左。
    不并回就会变成一个孤立的纯数字行，随后被页眉页脚规则当成页码删掉，文献从中间断号。
    只处理：竖直重叠 ≥75%、编号右缘到文字左缘 0.5–0.10 页宽、编号宽度 <6% 页宽。
    """
    merged = 0
    for pg in pages:
        w = pg["width"]
        for num in pg["lines"]:
            if num.get("absorbed") or num.get("stamp") or num.get("rotated"):
                continue
            txt = num["text"].strip()
            if not (txt.isdigit() and 1 <= len(txt) <= 4):
                continue
            nb = num["bbox"]
            if M.width(nb) > 0.06 * w:
                continue
            best, best_gap = None, None
            for ln in pg["lines"]:
                if ln is num or ln.get("absorbed"):
                    continue
                b = ln["bbox"]
                gap = b[0] - nb[2]
                if gap < 0.3 or gap > 0.10 * w:
                    continue
                ov = min(nb[3], b[3]) - max(nb[1], b[1])
                if ov < 0.75 * min(nb[3] - nb[1], b[3] - b[1]):
                    continue
                if best is None or gap < best_gap:
                    best, best_gap = ln, gap
            if best is None:
                continue
            best["text"] = txt + " " + best["text"].lstrip()
            best["text_rich"] = txt + " " + best.get("text_rich", best["text"]).lstrip()
            best["bbox"] = M.union([best["bbox"], nb])
            num["absorbed"] = True
            merged += 1
    return merged


def detect_chrome(pages: list[dict], n_pages: int) -> list[str]:
    """跨页重复的页眉/页脚/纯页码行 → chrome。返回被标记的行 id 列表。"""
    counter: Counter = Counter()
    keys_by_line = {}
    for pg in pages:
        h = pg["height"]
        for ln in pg["lines"]:
            y0, y1 = ln["bbox"][1], ln["bbox"][3]
            if y1 <= 0.10 * h or y0 >= 0.90 * h:
                key = M.norm_key(ln["text"])
                if len(key) < 2:
                    continue
                keys_by_line[ln["id"]] = key
                counter[key] += 1
    thresh = max(2, math.ceil(0.35 * max(1, n_pages)))
    chrome_keys = {k for k, v in counter.items() if v >= thresh}
    marked = []
    for pg in pages:
        h = pg["height"]
        for ln in pg["lines"]:
            if ln.get("absorbed"):
                continue
            if ln.get("stamp"):
                ln["chrome"] = True
                ln["chrome_kind"] = "stamp"
                marked.append(ln["id"])
                continue
            key = keys_by_line.get(ln["id"])
            in_band = ln["bbox"][3] <= 0.10 * h or ln["bbox"][1] >= 0.90 * h
            if not in_band:
                continue
            pure_no = bool(DATE_LIKE.match(ln["text"])) or PAGENO_PAIR.match(ln["text"])
            # 页顶的纯数字也可能是一栏续排的文献编号（顶格、贴左栏），不能只凭“在版边”就删
            centered = abs(M.cx(ln["bbox"]) - pg["width"] / 2) < 0.18 * pg["width"]
            if (key and key in chrome_keys) or (
                pure_no and ((ln["bbox"][1] >= 0.93 * h) or (ln["bbox"][3] <= 0.05 * h and centered))
            ):
                ln["chrome"] = True
                marked.append(ln["id"])
    return marked


def mark_footnotes(pages: list[dict], body_size: float) -> list[str]:
    marked = []
    for pg in pages:
        h = pg["height"]
        for ln in pg["lines"]:
            if ln["chrome"]:
                continue
            if ln["size"] > body_size - 0.55:
                continue
            txt = ln["text"].strip()
            if ln["bbox"][1] < 0.70 * h:
                continue
            if FOOTNOTE_MARK.match(txt) or ln["bbox"][1] > 0.90 * h or pg["index"] == 1:
                # 首页底部的小字号块几乎都是脚注/基金/作者信息
                if ln["bbox"][1] > 0.74 * h or FOOTNOTE_MARK.match(txt):
                    ln["footnote"] = True
                    marked.append(ln["id"])
    return marked


def body_font_size(pages: list[dict]) -> float:
    """估计正文字号：只用“接近本页最宽行”的行来投票。

    图内标签、表格数字往往行数多、字数多，按全量字数投票会把字号定到 7–9pt，
    进而把所有正文行都当成“字号偏大”的标题。
    """
    weights = Counter()
    for pg in pages:
        cand = [ln for ln in pg["lines"]
                if not ln["chrome"] and not ln["footnote"] and len(ln["text"].strip()) >= 15]
        if not cand:
            continue
        wmax = max(M.width(ln["bbox"]) for ln in cand)
        for ln in cand:
            if M.width(ln["bbox"]) < 0.72 * wmax:
                continue
            if re.match(r"^\s*(图|表|Fig|Figure|Tab|Table)[\s\.\:：]", ln["text"]):
                continue  # 通栏题注不参与正文投票
            weights[round(ln["size"] * 2) / 2] += len(ln["text"])
    if not weights:
        return 10.0
    return weights.most_common(1)[0][0]


def horizontal_text(page) -> tuple[str, dict]:
    """正文文字层：只要水平排、且不在图片区域内的文字。

    图表内部的竖排标签、示意文字不属于正文流，若计入覆盖率会恒被判成漏字。
    """
    d = page.get_text("dict")
    img_boxes = [M.rect(b["bbox"]) for b in d["blocks"] if b["type"] == 1]
    parts, vertical, in_img = [], 0, 0
    for blk in d["blocks"]:
        if blk["type"] == 1:
            continue
        for ln in blk["lines"]:
            dx, dy = ln.get("dir", (1.0, 0.0))
            txt = "".join(s["text"] for s in ln["spans"])
            if not txt.strip():
                continue
            if abs(dy) > 0.02:
                vertical += 1
                continue
            if is_stamp(txt, M.width(M.rect(ln["bbox"]))):
                continue  # 侧边戳记不算正文，避免拉低覆盖率
            if img_boxes and any(M.overlap_ratio(M.rect(ln["bbox"]), ib) > 0.6 for ib in img_boxes):
                in_img += 1
                continue
            parts.append(txt)
    return "\n".join(parts), {"vertical_lines": vertical, "image_text_lines": in_img}


def detect_gutters(body_lines, content_x0: float, content_x1: float, page_w: float):
    """竖直空白直方图检测栏间沟槽。返回 (gutters, columns)。

    以 1pt 为柱统计“行内部覆盖次数”，取低覆盖连续段作沟槽候选；
    单个通栏姓名/题注只会把计数抬到 1，不会被误判为有正文占据。
    """
    content_w = max(1.0, content_x1 - content_x0)
    if len(body_lines) < 6:
        return [], [(content_x0, content_x1)]
    # 只统计“栏内典型宽度”的行：通栏标题/摘要整行覆盖，会把沟槽糊住；过短行噪声大
    counted = [ln for ln in body_lines if 0.20 * content_w <= M.width(ln["bbox"]) <= 0.68 * content_w]
    if len(counted) < 5:
        return [], [(content_x0, content_x1)]
    bins = int(content_w) + 1
    counts = [0] * bins
    for ln in counted:
        a = max(0, int(ln["bbox"][0] - content_x0))
        b = min(bins - 1, int(ln["bbox"][2] - content_x0))
        for x in range(a, b + 1):
            counts[x] += 1
    covered = sorted(c for c in counts if c > 0)
    med_cov = covered[len(covered) // 2] if covered else 0
    low = max(1, int(0.35 * med_cov))
    # 连续低覆盖段
    runs, start = [], None
    for x, c in enumerate(counts):
        if c <= low:
            if start is None:
                start = x
        else:
            if start is not None:
                runs.append((start, x))
                start = None
    if start is not None:
        runs.append((start, bins - 1))
    min_gap = max(9.0, 0.018 * page_w)
    cands = []
    for lo, hi in runs:
        if hi - lo < min_gap:
            continue
        center = content_x0 + (lo + hi) / 2
        if not (content_x0 + 0.12 * content_w < center < content_x1 - 0.12 * content_w):
            continue
        cands.append((center, hi - lo))
    if len(cands) > 3:
        cands = sorted(cands, key=lambda c: -c[1])[:3]
    cands.sort()
    accepted = []
    total = len(body_lines)
    for center, _ in cands:
        lo, hi = center - 2, center + 2
        inside = sum(1 for ln in body_lines if (ln["bbox"][2] <= lo) or (ln["bbox"][0] >= hi))
        left = sum(1 for ln in body_lines if ln["bbox"][2] <= lo)
        right = sum(1 for ln in body_lines if ln["bbox"][0] >= hi)
        if inside / total < 0.50 or left < max(3, 0.10 * total) or right < max(3, 0.10 * total):
            continue
        accepted.append(center)
    if not accepted:
        return [], [(content_x0, content_x1)]
    cols, x = [], content_x0
    for g in accepted:
        cols.append((x, g))
        x = g
    cols.append((x, content_x1))
    return accepted, cols


def assign_columns(lines, cols, gutters, content_w: float):
    for ln in lines:
        b = ln["bbox"]
        span = False
        if len(cols) > 1:
            if M.width(b) >= 0.74 * content_w:
                span = True
            else:
                for g in gutters:
                    if b[0] < g - 7 and b[2] > g + 7:
                        span = True
                        break
        ln["spanning"] = span
        if span:
            ln["column"] = -1
            continue
        c = M.cx(b)
        idx = 0
        for i, (c0, c1) in enumerate(cols):
            if c0 - 2 <= c <= c1 + 2:
                idx = i
                break
            if c > c1:
                idx = i + 1 if i + 1 < len(cols) else i
        ln["column"] = idx
    # 块级传播：同一内容块内只要有一行跨栏，整块按跨栏段处理，避免末行短行被拆到栏里
    if len(cols) > 1:
        by_blk = {}
        for ln in lines:
            if ln.get("blk") is not None:
                by_blk.setdefault(ln["blk"], []).append(ln)
        for lns in by_blk.values():
            if any(l["spanning"] for l in lns) and M.width(M.union([l["bbox"] for l in lns])) > 0.62 * content_w:
                for l in lns:
                    l["spanning"] = True
                    l["column"] = -1


def column_widths(cols, lines):
    out = []
    for i, (c0, c1) in enumerate(cols):
        widths = [M.width(ln["bbox"]) for ln in lines if ln["column"] == i]
        out.append(max(widths) if widths else (c1 - c0))
    return out


def _leading(lines) -> float:
    deltas = []
    for i in range(1, len(lines)):
        d = lines[i]["bbox"][1] - lines[i - 1]["bbox"][1]
        if 2 < d < 40:
            deltas.append(d)
    return statistics.median(deltas) if deltas else 14.0


def _join_line_text(prev: str, cur: str, prev_bbox, cur_bbox, size: float):
    """返回 (新文本, 是否做了断词合并)。"""
    p = prev.rstrip()
    c = cur.lstrip()
    if not p:
        return c, False
    hyphenated = False
    if p.endswith("-") and c[:1].islower():
        token = re.split(r"[^A-Za-z]", p[:-1])[-1].lower()
        if token in textnorm.KEEP_HYPHEN_PREFIXES:
            return p + c, True          # self- + attention → self-attention，保留连字符
        p = p[:-1]
        hyphenated = True
        return p + c, True
    last_cjk = M.CJK_RE.match(p[-1])
    first_cjk = M.CJK_RE.match(c[0]) if c else None
    gap = cur_bbox[0] - prev_bbox[2]
    if last_cjk or first_cjk:
        if gap > 1.6 * size and p[-1] not in "，。、；：)）】”" and c[0] not in "，。、；：":
            return p + " " + c, False
        return p + c, False
    return p + " " + c, False


def group_paragraphs(lines, col_width: float, body_size: float, col_index: int):
    """同栏内把行合成段落；若一“栏”里出现两簇互不相交的行，拆回两段（混排版面）。"""
    groups = _group_raw(lines, col_width, body_size)
    return split_clusters(groups, col_width, body_size)


def _group_raw(lines, col_width: float, body_size: float):
    if not lines:
        return []
    lines = sorted(lines, key=lambda l: (l["bbox"][1], l["bbox"][0]))
    lead = _leading(lines)
    groups = []
    cur = [lines[0]]
    cur_text = lines[0]["text"].strip()
    cur_rich = lines[0].get("text_rich", lines[0]["text"]).strip()
    hyphen_joins = 0
    for prev, ln in zip(lines, lines[1:]):
        gap = ln["bbox"][1] - prev["bbox"][3]
        new = False
        if gap > max(1.65 * lead, 0.6 * body_size + 3):
            new = True
        if abs(ln["size"] - prev["size"]) > 0.85:
            new = True
        if (ln["bold"] or prev["bold"]) and abs(ln["size"] - prev["size"]) > 0.45:
            new = True
        if ln["bbox"][0] < prev["bbox"][0] - 1 and gap < 0:
            new = True  # 反向跳行，防串栏
        if LIST_START.match(ln["text"]) and M.width(prev["bbox"]) < 0.72 * col_width:
            new = True
        short_prev = M.width(prev["bbox"]) < 0.62 * col_width
        indent_jump = ln["bbox"][0] - prev["bbox"][0]
        if short_prev and indent_jump > 0.8 * body_size and gap > 0.25 * lead:
            new = True
        if short_prev and prev["text"].rstrip()[-1:] in TERMINAL and gap > 0.3 * lead:
            new = True
        if prev["text"].rstrip()[-1:] in "。.！!？?" and gap > 0.55 * lead:
            new = True
        if new:
            groups.append({"lines": cur, "text": cur_text, "text_rich": cur_rich, "hyphen_joins": hyphen_joins})
            cur, cur_text, cur_rich, hyphen_joins = [ln], ln["text"].strip(), ln.get("text_rich", ln["text"]).strip(), 0
        else:
            joined, hyp = _join_line_text(cur_text, ln["text"], prev["bbox"], ln["bbox"], ln["size"])
            joined_rich, _ = _join_line_text(
                cur_rich, ln.get("text_rich", ln["text"]), prev["bbox"], ln["bbox"], ln["size"]
            )
            cur_text = joined
            cur_rich = joined_rich
            hyphen_joins += int(hyp)
            cur.append(ln)
    groups.append({"lines": cur, "text": cur_text, "text_rich": cur_rich, "hyphen_joins": hyphen_joins})
    return groups


def _x_clusters(lines, tol: float):
    clusters = []
    for ln in sorted(lines, key=lambda l: (l["bbox"][1], l["bbox"][0])):
        x0 = ln["bbox"][0]
        for cl in clusters:
            if abs(x0 - cl["x0"]) <= tol:
                cl["lines"].append(ln)
                cl["x0"] = min(cl["x0"], x0)
                cl["x1"] = max(cl["x1"], ln["bbox"][2])
                break
        else:
            clusters.append({"x0": x0, "x1": ln["bbox"][2], "lines": [ln]})
    return clusters


def split_clusters(groups, col_width: float, body_size: float):
    """簇内 x 起点相差超过 0.18 栏宽、两簇各≥2行、且两簇横向不重叠 → 判为两栏粘连，拆开。

    缩进段落的首行也会形成“x 起点偏右”的簇，但它与正文簇横向大面积重叠，
    不是并排两栏，必须并回去（否则每段首行都会被拆成独立块）。
    """
    tol = 0.18 * max(col_width, 60.0)
    out = []
    for grp in groups:
        clusters = _x_clusters(grp["lines"], tol)
        clusters.sort(key=lambda c: c["x0"])
        # 横向有重叠的相邻簇先合并：真并排两栏之间一定隔着空白
        merged = [clusters[0]]
        for cl in clusters[1:]:
            if cl["x0"] - merged[-1]["x1"] < 6.0:
                merged[-1]["lines"].extend(cl["lines"])
                merged[-1]["x1"] = max(merged[-1]["x1"], cl["x1"])
            else:
                merged.append(cl)
        if len(merged) < 2 or min(len(c["lines"]) for c in merged) < 2:
            out.append(grp)
            continue
        for k, cl in enumerate(merged):
            for sg in _group_raw(cl["lines"], col_width, body_size):
                sg["sub_column"] = k
                out.append(sg)
    return out


def merge_images(images, page_w, page_h):
    """相邻图像块合并成图区，滤掉装饰性小图。"""
    page_area = page_w * page_h
    big = [im for im in images if M.area(im["bbox"]) > 0.008 * page_area]
    merged = True
    while merged:
        merged = False
        for i in range(len(big)):
            for j in range(i + 1, len(big)):
                a, b = big[i]["bbox"], big[j]["bbox"]
                gap_x = max(a[0] - b[2], b[0] - a[2])
                gap_y = max(a[1] - b[3], b[1] - a[3])
                if gap_x < 18 and gap_y < 18 and M.iou(a, b) >= 0:
                    big[i]["bbox"] = M.union([a, b])
                    big.pop(j)
                    merged = True
                    break
            if merged:
                break
    return big
