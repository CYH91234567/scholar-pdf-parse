"""scholar-pdf-parse 主入口：把一篇科研 PDF 解析成可复核的结构化结果。

用法见 SKILL.md。典型调用：
  python parse_pdf.py paper.pdf -o out/ --assets on
  python parse_pdf.py scan.pdf -o out/ --ocr auto
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from sparse import (  # noqa: E402
    emit, formulas, layout, model as M, ocr as ocr_mod, qa, semantics, tables as tables_mod, textnorm,
)

VERSION = "1.3.0"


def parse_pages_spec(spec: str, total: int) -> list[int]:
    if not spec:
        return list(range(total))
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-")
            out.extend(range(int(a) - 1, int(b)))
        else:
            out.append(int(part) - 1)
    return [i for i in out if 0 <= i < total]


def col_of(box, cols):
    c = M.cx(box)
    for i, (c0, c1) in enumerate(cols):
        if c0 - 3 <= c <= c1 + 3:
            return i
    return 0 if c < cols[0][0] else len(cols) - 1


def row_conflicts(lines):
    """同一块内是否存在“纵向重叠、横向不相交”的行对——两栏被粘成一段的铁证。

    只对“像正文行”的长行计数：图内标签、公式上下标碎片也是纵向重叠且横向错开，
    但它们不是串栏证据，计入会全是假阳性。
    """
    n = 0
    for i, a in enumerate(lines):
        if len(M.visible_chars(a["text"]).strip()) < 18:
            continue
        for b in lines[i + 1:]:
            if len(M.visible_chars(b["text"]).strip()) < 18:
                continue
            ov = min(a["bbox"][3], b["bbox"][3]) - max(a["bbox"][1], b["bbox"][1])
            if ov <= 0.5 * min(M.height(a["bbox"]), M.height(b["bbox"])):
                continue
            if a["bbox"][2] < b["bbox"][0] - 20 or b["bbox"][2] < a["bbox"][0] - 20:
                n += 1
    return n


def make_unit(page, bbox, column, kind, text, rich, size, bold, lines, method, source, conf, spanning):
    return {
        "page": page,
        "bbox": M.rect(bbox),
        "column": column,
        "kind": kind,
        "text": rich,
        "text_plain": text,
        "size": round(size, 2),
        "bold": bold,
        "lines": [ln["id"] for ln in lines],
        "columns_used": sorted({ln["column"] for ln in lines}),
        "max_x_jump": sum(1 for a, b in zip(lines, lines[1:]) if b["bbox"][0] < a["bbox"][0] - 24),
        "row_conflicts": row_conflicts(lines),
        "method": method,
        "source": source,
        "confidence": conf,
        "spanning": spanning,
    }


def merge_paragraph_tails(blocks, page_meta, body_size, lexicon=None):
    """把“被图表/通栏元素切断的段尾小块”接回上一段。

    判据：上一段未以终止标点收尾、上一段是满栏行、下一块紧贴其下且同栏对齐、
    且下一块以汉字或小写字母开头（像同一句话的延续）。返回合并记录，便于复核。
    """
    out, records = [], []
    for cur in blocks:
        prev = out[-1] if out else None
        if prev is None or prev["kind"] != "paragraph" or cur["kind"] != "paragraph":
            out.append(cur)
            continue
        if cur["page"] not in (prev["page"], prev["page"] + 1):
            out.append(cur)
            continue
        pt = prev["text_plain"].rstrip()
        ct = cur["text_plain"].lstrip()
        if not pt or pt[-1:] in "。．.!！?？:：;；":
            out.append(cur)
            continue
        if not ct or not (M.CJK_RE.match(ct[:1]) or ct[:1].islower()):
            out.append(cur)
            continue
        pm = page_meta[prev["page"] - 1] or {}
        gap = cur["bbox"][1] - prev["bbox"][3]
        col_boxes = pm.get("column_boxes") or []
        same_row = gap < -0.4 * body_size and cur["bbox"][3] > prev["bbox"][1] + 0.4 * body_size
        if same_row:
            # 同一行被水平切成两块（宽行内联公式/长句），按空格接回
            if cur["bbox"][0] - prev["bbox"][2] > 2.0 * body_size or cur["column"] != prev["column"]:
                out.append(cur)
                continue
        else:
            if gap < -1.5 or gap > 1.15 * body_size:
                # 跨栏底→次栏顶：版面上同一段的续写
                col_boundary = (
                    prev["column"] >= 0 and cur["column"] == prev["column"] + 1
                    and len(col_boxes) > cur["column"]
                    and prev["bbox"][3] >= col_boxes[prev["column"]][1] - 1.5 * body_size
                    and cur["bbox"][1] <= 0.18 * pm.get("height", 800)
                )
                # 跨页底→次页顶
                page_boundary = (
                    cur["page"] == prev["page"] + 1
                    and prev["bbox"][3] >= 0.86 * pm.get("height", 800)
                    and cur["bbox"][1] <= 0.14 * (page_meta[cur["page"] - 1] or {}).get("height", 800)
                    and abs(prev["bbox"][0] - cur["bbox"][0]) <= 3.2 * body_size
                )
                if not (col_boundary or page_boundary):
                    out.append(cur)
                    continue
            else:
                if prev["column"] != cur["column"]:
                    out.append(cur)
                    continue
                if prev["column"] >= 0 and abs(prev["bbox"][0] - cur["bbox"][0]) > 3.2 * body_size:
                    out.append(cur)
                    continue
        col_boxes = pm.get("column_boxes") or []
        colw = 0.0
        if prev["column"] >= 0 and prev["column"] < len(col_boxes):
            c0, c1 = col_boxes[prev["column"]]
            colw = max(1.0, c1 - c0)
        elif col_boxes:
            colw = max(1.0, col_boxes[-1][1] - col_boxes[0][0])
        if colw and M.width(prev["bbox"]) < 0.5 * colw:
            out.append(cur)  # 上一段本身是短行（例如居中公式残片），不接
            continue
        joiner = "" if (M.CJK_RE.match(pt[-1:]) or M.CJK_RE.match(ct[:1])) else " "
        # 跨栏/跨页接回时，行末断词也要一并处理（"auto- st" + "ructures" → autostructures）
        prev["text_plain"] = textnorm.normalize(pt + joiner + ct, lexicon)
        prev["text"] = textnorm.normalize(prev["text"].rstrip() + joiner + cur["text"].lstrip(), lexicon)
        prev["bbox"] = M.rect(M.union([prev["bbox"], cur["bbox"]]))
        prev.setdefault("merged_block_ids", []).append(cur["id"])
        if cur["page"] != prev["page"]:
            # 跨页接回：内容落在上一页的块里，自检按页核算时要记得把这一页也算上
            prev.setdefault("extra_pages", []).append(cur["page"])
        cur["merged_into"] = prev["id"]
        records.append({"into": prev["id"], "from": cur["id"], "page": cur["page"]})
    return records


def order_units(units, content_box):
    """跨栏元素切横带，带内按栏号+纵坐标排序；无跨栏元素时整页按栏序读。"""
    if not units:
        return []
    units = sorted(units, key=lambda u: (u["bbox"][1], u["bbox"][0]))
    wide = sorted([u for u in units if u.get("spanning")], key=lambda u: u["bbox"][1])
    if not wide:
        return sorted(units, key=lambda u: (u["column"], u["bbox"][1], u["bbox"][0]))
    ordered, used = [], set()
    y = content_box[1]
    for w in wide:
        band = [
            u for u in units
            if id(u) not in used and not u.get("spanning") and in_band(u, y, w["bbox"][1])
        ]
        ordered.extend(sorted(band, key=lambda u: (u["column"], u["bbox"][1], u["bbox"][0])))
        used.update(id(u) for u in band)
        if id(w) not in used:
            ordered.append(w)
            used.add(id(w))
        y = max(y, w["bbox"][3])
    rest = [u for u in units if id(u) not in used]
    rest.sort(key=lambda u: (u["column"], u["bbox"][1], u["bbox"][0]))
    ordered.extend(rest)
    return ordered


def in_band(u, y0, y1) -> bool:
    h = max(1.0, u["bbox"][3] - u["bbox"][1])
    overlap = max(0.0, min(u["bbox"][3], y1) - max(u["bbox"][1], y0))
    return overlap / h >= 0.35


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Parse a scholarly PDF into verifiable structured output.")
    ap.add_argument("pdf")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--pages", default="", help="如 1-5 或 1,3,7；默认全篇")
    ap.add_argument("--lang", default="auto", choices=["auto", "zh", "en"])
    ap.add_argument("--ocr", default="auto", choices=["auto", "force", "off", "agent"])
    ap.add_argument("--assets", default="on", choices=["on", "off"])
    ap.add_argument("--assets-dpi", type=int, default=200)
    ap.add_argument("--equation-render", default="latex", choices=["latex", "raw"])
    ap.add_argument("--merge-continuation", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    t0 = time.time()
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    for sub in ("figures", "tables", "equations"):
        (outdir / "assets" / sub).mkdir(parents=True, exist_ok=True)

    status = {
        "version": f"scholar-pdf-parse {VERSION}",
        "status": "success",
        "reasons": [],
        "warnings": [],
        "notes": [],
        "inputs": {"pdf": str(Path(args.pdf)), "pages": args.pages or "all"},
        "options": {
            "ocr": args.ocr, "assets": args.assets, "lang": args.lang,
            "equation_render": args.equation_render, "merge_continuation": args.merge_continuation,
        },
    }
    try:
        doc, info = layout.open_document(args.pdf)
    except layout.DocumentError as exc:
        status["status"] = "unsupported"
        status["reasons"].append(str(exc))
        emit.dump_json(outdir / "run_status.json", status)
        if not args.quiet:
            print(json.dumps({"status": "unsupported", "reasons": status["reasons"]}, ensure_ascii=False))
        return 3

    sha = hashlib.sha256(Path(args.pdf).read_bytes()).hexdigest()[:32]
    pages_idx = parse_pages_spec(args.pages, doc.page_count)
    labels = layout.printed_labels(doc)
    warnings = []
    ocr_pages = []
    raw_texts = {}
    med_chars = 0
    if pages_idx:
        sample = [len(doc[j].get_text("text").strip()) for j in range(doc.page_count)]
        med_chars = sorted(sample)[len(sample) // 2] if sample else 0

    pages = []
    for i in pages_idx:
        page = doc[i]
        raw = page.get_text("text")
        htext, hstat = layout.horizontal_text(page)
        raw_texts[i] = htext
        chars = len(raw.strip())
        garbled = chars > 0 and (len(M.PUA_RE.findall(raw)) + raw.count("\ufffd")) / chars > 0.05
        is_scan = ocr_mod.page_is_scanned(page, med_chars)
        pg = {
            "index": i, "page": page, "_page": page,
            "width": page.rect.width, "height": page.rect.height,
            "chars": chars, "scanned": bool(is_scan), "garbled": bool(garbled),
            "vertical_lines": hstat["vertical_lines"], "image_text_lines": hstat["image_text_lines"],
            "ocr": None, "lines": [], "images": [], "tables_raw": [], "tables_rejected": [],
        }
        want_ocr = args.ocr == "force" or (is_scan and args.ocr in ("auto", "agent")) or (garbled and args.ocr in ("auto", "agent", "force"))
        if want_ocr and args.ocr == "agent":
            pg["ocr"] = {"engine": "agent_vision", "status": "pending"}
            warnings.append(f"p{i + 1}: 指定视觉识读，脚本不生成文字层（见 preview/）")
            ocr_mod.render_pages_for_vision(doc, outdir / "preview", pages=[i])
        elif want_ocr:
            try:
                got = ocr_mod.ocr_page(page, i)
                # 竖排/侧边戳（arXiv 编号条、图表竖标）不是横排正文，OCR 结果里先剔掉
                got["lines"] = [
                    ln for ln in got["lines"]
                    if (ln["bbox"][2] - ln["bbox"][0]) >= 0.55 * (ln["bbox"][3] - ln["bbox"][1])
                ]
                pg["lines"] = got["lines"]
                pg["ocr"] = got.get("ocr")
                if pg["lines"]:
                    ocr_pages.append(i + 1)
                else:
                    warnings.append(f"p{i + 1}: OCR 未识别出文本行")
            except ocr_mod.OCRUnavailable as exc:
                warnings.append(f"p{i + 1}: {exc}")
                pg["ocr"] = {"engine": "none", "failed": True}
                pngs = ocr_mod.render_pages_for_vision(doc, outdir / "preview", pages=[i])
                status["status"] = "partial"
                status["reasons"].append("OCR 依赖缺失，已渲染页面图供视觉识读")
                status["vision_pages"] = pngs
        else:
            got = layout.page_lines(page, i, pg["width"], pg["height"])
            pg["lines"], pg["images"] = got["lines"], got["images"]
            pg["vcands"] = [] if pg["images"] else layout.vector_clusters(page, pg["width"], pg["height"])
            if is_scan and args.ocr == "off":
                warnings.append(f"p{i + 1}: 无有效文字层且 OCR 关闭，该页仅有图像")
                status["status"] = "partial"
        if not pg["scanned"]:
            pg["tables_raw"], pg["tables_rejected"] = tables_mod.find_tables(page, i)
        pages.append(pg)

    layout.merge_margin_numbers(pages)
    chrome_ids = layout.detect_chrome(pages, len(pages))
    # 纯矢量图候选：整页没有位图时，按绘图簇补检；同一 bbox 在 ≥3 页重复出现的是装饰/水印，不算图
    vec_counts = {}
    for pg in pages:
        pg.setdefault("vcands", [])
        for b in pg["vcands"]:
            sig = tuple(round(v) for v in b)
            vec_counts[sig] = vec_counts.get(sig, 0) + 1
    # 覆盖率核算的“原文”要先按行精确扣掉页眉页脚：同一页页眉可能有多种写法（“自动化学报”“自 动 化 学 报 50卷”），
    # 只按固定字符串做全局替换会漏，残留下来就恒被判成漏字
    for i, pg in enumerate(pages):
        for ln in pg["lines"]:
            if not ln.get("chrome"):
                continue
            pat = qa.chrome_re(ln["text"])
            if pat is not None:
                raw_texts[i] = pat.sub("", raw_texts[i])
    body_size = layout.body_font_size(pages)
    layout.mark_footnotes(pages, body_size)

    for pg in pages:
        for t in pg["tables_raw"]:
            for ln in pg["lines"]:
                if ln.get("source") != "ocr" and M.overlap_ratio(ln["bbox"], t["bbox"]) > 0.55:
                    ln["in_table"] = True

    blocks = []
    page_meta = [None] * doc.page_count
    for pg in pages:
        body = [ln for ln in pg["lines"]
                if not ln["chrome"] and not ln["footnote"] and not ln["in_table"]
                and not ln.get("chip") and not ln.get("absorbed")]
        if body:
            cx0 = min(ln["bbox"][0] for ln in body)
            cx1 = max(ln["bbox"][2] for ln in body)
        else:
            cx0, cx1 = 0.0, pg["width"]
        content_w = max(1.0, cx1 - cx0)
        # 行尾公式编号是独立小片段（"…(1)"贴在右边界），先摘出来，别让它粘到下一段开头
        for ln in pg["lines"]:
            if ln.get("chip") or ln.get("in_table") or ln.get("footnote"):
                continue
            if re.fullmatch(r"[(（]\d{1,4}[)）]", ln["text"].strip()) and \
                    M.cx(ln["bbox"]) > cx0 + 0.55 * content_w:
                ln["chip"] = "eq_number"
        gutters, cols = layout.detect_gutters(body, cx0, cx1, pg["width"])
        layout.assign_columns(pg["lines"], cols, gutters, content_w)
        col_ws = layout.column_widths(cols, body)
        units = []
        for cidx, (c0, c1) in enumerate(cols):
            # 通栏行（spanning）走下面的专用分组，绝不能在这里再收一遍，否则同一行会输出两次
            lines = [ln for ln in body if ln["column"] == cidx and not ln["spanning"]]
            for grp in layout.group_paragraphs(lines, col_ws[cidx], body_size, cidx):
                src = grp["lines"][0].get("source", "text_layer")
                conf = "high"
                if src == "ocr":
                    conf = "low" if min(ln.get("score", 1.0) for ln in grp["lines"]) < 0.60 else "medium"
                col_out = cidx + (grp.get("sub_column", 0) if len(cols) == 1 else 0)
                units.append(make_unit(
                    pg["index"] + 1, M.union([ln["bbox"] for ln in grp["lines"]]), col_out, "paragraph",
                    grp["text"], grp["text_rich"],
                    sum(ln["size"] for ln in grp["lines"]) / len(grp["lines"]),
                    any(ln["bold"] for ln in grp["lines"]), grp["lines"],
                    "pymupdf_text_layer" if src == "text_layer" else "rapidocr", src, conf,
                    grp["lines"][0]["spanning"],
                ))
        span_lines = [ln for ln in body if ln["spanning"]]
        if span_lines:
            for grp in layout.group_paragraphs(span_lines, content_w, body_size, -1):
                src = grp["lines"][0].get("source", "text_layer")
                cross_cols = {ln["bbox"][0] < gutters[0] - 3 for ln in grp["lines"]} if gutters else set()
                true_span = M.width(M.union([ln["bbox"] for ln in grp["lines"]])) > 0.62 * content_w
                units.append(make_unit(
                    pg["index"] + 1, M.union([ln["bbox"] for ln in grp["lines"]]),
                    -1 if true_span else col_of(M.union([ln["bbox"] for ln in grp["lines"]]), cols), "paragraph",
                    grp["text"], grp["text_rich"],
                    sum(ln["size"] for ln in grp["lines"]) / len(grp["lines"]),
                    any(ln["bold"] for ln in grp["lines"]), grp["lines"],
                    "pymupdf_text_layer" if src == "text_layer" else "rapidocr", src,
                    "low" if src == "ocr" and min(ln.get("score", 1.0) for ln in grp["lines"]) < 0.6 else "high",
                    true_span,
                ))
        for t in pg["tables_raw"]:
            wide = M.width(t["bbox"]) > 0.70 * content_w
            t.update({
                "kind": "table", "column": -1 if wide else col_of(t["bbox"], cols),
                "text": "", "text_plain": "", "spanning": wide, "order": None,
            })
            units.append(t)
        for im in layout.merge_images(pg["images"], pg["width"], pg["height"]):
            wide = M.width(im["bbox"]) > 0.70 * content_w
            units.append({
                "page": pg["index"] + 1, "bbox": im["bbox"], "column": -1 if wide else col_of(im["bbox"], cols),
                "kind": "figure", "text": "", "text_plain": "", "size": 0.0, "bold": False,
                "lines": [], "columns_used": [], "max_x_jump": 0,
                "method": "image_block", "source": "pdf_image", "confidence": "high",
                "spanning": wide, "order": None,
            })
        # 纯矢量图（示意图/流程图/曲线图）没有位图对象，按最大绘图簇补一个图块
        if not pg["images"]:
            for vb in pg.get("vcands", []):
                if vec_counts.get(tuple(round(v) for v in vb), 0) >= 3:
                    continue
                if any(M.overlap_ratio(vb, t["bbox"]) > 0.5 for t in pg["tables_raw"]):
                    continue
                wide = M.width(vb) > 0.70 * content_w
                units.append({
                    "page": pg["index"] + 1, "bbox": list(vb), "column": -1 if wide else col_of(vb, cols),
                    "kind": "figure", "text": "", "text_plain": "", "size": 0.0, "bold": False,
                    "lines": [], "columns_used": [], "max_x_jump": 0,
                    "method": "vector_cluster", "source": "pdf_drawing", "confidence": "medium",
                    "spanning": wide, "order": None,
                })
                break
        fn_lines = [ln for ln in pg["lines"] if ln["footnote"]]
        for grp in layout.group_paragraphs(fn_lines, content_w, body_size, 0):
            fnu = make_unit(
                pg["index"] + 1, M.union([ln["bbox"] for ln in grp["lines"]]), 0, "footnote",
                grp["text"], grp["text_rich"],
                sum(ln["size"] for ln in grp["lines"]) / len(grp["lines"]),
                False, grp["lines"], "pymupdf_text_layer", "text_layer", "high", False,
            )
            fnu["is_footnote"] = True
            units.append(fnu)
        # 单栏页没有“栏”可串：图内并排标签（如两个子图标题）会被误判成串栏，直接不计
        if len(cols) == 1:
            for u in units:
                u["row_conflicts"] = 0
                u["row_conflicts_muted"] = "single_column"
        ordered = order_units(units, (cx0, 0, cx1, pg["height"]))
        for k, u in enumerate(ordered):
            u["order"] = k
        blocks.extend(ordered)
        page_meta[pg["index"]] = {
            "page": pg["index"] + 1,
            "printed": labels[pg["index"]] if pg["index"] < len(labels) else str(pg["index"] + 1),
            "width": round(pg["width"], 1), "height": round(pg["height"], 1),
            "chars": pg["chars"], "scanned": bool(pg["scanned"] and pg["chars"] < 40),
            "garbled": bool(pg["garbled"]),
            "columns": len(cols),
            "column_boxes": [[round(c0, 1), round(c1, 1)] for c0, c1 in cols],
            "gutters": [round(g, 1) for g in gutters],
            "ocr": pg["ocr"], "tables": len(pg["tables_raw"]),
            "tables_rejected": [r for r in pg["tables_rejected"]][:4],
        }
    for i in range(doc.page_count):
        if page_meta[i] is None:
            page_meta[i] = {"page": i + 1, "printed": labels[i] if i < len(labels) else str(i + 1),
                            "width": 0, "height": 0, "chars": 0, "scanned": False, "garbled": False,
                            "columns": 0, "column_boxes": [], "gutters": [], "ocr": None,
                            "tables": 0, "tables_rejected": [], "not_processed": True}

    # 文本修复：行末断词、粘连单词、汉字间多余空格、标点后缺空格。
    # 词表来自本文档自身（同一复合词/单词在文中别处的写法），不依赖外部词典。
    lex_texts = [b.get("text_plain", "") for b in blocks]
    lex_texts += [c["text"] for b in blocks if b["kind"] == "table" for c in b.get("cells", [])]
    lexicon = textnorm.build_lexicon(lex_texts)
    for b in blocks:
        if b["kind"] in ("paragraph", "heading", "caption", "title", "abstract", "keywords",
                         "authors", "affiliation", "reference_group", "footnote"):
            b["text_plain"] = textnorm.normalize(b["text_plain"], lexicon)
            b["text"] = textnorm.normalize(b["text"], lexicon)
        elif b["kind"] == "table":
            for c in b.get("cells", []):
                c["text"] = textnorm.normalize(c["text"], lexicon)

    # 跨页续接（在编号前判定，便于可选合并）
    cont = []
    for prev, cur in zip(blocks, blocks[1:]):
        if cur["kind"] != "paragraph" or prev["kind"] not in ("paragraph", "equation"):
            continue
        if cur["page"] != prev["page"] + 1:
            continue
        if prev["text_plain"].rstrip()[-1:] in "。．.!！?？:：":
            continue
        head = cur["text_plain"].lstrip()[:1]
        if head and head.islower():
            cur["continues_prev_obj"] = prev
            cont.append({"prev_page": prev["page"], "cur_page": cur["page"],
                         "prev": prev, "cur": cur})
    merged_notes = []
    if args.merge_continuation:
        drop = []
        for pair in cont:
            prev, cur = pair["prev"], pair["cur"]
            joiner = "" if (M.CJK_RE.match(prev["text_plain"][-1:]) or M.CJK_RE.match(cur["text_plain"][:1])) else " "
            prev["text_plain"] = textnorm.normalize(prev["text_plain"].rstrip() + joiner + cur["text_plain"].lstrip(), lexicon)
            prev["text"] = textnorm.normalize(prev["text"].rstrip() + joiner + cur["text"].lstrip(), lexicon)
            prev["bbox"] = M.rect(M.union([prev["bbox"], cur["bbox"]]))
            prev.setdefault("merged_block_ids", []).append(cur)
            drop.append(id(cur))
            merged_notes.append({"merged_into": None, "from_page": cur["page"]})
        blocks = [b for b in blocks if id(b) not in drop]

    lang = args.lang if args.lang != "auto" else M.guess_lang("".join(list(raw_texts.values())[:2]))
    # 合并前先编号（合并记录要引用块 id），合并后再重排一次，保证输出里 id 连续
    s_no = t_no = f_no = 0
    for b in blocks:
        if b["kind"] == "table":
            t_no += 1
            b["id"] = f"T{t_no:03d}"
        elif b["kind"] == "figure":
            f_no += 1
            b["id"] = f"F{f_no:03d}"
        else:
            s_no += 1
            b["id"] = f"S{s_no:03d}"
    # 版面被图表切断时，段尾会落在独立小块里；先按“未收尾 + 紧邻同栏 + 行首无标点”把它们接回去
    tail_merges = merge_paragraph_tails(blocks, page_meta, body_size, lexicon)
    if tail_merges:
        blocks = [b for b in blocks if not b.get("merged_into")]
        status["notes"].append(f"段尾接回 {len(tail_merges)} 处（版面被图表切断的残段，属正常排版行为）")
    # 合并完再编号，保证 id 连续（被接回的块不再单独出现在输出里）
    s_no = t_no = f_no = 0
    for b in blocks:
        if b["kind"] == "table":
            t_no += 1
            b["id"] = f"T{t_no:03d}"
        elif b["kind"] == "figure":
            f_no += 1
            b["id"] = f"F{f_no:03d}"
        else:
            s_no += 1
            b["id"] = f"S{s_no:03d}"
    meta = semantics.detect_meta(blocks, body_size)
    meta["lang"] = lang
    sections, _ = semantics.build_sections(blocks, body_size)
    semantics.assign_sections(blocks, sections)
    refs_ids = {s["id"] for s in sections if s["canonical"] == "references"}
    sec_by_id = {s["id"]: s for s in sections}
    for b in blocks:
        b["section_refs"] = b.get("section_id") in refs_ids
        if b.get("section_id") in sec_by_id:
            b["section_title"] = sec_by_id[b["section_id"]]["title"]

    semantic_caps = semantics.find_captions(blocks)
    semantics.associate_captions(blocks, {p["page"]: p["height"] for p in page_meta if p})

    # 末页成组的小图（作者头像、二维码等）既无题注、面积又小：按版式 noise 处理，
    # 不冒充“图”，否则 fig 数虚高且每张都缺题注。>=3 张同页才判，避免误刪单张真图。
    by_page: dict[int, list] = {}
    for b in blocks:
        if b["kind"] == "figure" and not b.get("caption"):
            pm = page_meta[b["page"] - 1]
            area = M.width(b["bbox"]) * M.height(b["bbox"]) / max(1.0, pm["width"] * pm["height"])
            if area < 0.03:
                by_page.setdefault(b["page"], []).append(b)
    dropped = []
    for page, items in by_page.items():
        if len(items) >= 3:
            for b in items:
                b["role"] = "decorative"
                dropped.append(b["id"])
    if dropped:
        blocks = [b for b in blocks if b.get("role") != "decorative"]
        status["notes"].append(f"版式小图 {len(dropped)} 张（无题注、面积 <3%）按装饰层忽略：{', '.join(dropped)}")

    # 图表编号单独抽出来：面板级 figure 块可以共享同一题注，但编号必须能对齐原文
    for b in blocks:
        if b["kind"] not in ("figure", "table") or not b.get("caption"):
            continue
        m = re.match(r"^\s*(图|表|Figure|Fig\.?|Table|Tab\.?)\s*([0-9]+)", b["caption"], re.I)
        if m:
            b["label"] = f"{m.group(1)} {m.group(2)}"
            b["number"] = int(m.group(2))

    eq_no = 0
    equations = []
    page_by_no = {pg["index"] + 1: pg for pg in pages}
    for b in blocks:
        if b["kind"] != "paragraph":
            continue
        col_box = None
        boxes = page_meta[b["page"] - 1]["column_boxes"]
        if b["column"] >= 0 and b["column"] < len(boxes):
            col_box = tuple(boxes[b["column"]])
        if formulas.looks_display_equation(b, col_box, body_size, lang):
            eq_no += 1
            eq = formulas.build_equation(b, eq_no)
            eq["block_id"] = b["id"]
            b["kind"] = "equation"
            b["equation"] = eq
            equations.append(eq)

    # 公式常被拆成“主体 + 右上碎片 + 行尾编号”，三块要拼回一个公式，编号才不丢
    def _on_same_row(eq, box, page_h):
        ey0, ey1 = eq["bbox"][1], eq["bbox"][3]
        oy0, oy1 = box[1], box[3]
        ov = min(ey1, oy1) - max(ey0, oy0)
        if ov < 0.5 * min(ey1 - ey0, oy1 - oy0):
            return False
        return abs((oy0 + oy1) / 2 - (ey0 + ey1) / 2) < 0.025 * page_h

    for eq in equations:
        page_h = page_meta[eq["page"] - 1]["height"]
        page_w = page_meta[eq["page"] - 1]["width"]
        chip_seen = False
        # (a) 行尾编号：独立 chip 行
        for ln in page_by_no[eq["page"]]["lines"]:
            if ln.get("chip") != "eq_number" or eq["number"] is not None:
                continue
            if _on_same_row(eq, ln["bbox"], page_h) and ln["bbox"][0] > eq["bbox"][0]:
                eq["number"] = re.sub(r"\D", "", ln["text"])
                ln["absorbed_by"] = eq["id"]
        # (b) 同行数学碎片：并回公式正文，避免被当成独立段落输出
        frags = [
            ob for ob in blocks
            if ob["page"] == eq["page"] and ob["id"] != eq["block_id"]
            and ob["kind"] == "paragraph"
            and _on_same_row(eq, ob["bbox"], page_h)
            and len(M.visible_chars(ob["text_plain"]).strip()) <= 26
            and (formulas.math_score(ob["text_plain"]) >= 0.40 or not re.search(r"[A-Za-z]{4,}", ob["text_plain"])
                 or re.search(r"\(\d{1,4}\)", ob["text_plain"]))
            and ob["bbox"][0] >= eq["bbox"][0] - 4
            and ob["bbox"][0] - eq["bbox"][2] < 0.45 * page_w
        ]
        frags.sort(key=lambda o: (0 if o["bbox"][0] < eq["bbox"][2] - 4 else 1, o["bbox"][0]))
        for ob in frags:
            s = ob["text_plain"].strip()
            m = re.search(r"\((\d{1,4})\)", s)
            tail = s
            if m and eq["number"] is None:
                eq["number"] = m.group(1)
                tail = (s[: m.start()] + s[m.end():]).strip()
                chip_seen = True
            if tail:
                eq["raw"] = (eq["raw"] + tail).strip()
                rich_tail = ob.get("text") or tail
                eq["raw_rich"] = (eq.get("raw_rich", "") + " " + rich_tail).strip()
            eq["latex"] = formulas.to_latex(eq.get("raw_rich") or eq["raw"])
            ob["kind"] = "equation_fragment"
            ob["absorbed_by"] = eq["id"]
        # (c) 同一行/上一行里出现过“(n)”但没认领到手 → 记为丢失；压根没有编号就是“本来无编号”
        for ob in blocks:
            if ob["page"] != eq["page"] or ob["kind"] != "paragraph":
                continue
            if abs(M.cy(ob["bbox"]) - M.cy(eq["bbox"])) <= 0.03 * page_h and re.search(r"\(\d{1,4}\)", ob["text_plain"]):
                chip_seen = True
        eq["number_status"] = "attached" if eq["number"] else ("lost" if chip_seen else "absent")
        eq["number_unresolved"] = eq["number_status"] == "lost"

    # (d) “where …”续行并回上一条公式：多行公式的第二行不该单独成块
    for eq in equations:
        prev = None
        for ob in blocks:
            if ob["id"] == eq["block_id"]:
                break
            if ob["page"] == eq["page"] and ob["kind"] == "equation" and ob.get("equation") and \
                    ob["equation"]["number_status"] != "lost":
                prev = ob
        if prev is None:
            continue
        if not re.match(r"(where|with|其中|式中)", eq["raw"].strip(), re.I):
            continue
        gap = eq["bbox"][1] - prev["bbox"][3]
        if gap < -2 or gap > 1.7 * body_size:
            continue
        if eq["bbox"][0] < prev["bbox"][0] + 0.25 * body_size:
            continue
        prev["equation"]["raw"] = (prev["equation"]["raw"] + "  " + eq["raw"]).strip()
        prev["equation"]["raw_rich"] = (
            prev["equation"].get("raw_rich", prev["equation"]["raw"]) + "  "
            + eq.get("raw_rich", eq["raw"])).strip()
        prev["equation"]["latex"] = formulas.to_latex(prev["equation"].get("raw_rich") or prev["equation"]["raw"])
        prev["bbox"] = M.rect(M.union([prev["bbox"], eq["bbox"]]))
        tail_txt = eq.get("text_plain") or eq["raw"]
        prev["text_plain"] = prev["text_plain"].rstrip() + " " + tail_txt.lstrip()
        prev["text"] = prev["text"].rstrip() + " " + (eq.get("text") or tail_txt).lstrip()
        # 块本身也要标掉，否则同一行会以 $$ 再输出一遍
        eq["kind"] = "equation_fragment"
        eq["absorbed_by"] = prev["id"]
        for ob in blocks:
            if ob["id"] == eq["block_id"]:
                ob["kind"] = "equation_fragment"
                ob["equation"] = eq
                ob["absorbed_by"] = prev["id"]
                ob["merged_into"] = prev["id"]
                break
        equations[:] = [x for x in equations if x["id"] != eq["id"]]

    # (e) 收尾：仍未被任何公式认领的 equation_fragment，若其文字已出现在某条公式里，
    # 就是重复碎片（拆分/合并留下的残片），标掉并从块流移除，避免“块数 ≠ 锚点数”。
    def _compact(s: str) -> str:
        return re.sub(r"\s+", "", M.visible_chars(s or ""))

    for ob in blocks:
        if ob["kind"] != "equation_fragment" or ob.get("absorbed_by"):
            continue
        key = _compact(ob["text_plain"])
        if not key:
            continue
        for eq in equations:
            if key in _compact(eq.get("raw", "")):
                ob["absorbed_by"] = eq["id"]
                ob["merged_into"] = eq["id"]
                break

    blocks = [b for b in blocks if not b.get("merged_into") and not b.get("absorbed_by")]

    references = semantics.split_references(blocks, lang)
    for b in blocks:
        if b["kind"] == "paragraph" and semantics._is_bio(b["text_plain"]):
            b["kind"] = "bio"  # 作者简介是独立单元，不参与正文段落接续判定
    for b in blocks:
        if b["kind"] == "reference_group":
            b["reference_entries"] = [r for r in references if r["block_id"] == b["id"]]

    footnotes = semantics.collect_footnotes(blocks)
    chrome_items = [
        {"page": pg["index"] + 1, "bbox": ln["bbox"], "text": ln["text"]}
        for pg in pages for ln in pg["lines"] if ln["chrome"]
    ]
    table_list = [b for b in blocks if b["kind"] == "table"]
    figure_list = [b for b in blocks if b["kind"] == "figure"]
    for t in table_list:
        if tables_mod.extract_caption_rows(t):
            status["notes"].append(f"{t['id']}: 表题占用了首行，已拆出为 caption（表体 {t['nrows']} 行）")
    tables_mod.merge_continuations(table_list, {p["page"]: p["height"] for p in page_meta if p})
    table_list = [t for t in table_list if not t.get("absorbed_by")]
    # 表格 CSV 与图片裁剪独立：CSV 是文本资产，--assets off 时也给
    for t in table_list:
        cp = outdir / "assets" / "tables" / f"{t['id']}.csv"
        tables_mod.to_csv(t, cp)
        t["csv"] = f"assets/tables/{t['id']}.csv"

    if args.assets == "on":
        for f in figure_list:
            p = outdir / "assets" / "figures" / f"{f['id']}.png"
            if emit.crop_asset(doc, f["page"], f["bbox"], p, args.assets_dpi):
                f["asset"] = f"assets/figures/{f['id']}.png"
        for t in table_list:
            p = outdir / "assets" / "tables" / f"{t['id']}.png"
            if emit.crop_asset(doc, t["page"], t["bbox"], p, args.assets_dpi):
                t["asset"] = f"assets/tables/{t['id']}.png"
        for e in equations:
            p = outdir / "assets" / "equations" / f"{e['id']}.png"
            if emit.crop_asset(doc, e["page"], e["bbox"], p, args.assets_dpi):
                e["asset"] = f"assets/equations/{e['id']}.png"

    for b in blocks:
        if b.get("source") != "text_layer" or b["kind"] in ("table", "figure"):
            b["in_raw_layer"] = None
            continue
        raw = M.visible_chars(raw_texts.get(b["page"] - 1, ""))
        key = M.visible_chars(b["text_plain"])[:120]
        b["in_raw_layer"] = bool(key) and key in raw
    for pair in cont:
        pair["cur"]["continues_prev"] = pair["prev"]["id"]

    ocr_lines = [ln for pg in pages for ln in pg["lines"] if ln.get("source") == "ocr"]
    ocr_info = {
        "used": bool(ocr_pages), "pages": len(ocr_pages), "page_list": ocr_pages,
        "mean_score": round(sum(l.get("score", 0) for l in ocr_lines) / max(1, len(ocr_lines)), 3),
        "engine": "rapidocr-onnxruntime" if ocr_pages else None,
    }
    ocr_review = ocr_mod.review_lines(ocr_lines)

    meta_public = {k: v for k, v in meta.items() if not k.startswith("_")}
    page_tables = {}
    for t in table_list:
        page_tables.setdefault(t["page"], []).append(t["bbox"])
    analysis = qa.run_checks(
        pages=pages, pages_raw=raw_texts, blocks=blocks, tables=[t for t in blocks if t["kind"] == "table"],
        equations=equations, references=references, meta={"sections": sections}, chrome=chrome_items,
        ocr_review=ocr_review, ocr_info=ocr_info, page_tables=page_tables, doc_name=Path(args.pdf).name,
    )
    analysis["sections"] = len(sections)

    blocks_out = []
    for b in blocks:
        row = {k: v for k, v in b.items() if k in (
            "id", "page", "bbox", "kind", "column", "order", "text", "text_plain", "size", "bold",
            "section_id", "section_title", "heading", "method", "source", "confidence", "spanning",
            "continues_prev", "reference_entries") and v is not None}
        row["columns_used"] = b.get("columns_used")
        if b["kind"] == "table":
            row.update({"nrows": b["nrows"], "ncols": b["ncols"], "caption": b.get("caption"),
                        "cells": b["cells"], "asset": b.get("asset"), "fill_ratio": b.get("fill_ratio")})
        if b["kind"] == "figure":
            row.update({"caption": b.get("caption"), "asset": b.get("asset")})
        if b["kind"] == "equation":
            row["equation"] = dict(b["equation"])
        blocks_out.append(row)

    md = emit.render_markdown(
        Path(args.pdf).name, meta_public, blocks, sections, table_list, figure_list, equations,
        references, footnotes, chrome_items, page_meta, {"equation_render": args.equation_render},
    )
    (outdir / "paper.md").write_text(md, encoding="utf-8")
    emit.dump_jsonl(outdir / "blocks.jsonl", blocks_out)
    emit.dump_json(outdir / "structure.json", emit.build_structure(
        meta_public, sections, table_list, figure_list, equations, references, footnotes,
        chrome_items, page_meta, ocr_info))
    emit.dump_json(outdir / "source_map.json", emit.build_source_map(
        Path(args.pdf).name, sha, meta_public, blocks,
        [{"id": t["id"], "page": t["page"], "asset": t.get("asset"), "csv": t.get("csv"),
         "caption": t.get("caption"),
         "nrows": t["nrows"], "ncols": t["ncols"], "markdown": tables_mod.to_markdown(t)} for t in table_list],
        [{"id": f["id"], "page": f["page"], "asset": f.get("asset"), "caption": f.get("caption"),
         "bbox": f["bbox"], "caption_block": f.get("caption_block")} for f in figure_list],
        equations, page_meta, status["options"]))
    emit.dump_json(outdir / "evidence.json", emit.build_evidence(blocks, table_list, equations, figure_list, references))

    status["stats"] = {
        "pages": len(pages_idx), "blocks": len(blocks), "sections": len(sections),
        "tables": len(table_list), "figures": len(figure_list), "equations": len(equations),
        "references": len(references), "footnotes": len(footnotes),
        "chrome_lines": len(chrome_items), "captions": len(semantic_caps),
        "merged_cells": sum(1 for t in table_list for c in t["cells"] if c["rowspan"] > 1 or c["colspan"] > 1),
        "columns": max((p["columns"] for p in page_meta if p), default=1),
        "continuations": len(cont),
    }
    status["qa_overall"] = analysis["overall"]
    status["warnings"] = warnings + [
        f"{c['id']} {c['name']}: {c['metric']}" for c in analysis["checks"] if c["status"] in ("warn", "fail")
    ]
    if analysis["overall"] != "pass" and status["status"] == "success":
        status["status"] = "partial"
        status["reasons"].append(f"自检状态 {analysis['overall']}，详见 qa_report.json")
    status["outputs"] = sorted(p.name for p in outdir.iterdir() if p.is_file())
    status["timings_sec"] = round(time.time() - t0, 2)
    emit.dump_json(outdir / "qa_report.json", analysis)
    emit.dump_json(outdir / "run_status.json", status)

    if not args.quiet:
        print(json.dumps({"status": status["status"], "out": str(outdir), "stats": status["stats"],
                          "qa": analysis["overall"], "seconds": status["timings_sec"]}, ensure_ascii=False))
    return {"success": 0, "partial": 2, "unsupported": 3}.get(status["status"], 4)


if __name__ == "__main__":
    sys.exit(main())
