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
        if not has_vertical_rules(page, r["bbox"]):
            grown = expand_region(page, r["bbox"])
            tg = textgrid_table(page, grown, page_index)
            if tg and tg["fill_ratio"] >= 0.55 and tg["_quality"] >= best["_quality"] - 0.05:
                best = tg
        best.pop("_quality", None)
        kept.append(best)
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
        if ov > 0.35 * max(1.0, bbox[3] - bbox[1]) and bb[0] >= bbox[0] - 30:
            boxes.append(bb)
    return M.rect(M.union(boxes))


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
    head_idx = max(range(min(len(seg_rows), max(2, len(seg_rows) // 2))), key=lambda i: len(seg_rows[i]))
    starts = sorted(s[0] for s in seg_rows[head_idx])
    if len(starts) < 2:
        return None
    ncols = len(starts)
    right_edge = max(bbox[2], max(s[1] for r in seg_rows for s in r))
    bounds = [(starts[i] + starts[i + 1]) / 2 for i in range(ncols - 1)] + [right_edge + 1]
    grid, spans_map = {}, {}
    for ri, segs in enumerate(seg_rows):
        for s in segs:
            col = 0
            while col < len(bounds) - 1 and s[0] > bounds[col]:
                col += 1
            span = 1
            for k in range(col + 1, ncols):
                col_w = bounds[k] - bounds[k - 1]
                if s[1] > bounds[k - 1] + 0.45 * col_w:
                    span += 1
                else:
                    break
            key = (ri, col)
            if key in grid:
                grid[key]["text"] += " " + s[2]
                grid[key]["bbox"][2] = max(grid[key]["bbox"][2], round(s[1], 1))
            else:
                grid[key] = {"text": s[2], "bbox": [round(s[0], 1), round(bbox[1], 1), round(s[1], 1), round(bbox[3], 1)]}
            spans_map[key] = max(spans_map.get(key, 1), span)
    cells = []
    for (ri, ci), val in grid.items():
        cells.append({
            "row": ri, "col": ci, "rowspan": 1, "colspan": spans_map.get((ri, ci), 1),
            "text": val["text"].strip(), "bbox": val["bbox"],
        })
    nrows = len(seg_rows)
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
