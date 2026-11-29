"""表格层：表格定位、合并单元格跨度还原、Markdown/HTML 双输出、跨页续表合并。"""

from __future__ import annotations

import re

import pymupdf

from . import model as M

CAPTION_TABLE = re.compile(r"^\s*(?:表|Table|TABLE|Tab\.)\s*[0-9IVXivx]+", re.I)


def _clip_text(page, rect) -> str:
    txt = page.get_text("text", clip=pymupdf.Rect(rect))
    lines = [ln.strip() for ln in txt.splitlines()]
    lines = [ln for ln in lines if ln]
    # 单元格内多行合并：中文直接拼，西文补空格
    out = ""
    for ln in lines:
        if not out:
            out = ln
        elif M.CJK_RE.match(out[-1]) or M.CJK_RE.match(ln[0]):
            out += ln
        else:
            out += " " + ln
    return M.clean_text(out).strip()


def _header_tokens(cells, row=0):
    toks = set()
    for c in cells:
        if c.get("row") != row:
            continue
        for w in re.split(r"[^0-9A-Za-z]+", c.get("text", "")):
            w = w.lower()
            if len(w) >= 2 and not w.isdigit():
                toks.add(w)
    return toks


def _column_gap(page, bbox):
    """在同一区域里找左右两张表之间的竖向空白缝（返回 gap 的 x0,x1）。"""
    y1 = bbox[1] + 0.55 * (bbox[3] - bbox[1])
    words = page.get_text("words", clip=pymupdf.Rect(bbox[0], bbox[1], bbox[2], y1))
    if len(words) < 12:
        return None
    spans = sorted((w[0], w[2]) for w in words)
    merged = []
    for x0, x1 in spans:
        if merged and x0 <= merged[-1][1] + 3:
            merged[-1][1] = max(merged[-1][1], x1)
        else:
            merged.append([x0, x1])
    center = (bbox[0] + bbox[2]) / 2
    best = None
    for i in range(len(merged) - 1):
        g0, g1 = merged[i][1], merged[i + 1][0]
        w = g1 - g0
        if w < 10 or not (center - 80 <= (g0 + g1) / 2 <= center + 80):
            continue
        if best is None or w > best[1] - best[0]:
            best = (g0, g1)
    return best


def _caption_lines(page, bbox):
    """区域内按行找图表题注行，返回 [{text,bbox}]。"""
    words = page.get_text("words", clip=pymupdf.Rect(bbox))
    rows = []
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        yc = (w[1] + w[3]) / 2
        if rows and abs(rows[-1]["y"] - yc) <= 3:
            rows[-1]["ws"].append(w)
        else:
            rows.append({"y": yc, "ws": [w]})
    out = []
    for r in rows:
        text = " ".join(w[4] for w in sorted(r["ws"], key=lambda w: w[0]))
        if not re.match(r"^\s*(表|Table|Tab\.?)\s*[0-9]+", text, re.I):
            continue
        bb = M.union([[w[0], w[1], w[2], w[3]] for w in r["ws"]])
        out.append({"text": M.clean_text(text), "bbox": list(bb)})
    return out


def _pull_bottom_caption(table: dict) -> None:
    """题注被画进表尾网格时，把最后几行抽成 caption 并从单元格里移除。"""
    cells = table.get("cells", [])
    cap_row = None
    for c in cells:
        if re.match(r"^\s*(表|Table|Tab\.?)\s*[0-9]+", c.get("text", ""), re.I):
            cap_row = c["row"] if cap_row is None else min(cap_row, c["row"])
    if cap_row is None or cap_row < max(2, table.get("nrows", 0) // 2):
        return
    cap_cells = [c for c in cells if c["row"] >= cap_row and c["text"].strip()]
    if not cap_cells:
        return
    table["caption"] = M.clean_text(" ".join(
        c["text"].strip() for c in sorted(cap_cells, key=lambda c: (c["row"], c["col"]))
    ))
    table["caption_bbox"] = list(M.union([c["bbox"] for c in cap_cells]))
    mm = re.match(r"^\s*(表|Table|Tab\.?)\s*([0-9]+)", table["caption"], re.I)
    if mm:
        table["label"] = f"{mm.group(1)} {mm.group(2)}"
        table["number"] = int(mm.group(2))
    cells = [c for c in cells if c["row"] < cap_row]
    if not cells:
        return
    rows = sorted({c["row"] for c in cells})
    for c in cells:
        c["row"] = rows.index(c["row"])
    table["cells"] = cells
    table["nrows"] = len(rows)
    # 列号与 colspan 由 textgrid 定好了；这里只裁行，不能按剩余单元格的 x0 重排
    # 列——表头合并组的左边界和正文列边界本来就不重合，重排会把 Dev 挤到下一列。
    table["bbox"] = list(M.union([c["bbox"] for c in cells]))


def split_side_by_side(tables: list[dict], page, page_index: int):
    """一页左右两栏各有一张表、却被当成一张跨栏大表时，按中缝拆成两张。

    判据：跨页中线、中间存在竖向空白缝、两侧各自能重建出 ≥2 列表且首行表头有 ≥2 个共同词
    （如两侧都重复 System/Dev/Test）。拆开后各表独立重建网格，不再共用一张跨栏网格。
    """
    out = []
    page_width = page.rect.width
    center = page_width / 2
    for t in tables:
        cells = t.get("cells", [])
        if t.get("caption") or M.width(t["bbox"]) < 0.55 * page_width or len(cells) < 4:
            out.append(t)
            continue
        gap = _column_gap(page, t["bbox"])
        if not gap or not (center - 90 <= (gap[0] + gap[1]) / 2 <= center + 90):
            out.append(t)
            continue
        left_box = [t["bbox"][0], t["bbox"][1], gap[0], t["bbox"][3]]
        right_box = [gap[1], t["bbox"][1], t["bbox"][2], t["bbox"][3]]
        caps = _caption_lines(page, t["bbox"])
        left_cap = next((c for c in caps if M.cx(c["bbox"]) < center), None)
        right_cap = next((c for c in caps if M.cx(c["bbox"]) >= center), None)
        for side_box, cap in ((left_box, left_cap), (right_box, right_cap)):
            if not cap:
                continue
            if cap["bbox"][1] < side_box[1] + 0.30 * (side_box[3] - side_box[1]):
                side_box[1] = max(side_box[1], cap["bbox"][3] + 2)
            else:
                side_box[3] = min(side_box[3], cap["bbox"][1] - 2)
        tl = textgrid_table(page, left_box, page_index)
        tr = textgrid_table(page, right_box, page_index)
        if not tl or not tr or tl["ncols"] < 2 or tr["ncols"] < 2:
            out.append(t)
            continue
        if len(_header_tokens(tl["cells"]) & _header_tokens(tr["cells"])) < 2:
            out.append(t)
            continue
        for sub, side, cap in ((tl, "left", left_cap), (tr, "right", right_cap)):
            _pull_bottom_caption(sub)
            if cap and not sub.get("caption"):
                sub["caption"] = cap["text"]
                sub["caption_bbox"] = list(cap["bbox"])
                mm = re.match(r"^\s*(表|Table|Tab\.?)\s*([0-9]+)", cap["text"], re.I)
                if mm:
                    sub["label"] = f"{mm.group(1)} {mm.group(2)}"
                    sub["number"] = int(mm.group(2))
            sub["method"] = f'textgrid[side-by-side]_split_{side}'
            sub.pop("_quality", None)
            out.append(sub)
    return out


def find_tables(page, page_index: int):
    """多策略探测 + 按结构质量择优 + 去重。返回 (tables, rejected)。"""
    cands, rejected = [], []
    for strategy in ("lines_strict", "lines", "text"):
        try:
            finder = page.find_tables(strategy=strategy)
        except Exception as exc:  # noqa: BLE001
            rejected.append({"strategy": strategy, "reason": f"error: {exc}"})
            continue
        for t in finder.tables:
            box = M.rect(t.bbox)
            if M.width(box) < 60 or M.height(box) < 24:
                continue
            if strategy == "text" and (t.row_count < 2 or t.col_count < 3):
                rejected.append({"strategy": strategy, "bbox": box, "reason": "too_small_grid"})
                continue
            built = build_table(page, t, strategy, page_index, box)
            if not built:
                rejected.append({"strategy": strategy, "bbox": box, "reason": "empty_or_inconsistent"})
                continue
            # 参考文献/双栏正文会被 find_tables 误当成“整页大表”：多数格子是长句子就拒掉
            texts = [c["text"] for c in built["cells"] if c["text"]]
            if texts and sum(1 for x in texts if len(x) > 70) / len(texts) > 0.5:
                rejected.append({"strategy": strategy, "bbox": box, "reason": "prose_grid"})
                continue
            if len(texts) == 0:
                rejected.append({"strategy": strategy, "bbox": box, "reason": "no_text"})
                continue
            # 整页正文（参考文献页最常见）被当成一张大表：无框线且几乎铺满页面就拒掉
            if (M.height(box) > 0.80 * page.rect.height and M.width(box) > 0.80 * page.rect.width
                    and not has_vertical_rules(page, box)):
                rejected.append({"strategy": strategy, "bbox": box, "reason": "page_text_block"})
                continue
            # 参考文献列表常被识别成“编号列 + 正文列”的两列表：整栏高、首列几乎全是数字
            if built["ncols"] == 2 and M.height(box) > 0.45 * page.rect.height:
                c0 = [c["text"].strip() for c in built["cells"] if c["col"] == 0 and c["text"].strip()]
                if c0 and sum(1 for x in c0 if x.isdigit()) / len(c0) > 0.6:
                    rejected.append({"strategy": strategy, "bbox": box, "reason": "reference_grid"})
                    continue
            cands.append(built)
    # 同一区域只留质量最高者；无竖线（三线表/无框表）时改走“按表头列起点重建网格”
    regions = []
    for c in sorted(cands, key=lambda x: -x["_quality"]):
        placed = False
        for r in regions:
            if M.iou(r["bbox"], c["bbox"]) > 0.60:
                r["cands"].append(c)
                r["bbox"] = M.union([r["bbox"], c["bbox"]])
                placed = True
                break
        if not placed:
            regions.append({"bbox": c["bbox"], "cands": [c]})
    kept = []
    for r in regions:
        best = max(r["cands"], key=lambda x: x["_quality"])
        if not has_vertical_rules(page, r["bbox"]) or best["ncols"] <= 1:
            grown = expand_region(page, r["bbox"])
            tg = textgrid_table(page, grown, page_index)
            if tg and tg["fill_ratio"] >= 0.55:
                # 三线表被框线策略压成 2–3 行时，单元格里会塞进多行数值（如
                # “84.4 83.9 82.1”），行列都丢了。textgrid 能按词行恢复出更多行、
                # 且列数不减少时，优先用 textgrid，不靠把行数阈值放宽。
                collapsed = (not has_vertical_rules(page, r["bbox"])
                             and best["nrows"] <= 3 and tg["nrows"] >= best["nrows"] + 2
                             and tg["ncols"] >= best["ncols"] and tg["fill_ratio"] >= 0.65)
                if collapsed:
                    best = tg
                elif (not has_vertical_rules(page, r["bbox"])
                      and tg["_quality"] >= best["_quality"] - 0.05):
                    best = tg
                elif best["ncols"] <= 1 and tg["ncols"] >= 3:
                    best = tg
        best.pop("_quality", None)
        # 重建网格后仍可能是“整页正文”（参考文献页）：无竖线且几乎铺满页面就判假表
        if (M.height(best["bbox"]) > 0.78 * page.rect.height
                and M.width(best["bbox"]) > 0.76 * page.rect.width
                and not has_vertical_rules(page, best["bbox"])):
            rejected.append({"strategy": best.get("method", "?"), "bbox": best["bbox"],
                             "reason": "page_text_block_after_grid"})
            continue
        kept.append(best)
    kept.sort(key=lambda x: (x["bbox"][1], x["bbox"][0]))
    kept = split_side_by_side(kept, page, page_index)
    kept.sort(key=lambda x: (x["bbox"][1], x["bbox"][0]))
    return kept, rejected


def has_vertical_rules(page, bbox) -> bool:
    """区域内是否存在竖线（有竖线说明是有框表，优先用框线策略）。"""
    try:
        drawings = page.get_drawings()
    except Exception:  # noqa: BLE001
        return False
    n = 0
    for d in drawings:
        for item in d.get("items", []):
            if item[0] != "l":
                continue
            p1, p2 = item[1], item[2]
            if abs(p1.x - p2.x) <= 1.2 and abs(p1.y - p2.y) > 8:
                x = p1.x
                ya, yb = min(p1.y, p2.y), max(p1.y, p2.y)
                if bbox[1] - 4 <= ya and yb <= bbox[3] + 4 and bbox[0] - 4 <= x <= bbox[2] + 4:
                    n += 1
        if n >= 2:
            return True
    return n >= 2


def expand_region(page, bbox):
    """把区域扩到与之纵向重叠的整行文字范围（修掉文字范围被截断的表格）。"""
    boxes = [bbox]
    for blk in page.get_text("blocks"):
        if blk[6] != 0:
            continue
        bb = M.rect(blk[:4])
        ov = max(0.0, min(bbox[3], bb[3]) - max(bbox[1], bb[1]))
        ovx = max(0.0, min(bbox[2], bb[2]) - max(bbox[0], bb[0]))
        if (ov > 0.35 * max(1.0, bbox[3] - bbox[1]) and ovx > 0.30 * max(1.0, bbox[2] - bbox[0])
                and bb[0] >= bbox[0] - 30):
            boxes.append(bb)
    return M.rect(M.union(boxes))


def _complete_grid(cells: list[dict], nrows: int, ncols: int, starts: list[float],
                   row_y: list[tuple[float, float]], right_edge: float) -> None:
    """补齐矩形网格：先钳住重叠跨度，再给真空档放空格子，不改动有文字的合并跨度。"""
    for r in range(nrows):
        row_cells = sorted([c for c in cells if c["row"] == r], key=lambda c: c["col"])
        for i, c in enumerate(row_cells):
            limit = row_cells[i + 1]["col"] if i + 1 < len(row_cells) else ncols
            c["colspan"] = max(1, min(int(c.get("colspan", 1)), limit - c["col"]))
    covered = set()
    for c in cells:
        for r in range(c["row"], c["row"] + c.get("rowspan", 1)):
            for col in range(c["col"], c["col"] + c.get("colspan", 1)):
                covered.add((r, col))
    for r in range(nrows):
        for col in range(ncols):
            if (r, col) in covered:
                continue
            x0 = starts[col]
            x1 = starts[col + 1] if col + 1 < ncols else right_edge
            cells.append({
                "row": r, "col": col, "rowspan": 1, "colspan": 1, "text": "",
                "bbox": [round(x0, 1), round(row_y[r][0], 1),
                         round(x1, 1), round(row_y[r][1], 1)],
            })
            covered.add((r, col))


def textgrid_table(page, bbox, page_index: int):
    """三线表/无框表重建：词→行→按表头列起点定列→回填单元格。"""
    words = page.get_text("words", clip=pymupdf.Rect(bbox))
    if len(words) < 12:
        return None
    heights = [w[3] - w[1] for w in words]
    heights.sort()
    mh = heights[len(heights) // 2] or 8.0
    rows = []
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        yc = (w[1] + w[3]) / 2
        if rows and abs(rows[-1]["y"] - yc) <= 0.55 * mh:
            rows[-1]["ws"].append(w)
            rows[-1]["y"] = sum((x[1] + x[3]) / 2 for x in rows[-1]["ws"]) / len(rows[-1]["ws"])
        else:
            rows.append({"y": yc, "ws": [w]})
    gap_th = max(4.0, 0.30 * mh)
    seg_rows = []
    for r in rows:
        segs, cur = [], None
        for w in sorted(r["ws"], key=lambda x: x[0]):
            if cur is None:
                cur = [w[0], w[2], w[4]]
            elif w[0] - cur[1] > gap_th:
                segs.append(cur)
                cur = [w[0], w[2], w[4]]
            else:
                joiner = "" if (M.CJK_RE.match(cur[2][-1:]) or M.CJK_RE.match(w[4][:1])) else " "
                cur[1] = w[2]
                cur[2] = cur[2] + joiner + w[4]
        if cur:
            segs.append(cur)
        seg_rows.append(segs)
    if len(seg_rows) < 2:
        return None
    row_y = [(min(w[1] for w in r["ws"]), max(w[3] for w in r["ws"])) for r in rows]
    # 列起点先用“段最多的一行”（并列取最上面一行）做基准：一页里数值行常有
    # 5 个段、表头只有 3 个段，直接用段最多行会漏掉 System 列；反过来把所有
    # 表头/数值段都并进来，又会把居中的“栏数”和其数值拆成两列。因此只从基准
    # 行上方的表头里补“明显在左右两端之外”的列标签（如 System）。
    # 只看表头区的前 3 行：再往后就会遇到数据行（数据行常有 5 个数值段，
    # 比 4 段的子表头更多），用它当列基准会把表头合并组挤错列。
    head_limit = min(len(seg_rows), 3)
    head_idx = max(range(head_limit), key=lambda i: (len(seg_rows[i]), -i))
    starts = sorted(s[0] for s in seg_rows[head_idx])
    for segs in seg_rows[: min(3, len(seg_rows))]:
        # 只从“纯文字表头行”补列，且要明显偏离已有列（>30pt）才补：
        # 像 Table 8 的 NER 下有两个 Fine-tune/Feature-based 子列，第二行表头
        # 会落在已有列中间；而数据行里的 “2 / 0.962 / 12.4%” 不能被当成新列。
        if re.search(r"\d", " ".join(s[2] for s in segs)):
            continue
        for s in segs:
            if min(abs(s[0] - x) for x in starts) > 30:
                starts.append(s[0])
    starts.sort()
    if len(starts) > 8:
        starts = sorted(s[0] for s in seg_rows[head_idx])
    if len(starts) < 2:
        return None
    ncols = len(starts)
    right_edge = max(bbox[2], max(s[1] for r in seg_rows for s in r))
    bounds = [(starts[i] + starts[i + 1]) / 2 for i in range(ncols - 1)]
    grid, spans_map = {}, {}
    table_center = (bbox[0] + bbox[2]) / 2
    table_width = max(1.0, bbox[2] - bbox[0])
    for ri, segs in enumerate(seg_rows):
        # 单段行：长句多半是“Published/Ours”这类分组小标题；居中且不含数字的短词
        # （如 Ours）也按跨整行处理，避免把分组标题压到第一列、右边补一堆空格。
        section = False
        if len(segs) == 1:
            txt = segs[0][2].strip()
            seg_center = (segs[0][0] + segs[0][1]) / 2
            above = seg_rows[ri - 1] if ri else []
            under_header = any(min(segs[0][1], a[1]) - max(segs[0][0], a[0])
                               > 0.5 * max(1.0, segs[0][1] - segs[0][0]) for a in above)
            section = (len(txt) >= 20
                       or (ncols >= 4 and not re.search(r"\d", txt) and not under_header
                           and abs(seg_center - table_center) <= 0.15 * table_width))
        for s in segs:
            if section:
                col, span = 0, ncols
            else:
                col = min(range(ncols), key=lambda i: abs(s[0] - starts[i]))
                span = 1
                while col + span < ncols and (s[0] + s[1]) / 2 > bounds[col + span - 1]:
                    span += 1
            key = (ri, col)
            if key in grid:
                grid[key]["text"] += " " + s[2]
                grid[key]["bbox"][2] = max(grid[key]["bbox"][2], round(s[1], 1))
            else:
                grid[key] = {"text": s[2], "bbox": [round(s[0], 1), round(row_y[ri][0], 1),
                                                   round(s[1], 1), round(row_y[ri][1], 1)]}
            spans_map[key] = max(spans_map.get(key, 1), span)
    cells = []
    for (ri, ci), val in grid.items():
        cells.append({
            "row": ri, "col": ci, "rowspan": 1, "colspan": spans_map.get((ri, ci), 1),
            "text": val["text"].strip(), "bbox": val["bbox"],
        })
    nrows = len(seg_rows)
    _complete_grid(cells, nrows, ncols, starts, row_y, right_edge)
    filled = sum(1 for c in cells if c["text"])
    cell_area = nrows * ncols
    fill = filled / max(1, cell_area)
    longest = max((len(c["text"]) for c in cells), default=0)
    if ncols < 3 or nrows < 2 or fill < 0.40 or longest > 70:
        return None
    spans = sum(1 for c in cells if c["colspan"] > 1)
    quality = round(fill + (0.06 if spans else 0.0) - (0.10 if fill < 0.7 else 0.0), 3)
    return {
        "id": None, "page": page_index + 1, "bbox": bbox, "nrows": nrows, "ncols": ncols,
        "cells": cells, "fill_ratio": round(fill, 3),
        "confidence": "medium" if fill >= 0.70 else "low",
        "method": "textgrid[header-anchored]", "caption": None,
        "continued_from": None, "continued_to": None, "image_only": False,
        "dropped_columns": 0, "dropped_rows": 0, "_quality": quality,
    }


def build_table(page, t, strategy: str, page_index: int, box) -> dict | None:
    raw = t.extract()
    cells_bbox = []
    xs, ys = set(), set()
    for r in range(t.row_count):
        row_cells = t.rows[r].cells
        for c in range(t.col_count):
            cell = row_cells[c]
            if cell is None:
                continue
            cb = M.rect(cell)
            cells_bbox.append((r, c, cb))
            xs.add(round(cb[0], 1))
            xs.add(round(cb[2], 1))
            ys.add(round(cb[1], 1))
            ys.add(round(cb[3], 1))
    if not cells_bbox:
        return None
    xedges = sorted(xs)
    yedges = sorted(ys)

    def idx(edges, v):
        best, dist = 0, 1e9
        for i, e in enumerate(edges):
            d = abs(e - v)
            if d < dist:
                best, dist = i, d
        return best

    grid = []
    filled = 0
    total = 0
    for r, c, cb in sorted(cells_bbox):
        row0, row1 = idx(yedges, cb[1]), idx(yedges, cb[3])
        col0, col1 = idx(xedges, cb[0]), idx(xedges, cb[2])
        text = _clip_text(page, cb)
        if not text and raw and r < len(raw) and c < len(raw[r]) and raw[r][c]:
            text = M.clean_text(str(raw[r][c])).strip()
        grid.append(
            {
                "row": row0,
                "col": col0,
                "rowspan": max(1, row1 - row0),
                "colspan": max(1, col1 - col0),
                "text": text,
                "bbox": cb,
            }
        )
        total += 1
        filled += 1 if text else 0

    nrows = len(yedges) - 1
    ncols = len(xedges) - 1
    if nrows < 1 or ncols < 1:
        return None
    cells, nrows, ncols, dropped_cols, dropped_rows = normalize_grid(grid, nrows, ncols)
    filled = sum(1 for c in cells if c["text"])
    total = max(1, len(cells))
    fill_ratio = filled / total
    strat_bonus = {"lines_strict": 0.16, "lines": 0.10, "text": 0.0}[strategy]
    quality = round(fill_ratio + strat_bonus - 0.06 * dropped_cols - 0.03 * dropped_rows, 3)
    conf = "high" if strategy == "lines_strict" and fill_ratio >= 0.55 else (
        "medium" if fill_ratio >= 0.35 else "low"
    )
    return {
        "id": None,
        "page": page_index + 1,
        "bbox": box,
        "nrows": nrows,
        "ncols": ncols,
        "cells": cells,
        "fill_ratio": round(fill_ratio, 3),
        "confidence": conf,
        "method": f"pymupdf.find_tables[{strategy}]",
        "caption": None,
        "continued_from": None,
        "continued_to": None,
        "image_only": False,
        "dropped_columns": dropped_cols,
        "dropped_rows": dropped_rows,
        "_quality": quality,
    }


def normalize_grid(cells, nrows, ncols):
    """去掉整列/整行皆空的伪列伪行（三线表常被切出空列），并重算跨度。"""
    occ_cols, occ_rows = set(), set()
    for c in cells:
        if not c["text"]:
            continue
        for j in range(c["col"], min(ncols, c["col"] + c["colspan"])):
            occ_cols.add(j)
        for i in range(c["row"], min(nrows, c["row"] + c["rowspan"])):
            occ_rows.add(i)
    cols_keep = sorted(occ_cols) or list(range(ncols))
    rows_keep = sorted(occ_rows) or list(range(nrows))
    cmap = {j: k for k, j in enumerate(cols_keep)}
    rmap = {i: k for k, i in enumerate(rows_keep)}
    out = []
    for c in cells:
        if c["col"] not in cmap or c["row"] not in rmap:
            continue
        span_cols = [j for j in range(c["col"], min(ncols, c["col"] + c["colspan"])) if j in cmap]
        span_rows = [i for i in range(c["row"], min(nrows, c["row"] + c["rowspan"])) if i in rmap]
        out.append({
            "row": rmap[c["row"]],
            "col": cmap[c["col"]],
            "rowspan": max(1, len(span_rows)),
            "colspan": max(1, len(span_cols)),
            "text": c["text"],
            "bbox": c["bbox"],
        })
    return out, len(rows_keep), len(cols_keep), ncols - len(cols_keep), nrows - len(rows_keep)


CAPTION_ROW = re.compile(r"^\s*(表|Table)\s*[0-9]+", re.I)


def extract_caption_rows(table: dict) -> bool:
    """表题被画进表格网格（中文期刊常见：表 3 + Table 3 两行横跨整表）时，把题注行拆出来。

    只处理表格最前面 1–2 行、非空格子 ≤3 个、且首格以“表 N / Table N”开头的情况；
    拆出后重排行号、缩表高，CSV 第一行回到真正的表头。
    """
    if table.get("caption") or table.get("nrows", 0) < 2:
        return False
    rows: dict[int, list[str]] = {}
    row_boxes: dict[int, list] = {}
    for c in table.get("cells", []):
        if c.get("row", 99) < 2 and (c.get("text") or "").strip():
            rows.setdefault(c["row"], []).append(c["text"].strip())
            row_boxes.setdefault(c["row"], []).append(c["bbox"])
    first = " ".join(rows.get(0, []))
    second = " ".join(rows.get(1, []))
    if not CAPTION_ROW.match(first):
        return False
    if len(rows.get(0, [])) + len(rows.get(1, [])) > 3:
        return False
    two = bool(second) and bool(re.match(r"^\s*(Table|表)\s*[0-9]+", second, re.I))
    k = 2 if two else 1
    cap = first + (" " + second if two else "")
    cap_box = [min(b[0] for b in row_boxes.get(0, [])), min(b[1] for b in row_boxes.get(0, [])),
               max(b[2] for b in row_boxes.get(k - 1, [])), max(b[3] for b in row_boxes.get(k - 1, []))]
    table["cells"] = [c for c in table["cells"] if c["row"] >= k]
    for c in table["cells"]:
        c["row"] -= k
    table["nrows"] = table["nrows"] - k
    table["caption"] = cap
    table["caption_bbox"] = cap_box
    m = re.match(r"^\s*(表|Table|Tab\.?)\s*([0-9]+)", cap, re.I)
    if m:
        table["label"] = f"{m.group(1)} {m.group(2)}"
        table["number"] = int(m.group(2))
    # 题注原文也算进表格块的覆盖文本，避免“原文有、输出没有”的漏段判定
    table["text_plain"] = (table.get("text_plain") or "") + (" " if table.get("text_plain") else "") + cap
    table["text"] = (table.get("text") or "") + (" " if table.get("text") else "") + cap
    top = min((c["bbox"][1] for c in table["cells"]), default=table["bbox"][1])
    table["bbox"] = [table["bbox"][0], top, table["bbox"][2], table["bbox"][3]]
    return True


def table_grid(table: dict):
    """按 (row,col) 铺回二维数组，用于 markdown/一致性检查。"""
    grid = [["" for _ in range(table["ncols"])] for _ in range(table["nrows"])]
    spans = []
    for cell in table["cells"]:
        r, c = cell["row"], cell["col"]
        if 0 <= r < table["nrows"] and 0 <= c < table["ncols"]:
            grid[r][c] = cell["text"]
        if cell["rowspan"] > 1 or cell["colspan"] > 1:
            spans.append(cell)
    return grid, spans


def to_csv(table: dict, path) -> str:
    """导出 CSV（UTF-8 BOM，Excel 直接打开不乱码）。合并单元格只在锚点写一次，其余位置留空。"""
    import csv
    grid, _ = table_grid(table)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        for row in grid:
            w.writerow([(c or "").replace("\n", " ") for c in row])
    return str(path)


def to_markdown(table: dict) -> str:
    grid, spans = table_grid(table)
    esc = lambda s: (s or "").replace("|", "\\|").replace("\n", "<br>")
    lines = ["| " + " | ".join(esc(c) for c in grid[0]) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(table["ncols"])) + " |")
    for row in grid[1:]:
        lines.append("| " + " | ".join(esc(c) for c in row) + " |")
    if spans:
        note = "; ".join(
            f"({c['row']},{c['col']})+{c['rowspan']}r×{c['colspan']}c" for c in spans
        )
        lines.append(f"<!-- merged cells: {note} -->")
    return "\n".join(lines)


def to_html(table: dict) -> str:
    grid, _ = table_grid(table)
    covered = set()
    cells = {(c["row"], c["col"]): c for c in table["cells"]}
    out = ["<table>"]
    for r in range(table["nrows"]):
        out.append("<tr>")
        for c in range(table["ncols"]):
            if (r, c) in covered:
                continue
            cell = cells.get((r, c))
            attrs = ""
            if cell and (cell["rowspan"] > 1 or cell["colspan"] > 1):
                if cell["rowspan"] > 1:
                    attrs += f' rowspan="{cell["rowspan"]}"'
                if cell["colspan"] > 1:
                    attrs += f' colspan="{cell["colspan"]}"'
                for rr in range(r, r + cell["rowspan"]):
                    for cc in range(c, c + cell["colspan"]):
                        if (rr, cc) != (r, c):
                            covered.add((rr, cc))
            text = (cell or {}).get("text", "") or grid[r][c]
            out.append(f"<td{attrs}>{_html_escape(text)}</td>")
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def _html_escape(s: str) -> str:
    return (
        (s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def merge_continuations(tables: list[dict], page_heights: dict) -> list[str]:
    """跨页续表合并：上一页底部表格与下一页顶部表格列数一致时拼接。"""
    merged_ids = []
    for prev, cur in zip(tables, tables[1:]):
        if cur["page"] != prev["page"] + 1:
            continue
        h_prev = page_heights.get(prev["page"], 842)
        h_cur = page_heights.get(cur["page"], 842)
        if prev["bbox"][3] < 0.72 * h_prev:
            continue
        if cur["bbox"][1] > 0.22 * h_cur:
            continue
        if abs(prev["ncols"] - cur["ncols"]) > 0:
            continue
        # 列边界需基本对齐，避免把相邻无关表格拼在一起
        px = [c["bbox"][0] for c in prev["cells"] if c["col"] == 0]
        cx = [c["bbox"][0] for c in cur["cells"] if c["col"] == 0]
        if not px or not cx or abs(min(px) - min(cx)) > 12:
            continue
        offset = prev["nrows"]
        for cell in cur["cells"]:
            cell["row"] += offset
        prev["cells"].extend(cur["cells"])
        prev["nrows"] += cur["nrows"]
        prev["bbox"] = M.union([prev["bbox"], cur["bbox"]])
        prev["continued_to"] = cur["page"]
        cur["continued_from"] = prev["page"]
        cur["absorbed_by"] = prev["id"]
        merged_ids.append(cur["id"])
    return merged_ids
