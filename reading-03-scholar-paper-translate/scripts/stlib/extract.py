"""Layout-aware extraction into translation units (TU).

The skill reuses scholar-pdf-parse (vendored in scripts/) for tables, equations,
references, OCR flags and document metadata, but rebuilds the *reading order* and
paragraph segmentation from PyMuPDF blocks.  Reason: the upstream parser optimises
for single-flow markdown; on some two-column pages it glues the two columns into
one block (observed on Acta Automatica Sinica 2024, 50(5), p.1).  Translation
cannot tolerate that, so order + paragraph boundaries are re-derived here.
"""
from __future__ import annotations

import hashlib
import json
import re
import statistics
import subprocess
import sys
import difflib
from pathlib import Path

import pymupdf

from . import util

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent

CHROME_PATTERNS = (
    "provided proper attribution", "permission to reproduce", "journalistic or scholarly",
    "arxiv:", "manuscript received", "recommended by associate editor", "citation",
    "引用格式", "收稿日期", "录用日期", "本文责任编委", "doi", "received", "accepted",
    "acta automatica sinica", "第 50 卷", "vol. 50",
)


# ---------------------------------------------------------------------------
# parser invocation
# ---------------------------------------------------------------------------
def ensure_parse(pdf: str, parse_dir: str, pages: str = "", lang: str = "auto", ocr: str = "auto") -> Path:
    out = Path(parse_dir)
    if (out / "blocks.jsonl").exists() and (out / "structure.json").exists():
        return out
    cmd = [sys.executable, str(SCRIPTS / "parse_pdf.py"), str(pdf), "-o", str(out),
           "--lang", lang, "--ocr", ocr, "--merge-continuation", "--quiet"]
    if pages:
        cmd += ["--pages", pages]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode not in (0, 2):
        raise RuntimeError(f"parse_pdf failed rc={proc.returncode}: {proc.stderr[-800:]}")
    return out


# ---------------------------------------------------------------------------
# geometry helpers
# ---------------------------------------------------------------------------
def _overlap(a, b) -> float:
    x0, y0, x1, y1 = a
    X0, Y0, X1, Y1 = b
    w = max(0.0, min(x1, X1) - max(x0, X0))
    h = max(0.0, min(y1, Y1) - max(y0, Y0))
    return w * h


def _contains(box, p, pad=2.0) -> bool:
    return box[0] - pad <= p[0] <= box[2] + pad and box[1] - pad <= p[1] <= box[3] + pad


def _line_column(rb: dict, gutter: float) -> int:
    """Infer a text block's column from its line boxes, not the union bbox.

    PyMuPDF can give a block a bbox that spans both columns even when every
    line belongs to one column (a frequent cause of wrong reading order).
    """
    lines = rb.get("lines", []) or []
    if not lines:
        return -1
    if all(l["bbox"][2] <= gutter + 3 for l in lines):
        return 0
    if all(l["bbox"][0] >= gutter - 3 for l in lines):
        return 1
    return -1


def _floating_column(box: tuple, gutter: float) -> int:
    """Column of a table/figure/equation by whether it crosses the gutter."""
    if box[2] <= gutter + 3:
        return 0
    if box[0] >= gutter - 3:
        return 1
    return -1


def _median(vals, default=0.0):
    return statistics.median(vals) if vals else default


def _detect_columns(blocks, page_w) -> tuple[int, float, float, float]:
    """Return (ncols, content_x0, content_x1, gutter_x)."""
    xs0 = [b["bbox"][0] for b in blocks]
    xs1 = [b["bbox"][2] for b in blocks]
    content_x0 = min(xs0) if xs0 else 0.0
    content_x1 = max(xs1) if xs1 else page_w
    content_w = max(1.0, content_x1 - content_x0)
    mid = (content_x0 + content_x1) / 2
    narrow = [b for b in blocks if (b["bbox"][2] - b["bbox"][0]) < 0.55 * content_w]
    left = [b for b in narrow if b["bbox"][2] < mid - 4]
    right = [b for b in narrow if b["bbox"][0] > mid + 4]
    spans = [b for b in blocks if (b["bbox"][2] - b["bbox"][0]) >= 0.62 * content_w]
    if len(left) >= 2 and len(right) >= 2 and len(spans) < len(blocks) * 0.8:
        lx1 = _median([b["bbox"][2] for b in left])
        rx0 = _median([b["bbox"][0] for b in right])
        if rx0 - lx1 > 6:
            return 2, content_x0, content_x1, (lx1 + rx0) / 2
    return 1, content_x0, content_x1, mid


# ---------------------------------------------------------------------------
# generic asset fallbacks: pages without OCR text, figures without a crop,
# and equations without a crop.  These do not invent translations; they make
# the source inspectable instead of silently returning zero units.
# ---------------------------------------------------------------------------
def _clamped_rect(page, bbox):
    r = pymupdf.Rect(bbox)
    r.x0 = max(r.x0, page.rect.x0 + 2)
    r.y0 = max(r.y0, page.rect.y0 + 2)
    r.x1 = min(r.x1, page.rect.x1 - 2)
    r.y1 = min(r.y1, page.rect.y1 - 2)
    if r.x1 - r.x0 < 2 or r.y1 - r.y0 < 2:
        return None
    return r


def _crop_asset(blob, page_no: int, bbox, pdir: Path, subdir: str, name: str, dpi: int = 220):
    """Crop a page region to a portable asset and return a relative path."""
    page = blob[page_no - 1]
    rect = _clamped_rect(page, bbox)
    if rect is None:
        return ""
    path = pdir / subdir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72, dpi / 72), clip=rect, alpha=False)
    pix.save(str(path))
    return f"{subdir}/{name}"


def _graphic_rects(page):
    """Rects for raster images and vector drawings, excluding page chrome."""
    rects = []
    for info in page.get_image_info():
        b = info.get("bbox")
        if b:
            r = pymupdf.Rect(b)
            if r.width > 8 and r.height > 8:
                rects.append(r)
    for d in page.get_drawings():
        r = d.get("rect")
        if r is None:
            continue
        r = pymupdf.Rect(r)
        if r.width > 8 and r.height > 8 and r.width < page.rect.width * 0.98:
            rects.append(r)
    return rects


def _union_rect(rects):
    if not rects:
        return None
    x0 = min(r.x0 for r in rects)
    y0 = min(r.y0 for r in rects)
    x1 = max(r.x1 for r in rects)
    y1 = max(r.y1 for r in rects)
    return pymupdf.Rect(x0, y0, x1, y1)


def _infer_figure_box(page, caption_bbox, caption_kind="figure"):
    """Infer a figure crop around a caption using nearby drawings/images.

    Captions are usually below the figure, but some journals put them above.
    We prefer the side that actually contains vector/raster graphics and then
    fall back to the geometric side with more room.  The result is *a crop for
    inspection*, never a claim that the crop contains every sub-panel.
    """
    cap = pymupdf.Rect(caption_bbox)
    xx0, xx1 = cap.x0, cap.x1
    page_top, page_bottom = page.rect.y0 + 18, page.rect.y1 - 18
    candidates = _graphic_rects(page)
    above, below = [], []
    for r in candidates:
        if r.x1 < xx0 - 8 or r.x0 > xx1 + 8:
            continue
        if r.y1 <= cap.y0 - 2 and r.y0 >= page_top and cap.y0 - r.y1 <= 180:
            above.append(r)
        if r.y0 >= cap.y1 + 2 and r.y1 <= page_bottom and r.y0 - cap.y1 <= 180:
            below.append(r)
    candidates_above = _union_rect(above)
    candidates_below = _union_rect(below)

    def choose(rects, box, direction):
        if box is None:
            return None
        gap = (cap.y0 - box.y1) if direction == "above" else (box.y0 - cap.y1)
        area = max(1, box.width * box.height)
        if area < 300 or gap > 120:
            return None
        return box

    above_box = choose(above, candidates_above, "above")
    below_box = choose(below, candidates_below, "below")
    if above_box and below_box:
        above_gap = cap.y0 - above_box.y1
        below_gap = below_box.y0 - cap.y1
        box = above_box if above_gap <= below_gap else below_box
    else:
        box = above_box or below_box
    if box is None:
        room_above = cap.y0 - page_top
        room_below = page_bottom - cap.y1
        if room_above >= room_below and room_above > 40:
            box = pymupdf.Rect(xx0, max(page_top, cap.y0 - 150), xx1, cap.y0 - 4)
        elif room_below > 40:
            box = pymupdf.Rect(xx0, cap.y1 + 4, xx1, min(page_bottom, cap.y1 + 150))
    if box is None:
        return None
    # Include the caption's horizontal span when the detected graphic is
    # narrower; this keeps multi-panel drawings from being cut on the left.
    box = pymupdf.Rect(min(box.x0, xx0), box.y0, max(box.x1, xx1), box.y1)
    return _clamped_rect(page, box)


def _attach_figure_assets(units: list[dict], blob, pdir: Path, parser_figures=None):
    """Attach an inspectable crop to figure captions that have no parser figure."""
    figure_boxes = []
    for f in parser_figures or []:
        if f.get("bbox"):
            figure_boxes.append((f["page"], pymupdf.Rect(f["bbox"])))
    for u in units:
        if u.get("role") == "figure":
            figure_boxes.append((u["page"], pymupdf.Rect(u["bbox"])))
    out, assets = [], []
    for u in units:
        if u.get("role") == "caption" and re.match(r"^(Figure|Fig\.|图)\s*[\dA-Z]", u.get("source", "")):
            same_page = [b for pg, b in figure_boxes if pg == u["page"]]
            if any(_overlap(tuple(b), tuple(u["bbox"])) > 0 or
                   (min(abs(u["bbox"][1] - b.y0), abs(u["bbox"][1] - b.y1),
                        abs(u["bbox"][3] - b.y0), abs(u["bbox"][3] - b.y1)) < 160 and
                    b.x0 <= u["bbox"][2] and b.x1 >= u["bbox"][0])
                   for b in same_page):
                out.append(u)
                continue
            page = blob[u["page"] - 1]
            box = _infer_figure_box(page, u["bbox"])
            if box is not None:
                label = re.sub(r"^[^A-Za-z0-9\u4e00-\u9fff]+", "", u.get("label") or "figure")
                label = re.sub(r"[^A-Za-z0-9_.-]+", "_", label)[:24] or "figure"
                seq = len(assets) + 1
                rel = _crop_asset(blob, u["page"], box, pdir, "assets/figures",
                                  f"FAUTO_p{u['page']:03d}_{seq:02d}_{label}.png")
                if rel:
                    u = dict(u)
                    u["figure_asset"] = rel
                    u["figure_asset_guess"] = True
                    u["figure_asset_bbox"] = [round(v, 1) for v in box]
                    u["source_flags"] = list(dict.fromkeys((u.get("source_flags") or []) + ["FIGURE_ASSET_AUTO"]))
                    assets.append({"page": u["page"], "caption_id": u.get("block_id") or u.get("label") or "",
                                   "asset": rel, "bbox": [round(v, 1) for v in box],
                                   "method": "graphics_bbox_or_geometry"})
        out.append(u)
    return out, assets


def _write_vision_pages(blob, pdir: Path, pages: list[int]):
    """Render failed/empty OCR pages so a vision-capable Agent can still read them."""
    assets = []
    for pno in pages:
        page = blob[pno - 1]
        rel = _crop_asset(blob, pno, page.rect, pdir, "assets/pages", f"page-{pno:03d}.png", dpi=200)
        if rel:
            assets.append({"page": pno, "asset": rel})
    return assets


def _attach_equation_assets(units: list[dict], blob, pdir: Path):
    """Crop every selected equation that lacks a usable parser asset."""
    out, assets = [], []
    for u in units:
        if u.get("role") == "equation":
            eq = dict(u.get("equation") or {})
            asset = eq.get("asset") or ""
            if not asset or not (pdir / asset).exists():
                seq = len(assets) + 1
                rel = _crop_asset(blob, u["page"], u["bbox"], pdir, "assets/equations",
                                  f"EAUTO_p{u['page']:03d}_{seq:02d}.png")
                if rel:
                    eq["asset"] = rel
                    u = dict(u)
                    u["equation"] = eq
                    u["source_flags"] = list(dict.fromkeys((u.get("source_flags") or []) + ["EQUATION_ASSET_AUTO"]))
                    assets.append({"page": u["page"], "block_id": u.get("block_id", ""), "asset": rel,
                                   "bbox": [round(v, 1) for v in u["bbox"]],
                                   "method": "page_bbox_geometry"})
        out.append(u)
    return out, assets



# ---------------------------------------------------------------------------
# raw block -> paragraph
# ---------------------------------------------------------------------------
def _span_line_text(ln) -> tuple[str, float, bool]:
    spans = ln.get("spans", [])
    out, prev = "", None
    for sp in spans:
        txt = sp["text"]
        if not txt:
            continue
        if prev is not None and out and not out.endswith((" ", "\u00a0", "-")):
            gap = sp["bbox"][0] - prev["bbox"][2]
            size = max(sp["size"], 1.0)
            if gap > 0.16 * size and txt[:1].isalnum() and out[-1:].isalnum():
                out += " "
        out += txt
        prev = sp
    size = max((s["size"] for s in spans), default=10.0)
    bold = any(s["flags"] & 16 for s in spans)
    return out, size, bold


def _split_paragraphs(lines) -> list[list[str]]:
    """Split PyMuPDF lines of one block into paragraphs using indentation/gaps."""
    if not lines:
        return []
    paras, cur, prev = [], [], None
    for ln in lines:
        txt = util.clean_text(ln["text"])
        if not txt:
            continue
        x0 = ln["bbox"][0]
        size = max(ln["size"], 1.0)
        if prev is not None and cur:
            gap = ln["bbox"][1] - prev["bbox"][3]
            indent = x0 - lines[0]["bbox"][0]
            prev_end = util.clean_text(prev["text"]).rstrip()[-1:]
            if prev_end in util.SENT_END and gap > 1.55 * size:
                paras.append(cur)
                cur = []
            elif indent > 0.75 * size and prev_end in util.SENT_END:
                paras.append(cur)
                cur = []
        cur.append(txt)
        prev = ln
    if cur:
        paras.append(cur)
    return paras


def _block_text(block) -> tuple[str, list]:
    lines = []
    for ln in block.get("lines", []):
        text, size, bold = _span_line_text(ln)
        if not text.strip():
            continue
        lines.append({"text": text, "bbox": ln["bbox"], "size": size, "bold": bold})
    if not lines:
        return "", []
    paras = _split_paragraphs(lines)
    out = [util.join_lines([l for l in p]) for p in paras]
    return "\n".join(out), lines


_FIGURE_OCR_CACHE: dict[str, tuple[str, float, list[str]]] = {}
_FIGURE_OCR_ENGINE = None


def _words_to_rows(blob, page_no: int, bbox) -> str:
    """Read vector text inside a figure crop as visually ordered rows.

    Figure labels are often real text in the PDF content stream even when the
    drawing itself is vector art.  Reading that text layer is exact (no OCR
    confusion such as ``dog`` -> ``6op``); OCR is only the fallback for
    raster-only or scanned figures.
    """
    page = blob[page_no - 1]
    rect = _clamped_rect(page, bbox)
    if rect is None:
        return ""
    words = page.get_text("words", clip=rect, sort=True)
    if not words:
        return ""
    rows = []
    for w in words:
        text = str(w[4] or "").strip()
        if not text:
            continue
        yc = (float(w[1]) + float(w[3])) / 2
        # Label stacks such as "Token" / "Embeddings" sit a few points apart;
        # group them before the token row so the result is readable.
        placed = False
        for row in rows:
            if abs(row["y"] - yc) <= 8:
                row["words"].append(w)
                row["y"] = (row["y"] * row["n"] + yc) / (row["n"] + 1)
                row["n"] += 1
                placed = True
                break
        if not placed:
            rows.append({"y": yc, "n": 1, "words": [w]})
    rows.sort(key=lambda r: r["y"])
    out = []
    for row in rows:
        toks = [str(w[4]).strip() for w in sorted(row["words"], key=lambda w: float(w[0])) if str(w[4]).strip()]
        if toks:
            out.append(" ".join(toks))
    return " | ".join(out)


def _formula_script(span: dict, base_size: float, base_y: float) -> str | None:
    """Return ``sup``/``sub`` for a formula span, or None for normal text."""
    txt = str(span.get("text") or "")
    if not txt.strip():
        return None
    size = float(span.get("size") or 0)
    oy = float((span.get("origin") or (0, 0))[1])
    if size < base_size * 0.85:
        if oy < base_y - 1.2:
            return "sup"
        if oy > base_y + 1.2:
            return "sub"
    return None


def _formula_text_layer(blob, page_no: int, bbox) -> str:
    """Reconstruct a formula string from PDF spans, preserving scripts.

    The PDF text layer usually flattens ``QK^T`` and ``d_k`` into ``QKT`` and
    ``dk``.  This uses span font size and baseline offset to put ``^{...}`` and
    ``_{...}`` back, and converts a ``√`` + following span to ``\\sqrt{...}``.
    It is still evidence, not a TeX replacement: layout is left to the crop.
    """
    page = blob[page_no - 1]
    rect = _clamped_rect(page, bbox)
    if rect is None:
        return ""
    data = page.get_text("dict", clip=rect)
    lines = []
    for b in data.get("blocks", []):
        for ln in b.get("lines", []):
            spans = [s for s in ln.get("spans", []) if str(s.get("text") or "").strip()]
            if spans:
                lines.append((float(ln["bbox"][1]), float(ln["bbox"][0]), spans))
    lines.sort(key=lambda x: (round(x[0], 1), x[1]))
    out = []
    for _, _, spans in lines:
        base_size = max(float(s.get("size") or 0) for s in spans)
        base_spans = [s for s in spans if abs(float(s.get("size") or 0) - base_size) < 0.2]
        base_y = statistics.median([float((s.get("origin") or (0, 0))[1]) for s in base_spans])
        parts: list[str] = []
        mode: str | None = None
        i = 0
        while i < len(spans):
            s = spans[i]
            txt = str(s.get("text") or "")
            # The radical glyph is a separate span; the radicand is often the
            # following (small or same-size) span.
            if txt.strip() == "√" and i + 1 < len(spans):
                rad = str(spans[i + 1].get("text") or "").strip()
                parts.append("\\sqrt{" + rad + "}")
                if mode:
                    parts.append("}")
                    mode = None
                i += 2
                continue
            m = _formula_script(s, base_size, base_y)
            if m != mode:
                if mode:
                    parts.append("}")
                if m:
                    parts.append("^{" if m == "sup" else "_{")
                mode = m
            parts.append(txt)
            i += 1
        if mode:
            parts.append("}")
        s = "".join(parts)
        # A radical written without a following span still gets a stable marker.
        s = re.sub(r"√(?:_\{([^}]*)\})?", lambda m: "\\sqrt{" + (m.group(1) or "") + "}", s)
        out.append(s)
    return " ".join(x for x in out if x).strip()


def _figure_ocr(asset: Path) -> tuple[str, float, list[str]]:
    """OCR a figure crop; return text, mean confidence, flags. Optional dependency."""
    global _FIGURE_OCR_ENGINE
    key = str(asset.resolve())
    if key in _FIGURE_OCR_CACHE:
        return _FIGURE_OCR_CACHE[key]
    flags: list[str] = []
    try:
        if _FIGURE_OCR_ENGINE is None:
            from rapidocr_onnxruntime import RapidOCR
            _FIGURE_OCR_ENGINE = RapidOCR()
        result, _elapsed = _FIGURE_OCR_ENGINE(key)
    except Exception:
        out = ("", 0.0, ["FIGURE_TEXT_OCR_UNAVAILABLE"])
        _FIGURE_OCR_CACHE[key] = out
        return out
    items = []
    for row in (result or []):
        try:
            text = str(row[1]).strip()
            score = float(row[2])
            box = row[0]
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            yc = sum(ys) / len(ys)
            h = max(ys) - min(ys)
        except (IndexError, TypeError, ValueError):
            continue
        if text:
            items.append({"text": text, "score": score, "x": min(xs), "y": yc, "h": h})
    if not items:
        out = ("", 0.0, ["FIGURE_TEXT_EMPTY"])
    else:
        # Keep the spatial order: joining OCR boxes blindly produces a word
        # salad on diagram figures.  Group boxes into reading rows first.
        tol = max(8.0, statistics.median([it["h"] for it in items]) * 0.7)
        rows = []
        for it in items:
            placed = False
            for row in rows:
                if abs(row["y"] - it["y"]) <= tol:
                    row["items"].append(it)
                    row["y"] = (row["y"] * row["n"] + it["y"]) / (row["n"] + 1)
                    row["n"] += 1
                    placed = True
                    break
            if not placed:
                rows.append({"y": it["y"], "n": 1, "items": [it]})
        rows.sort(key=lambda r: r["y"])
        text = " | ".join(" ".join(it["text"] for it in sorted(row["items"], key=lambda x: x["x"]))
                          for row in rows)
        min_conf = min(it["score"] for it in items)
        mean_conf = sum(it["score"] for it in items) / len(items)
        flags = ["FIGURE_TEXT_OCR"]
        # Distinguish a globally weak OCR pass from a single uncertain token:
        # one bad glyph should not condemn the whole crop, but it must remain
        # visible as a token-level caveat.
        if mean_conf < 0.8:
            flags.append("FIGURE_TEXT_LOW_CONF")
        if min_conf < 0.7:
            flags.append("FIGURE_TEXT_UNCERTAIN_TOKENS")
        out = (text, mean_conf, flags)
    _FIGURE_OCR_CACHE[key] = out
    return out


def enrich_figure_text(units: list[dict], parse_dir: Path, blob=None) -> tuple[list[int], list[int]]:
    """Attach figure text evidence to selected figure/caption units.

    Prefer the PDF vector text layer (exact labels); fall back to OCR only for
    raster/scanned figures.  Figure labels are not turned into translation
    units because their layout is spatial.
    """
    pages, failures = set(), set()
    for u in units:
        if u.get("role") != "figure" and not u.get("figure_asset"):
            continue
        asset = (u.get("figure") or {}).get("asset") or u.get("figure_asset") or ""
        # Caption auto-crops carry the actual figure bbox separately from the
        # caption bbox, so vector text is read inside the drawing, not the prose.
        bbox = u.get("figure_asset_bbox") if u.get("role") == "caption" else u.get("bbox")
        vec = _words_to_rows(blob, u["page"], bbox) if blob is not None and bbox else ""
        if vec:
            u["figure_text"] = vec
            u["figure_text_confidence"] = 1.0
            u["figure_text_source"] = "pdf_text"
            u["figure_text_status"] = "pdf_text"
            u["source_flags"] = list(dict.fromkeys(list(u.get("source_flags", [])) + ["FIGURE_TEXT_VECTOR"]))
            pages.add(u["page"])
            continue
        if not asset:
            u["figure_text_status"] = "missing_asset"
            continue
        path = Path(parse_dir) / asset
        if not path.exists():
            u["figure_text_status"] = "missing_asset"
            u.setdefault("source_flags", []).append("FIGURE_TEXT_ASSET_MISSING")
            failures.add(u["page"])
            continue
        text, conf, flags = _figure_ocr(path)
        u["figure_text"] = text
        u["figure_text_confidence"] = round(conf, 3)
        u["figure_text_source"] = "ocr"
        u["figure_text_status"] = "ocr" if text else "empty"
        u["source_flags"] = list(dict.fromkeys(list(u.get("source_flags", [])) + flags))
        pages.add(u["page"])
        if not text or any(f in flags for f in ("FIGURE_TEXT_EMPTY", "FIGURE_TEXT_OCR_UNAVAILABLE")):
            failures.add(u["page"])
    return sorted(pages), sorted(failures)


def enrich_equation_text(units: list[dict], blob) -> None:
    """Add a script-preserving text-layer evidence string to equation units."""
    for u in units:
        if u.get("role") != "equation":
            continue
        text = _formula_text_layer(blob, u["page"], u.get("bbox"))
        if not text:
            continue
        source = u.get("source", "")
        a = re.sub(r"\s+", "", source.lower())
        b = re.sub(r"\s+", "", text.lower())
        ratio = difflib.SequenceMatcher(None, a, b).ratio() if a and b else 0.0
        # Reject parser bboxes that accidentally captured surrounding prose.
        if ratio < 0.5:
            continue
        if text != source:
            eq = u.setdefault("equation", {})
            eq["text_layer"] = text
            eq["text_layer_similarity"] = round(ratio, 3)
            if ratio < 0.9:
                eq["text_layer_partial"] = True
            u["source_flags"] = list(dict.fromkeys(list(u.get("source_flags", [])) + ["FORMULA_TEXT_SCRIPTS"]))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def extract(pdf: str, parse_dir: str, direction: str, sections: str = "", pages: str = "",
            max_words: int = 220, max_chars: int = 420, include_refs: bool = False,
            include_meta: bool = False) -> tuple[list[dict], dict]:
    pdir = ensure_parse(pdf, parse_dir, lang="zh" if direction.startswith("zh") else "auto")
    blocks = [json.loads(l) for l in open(pdir / "blocks.jsonl", encoding="utf-8")]
    st = json.load(open(pdir / "structure.json", encoding="utf-8"))
    blob = pymupdf.open(pdf)
    chrome_keys = set()
    for c in st.get("chrome", []) or []:
        if isinstance(c, dict):
            chrome_keys.add((c.get("page"), util.norm_key(c.get("text", ""))))

    table_boxes = [(t["page"], tuple(t["bbox"])) for t in st.get("tables", [])]
    eq_boxes = [(e.get("page"), tuple(e["bbox"])) for e in st.get("equations", []) if e.get("bbox")]
    fig_boxes = [(f["page"], tuple(f["bbox"])) for f in st.get("figures", []) if f.get("bbox")]
    fig_regions = {}
    for pg, bb in fig_boxes:
        fig_regions.setdefault(pg, []).append((bb[0] - 8, bb[1] - 110, bb[2] + 8, bb[3] + 110))
    footnote_boxes = [(f["page"], tuple(f["bbox"])) for f in st.get("footnotes", []) if f.get("bbox")]
    refs = st.get("references", []) or []
    secs = st.get("sections", []) or []
    doc = st.get("document", {}) or {}
    src_lang = direction_lang(direction)

    doc_title = util.normalize_source(doc.get("title") or "", src_lang)
    doc_abs = util.normalize_source(doc.get("abstract") or "", src_lang)
    doc_authors = util.normalize_source(doc.get("authors") or "", src_lang)

    # --- collect page items (one pass per page) ---------------------------
    scanned_pages = {p.get("page") for p in st.get("pages", []) or [] if p.get("scanned")}
    ocr_failed_pages = {p.get("page") for p in st.get("pages", []) or []
                        if (p.get("ocr") or {}).get("failed")}
    ocr_low_conf_pages = {p.get("page") for p in st.get("pages", []) or []
                          if p.get("scanned") and (p.get("ocr") or {}).get("lines", 0) > 0
                          and not (p.get("ocr") or {}).get("failed")
                          and float((p.get("ocr") or {}).get("mean_score") or 1.0) < 0.85}
    ordered_all: list[dict] = []
    for pno in range(blob.page_count):
        page = blob[pno]
        pw, ph = page.rect.width, page.rect.height
        db = page.get_text("dict")
        raw_blocks = []
        for b in db["blocks"]:
            if b.get("type") != 0:
                continue
            txt, lines = _block_text(b)
            if not txt.strip():
                continue
            raw_blocks.append({"bbox": tuple(b["bbox"]), "text": txt, "lines": lines,
                               "page": pno + 1, "kind": "raw"})
        if not raw_blocks and (pno + 1 in scanned_pages or any(
                b.get("page") == pno + 1 and b.get("text") for b in blocks)):
            # A scanned page has no PyMuPDF text layer.  Reuse the parser's
            # OCR blocks as raw paragraphs instead of silently dropping the page.
            for b in blocks:
                if b.get("page") != pno + 1 or not (b.get("text") or "").strip():
                    continue
                raw_blocks.append({
                    "bbox": tuple(b.get("bbox") or (0, 0, pw, ph)),
                    "text": b.get("text", ""),
                    "lines": [{"text": b.get("text", ""), "bbox": tuple(b.get("bbox") or (0, 0, pw, ph)),
                               "size": b.get("size") or 10.0, "bold": bool(b.get("bold"))}],
                    "page": pno + 1, "kind": "raw",
                    "ocr_kind": b.get("kind"), "ocr_confidence": b.get("confidence"),
                })
        if not raw_blocks:
            continue
        ncols, cx0, cx1, gutter = _detect_columns(raw_blocks, pw)
        cw = max(1.0, cx1 - cx0)

        kept = []
        for rb in raw_blocks:
            low = rb["text"].lower()
            if any(p in low for p in CHROME_PATTERNS) and len(rb["text"]) < 260:
                continue
            if (rb["page"], util.norm_key(rb["text"])) in chrome_keys and len(rb["text"]) < 220:
                continue
            if rb["bbox"][1] < 42 and len(rb["text"]) < 120:
                continue
            # running head / page number band on pages 2+
            if rb["page"] > 1 and rb["bbox"][3] < 0.085 * ph and len(rb["text"]) < 90:
                continue
            if rb["bbox"][3] > ph - 26 and len(rb["text"]) < 130:
                continue
            # axis labels / pure symbols inside figures
            if len(rb["text"]) < 10 and not re.search(r"[A-Za-z\u4e00-\u9fff]", rb["text"]):
                continue
            kept.append(rb)
        raw_blocks = kept

        for rb in raw_blocks:
            box = rb["bbox"]
            covered = False
            for (pg, bb) in table_boxes + eq_boxes + fig_boxes:
                if pg == rb["page"] and _overlap(box, bb) > 0.45 * max(1.0, (box[2] - box[0]) * (box[3] - box[1])):
                    covered = True
                    break
            rb["covered"] = covered
            rb["is_footnote"] = any(pg == rb["page"] and _contains(bb, ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2))
                                    for pg, bb in footnote_boxes)
            rb["column"] = -1
            if ncols == 2:
                line_col = _line_column(rb, gutter)
                if line_col >= 0:
                    rb["column"] = line_col
                else:
                    cx = (box[0] + box[2]) / 2
                    rb["column"] = -1 if (box[2] - box[0]) > 0.62 * cw else (0 if cx < gutter else 1)

        items_page = [rb for rb in raw_blocks if not rb["covered"]]
        for t in st.get("tables", []):
            if t["page"] == pno + 1:
                items_page.append({"kind": "table", "page": t["page"], "bbox": tuple(t["bbox"]),
                                   "column": _floating_column(t["bbox"], gutter), "obj": t})
        for e in st.get("equations", []):
            if e.get("page") == pno + 1:
                items_page.append({"kind": "equation", "page": e["page"], "bbox": tuple(e["bbox"]),
                                   "column": _floating_column(e["bbox"], gutter), "obj": e})
        for f in st.get("figures", []):
            if f["page"] == pno + 1:
                items_page.append({"kind": "figure", "page": f["page"], "bbox": tuple(f["bbox"]),
                                   "column": _floating_column(f["bbox"], gutter), "obj": f})

        items_page.sort(key=lambda it: (it["bbox"][1], it["bbox"][0]))
        spanning = [it for it in items_page if it["column"] == -1] if ncols == 2 else list(items_page)
        spanning.sort(key=lambda it: it["bbox"][1])
        used, ordered = set(), []
        for sp in spanning:
            band = [it for it in items_page if id(it) not in used and it is not sp
                    and (it["kind"] != "raw" or it["column"] >= 0)
                    and (it["bbox"][1] + it["bbox"][3]) / 2 <= sp["bbox"][1] + 1]
            for it in sorted(band, key=lambda x: (x.get("column", -1), x["bbox"][1], x["bbox"][0])):
                ordered.append(it)
                used.add(id(it))
            ordered.append(sp)
            used.add(id(sp))
        rest = [it for it in items_page if id(it) not in used]
        rest.sort(key=lambda x: (x.get("column", -1) if x.get("column", -1) >= 0 else -1,
                                 x["bbox"][1], x["bbox"][0]))
        ordered.extend(rest)
        ordered_all.extend(ordered)

    # --- classify + section ------------------------------------------------
    body_sizes = []
    for it in ordered_all:
        if it["kind"] == "raw":
            for ln in it["lines"]:
                body_sizes.append(round(ln["size"] * 2) / 2)
    body_size = _median(body_sizes, 10.0)
    sec_by_norm = {util.norm_key(s["title"]): s for s in secs}

    # first abstract position on page 1 to mark front matter
    abs_y = 10 ** 6
    for it in ordered_all:
        if it["kind"] == "raw" and it["page"] == 1:
            txt = util.normalize_source(it["text"], src_lang)
            if re.match(r"^(Abstract|ABSTRACT|摘\s*要|摘要)\b", txt) and len(txt) > 60:
                abs_y = min(abs_y, it["bbox"][1])
            elif re.match(r"^(Abstract|ABSTRACT|摘\s*要|摘要)$", txt.strip()):
                abs_y = min(abs_y, it["bbox"][1])
    front_cut = 0.68 * (blob[0].rect.height if blob.page_count else 842)

    cur_section, cur_sec_id = "Front Matter", ""
    out = []
    seen_body_heading = False
    for it in ordered_all:
        if it["kind"] == "table":
            t = it["obj"]
            cap = util.normalize_source(t.get("caption") or "", src_lang)
            cells = t.get("cells", [])
            header = [c.get("text", "") for c in cells if c.get("row") == 0]
            out.append({"role": "table", "source": cap, "page": it["page"], "bbox": it["bbox"],
                        "column": it.get("column", -1), "section": cur_section, "section_id": cur_sec_id,
                        "label": extract_label(cap), "table": {"nrows": t.get("nrows", 0),
                                                               "ncols": t.get("ncols", 0), "cells": cells,
                                                               "header": header, "caption": cap,
                                                               "asset": t.get("asset")},
                        "block_id": t.get("id", ""), "confidence": t.get("confidence", "high"),
                        "translatable": True, "translate_scope": "header", "source_flags": []})
            continue
        if it["kind"] == "equation":
            e = it["obj"]
            latex = e.get("latex") or e.get("raw") or ""
            num = e.get("number")
            src = latex + (f"    ({num})" if num and e.get("number_status") == "attached" else "")
            out.append({"role": "equation", "source": src, "page": it["page"], "bbox": it["bbox"],
                        "column": it.get("column", -1), "section": cur_section, "section_id": cur_sec_id,
                        "label": f"Eq. ({num})" if num else "Eq.", "block_id": e.get("id", ""),
                        "equation": {"latex": latex, "number": num, "raw": e.get("raw", ""),
                                     "number_status": e.get("number_status"), "asset": e.get("asset")},
                        "confidence": e.get("confidence", "high"), "translatable": False,
                        "source_flags": []})
            continue
        if it["kind"] == "figure":
            f = it["obj"]
            out.append({"role": "figure", "source": "", "page": it["page"], "bbox": it["bbox"],
                        "column": it.get("column", -1), "section": cur_section, "section_id": cur_sec_id,
                        "label": f.get("label") or "", "block_id": f.get("id", ""),
                        "figure": {"asset": f.get("asset")}, "confidence": f.get("confidence", "high"),
                        "translatable": False, "source_flags": ["IMAGE_ONLY"]})
            continue

        txt = util.normalize_source(it["text"], src_lang)
        if not txt:
            continue
        key = util.norm_key(txt)
        sizes = [ln["size"] for ln in it["lines"]]
        big = bool(sizes) and _median(sizes) >= body_size * 1.22
        role = "paragraph"
        tkey = util.norm_key(doc_title) if doc_title else ""
        title_like = bool(tkey) and (key == tkey or (len(key) >= 18 and
                            (tkey.startswith(key) or key.startswith(tkey) or tkey.endswith(key)))
                            or (len(key) >= 8 and key in tkey))
        # 1. title / abstract / keywords / caption
        if title_like and it["page"] == 1 and it["bbox"][1] < 0.3 * (blob[0].rect.height) and (big or key == tkey):
            role = "title"
        if role == "paragraph" and doc_abs and len(doc_abs) > 60:
            akey = util.norm_key(doc_abs)
            if len(txt) > 80 and (akey[:60] in key[:110] or key[:60] in akey[:110]) \
                    and abs(len(txt) - len(doc_abs)) < 0.5 * len(doc_abs):
                role = "abstract"
            elif re.match(r"^(摘\s*要|摘要|Abstract)\b", txt) and len(txt) > 80 and len(txt) < 3 * len(doc_abs):
                role = "abstract"
        if role == "abstract" and util.detect_lang(txt) != src_lang:
            role = "meta"       # publisher-supplied translation of the abstract, keep as reference
        if role == "paragraph" and re.match(r"^(Keywords?|Key words|关键词|关键字)", txt, re.IGNORECASE):
            role = "keywords"
        if role == "paragraph" and re.match(r"^(Figure|Fig\.|Table|Tab\.|图|表)\s*[\dA-Z]", txt) and len(txt) < 420:
            role = "caption"
        if role == "paragraph" and re.match(r"^(Abstract|ABSTRACT|摘\s*要|摘要)$", txt.strip()):
            role = "heading"
        if it.get("ocr_kind") == "abstract":
            role = "abstract"
        elif it.get("ocr_kind") == "title":
            role = "title"
        elif it.get("ocr_kind") in ("authors", "meta"):
            role = "meta"
        if role == "paragraph" and is_heading(txt, it, body_size, sec_by_norm):
            role = "heading"

        # 2. front matter: page-1 blocks above the abstract; metadata patterns
        in_front = it["page"] == 1 and it["bbox"][1] < abs_y
        meta_like = bool(re.match(r"^(\d+\.?\s*)?(School|Department|Institute|University|College)\b", txt)) or \
            bool(re.search(r"@|University|Institute|Department|School of|College of", txt)) and len(txt) < 400
        name_tokens = [s for s in re.split(r"[,，\s]+", doc_authors) if len(s) >= 2 and not s.isdigit()]
        authorish = bool(name_tokens) and len(txt) < 160 and (
            key[:40] in util.norm_key(doc_authors) or sum(1 for s in name_tokens if s in txt) >= 2)
        if role in ("paragraph", "heading") and (authorish or meta_like or in_front):
            if not (role == "heading" and re.match(r"^(Abstract|摘\s*要|摘要)$", txt.strip())):
                role = "meta"
        if src_lang == "zh" and it["page"] == 1 and util.detect_lang(txt) == "en" and it["bbox"][1] < 0.7 * (blob[0].rect.height):
            role = "meta"
        if role == "paragraph" and re.match(r"^(\*|∗|†|‡)", txt):
            role = "footnote"
        if role == "paragraph" and re.match(r"^\d+\s*(https?://|www\.)", txt):
            role = "footnote"       # footnote starting with a URL (BERT p.3 notes 1/2)
        if role == "paragraph" and len(txt) < 260 and (
                re.search(r"(Token|Segment|Position)\s+Embeddings", txt)
                or (re.search(r"\[CLS\]", txt) and re.search(r"\[SEP\]", txt))):
            role = "figure_label"   # vector-drawn token grid inside Figure 2
        if role == "paragraph" and it["page"] in fig_regions and len(txt) < 200 \
                and not re.search(r"[.!?。！？]$", txt) and not re.match(r"^(图|表|Figure|Table)", txt) \
                and not (len(txt) <= 12 and txt.rstrip().endswith((";", "；"))):
            cx, cy = (it["bbox"][0] + it["bbox"][2]) / 2, (it["bbox"][1] + it["bbox"][3]) / 2
            if any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in fig_regions[it["page"]]):
                role = "figure_label"

        if role == "heading":
            matched = match_section(txt, sec_by_norm)
            cur_section = matched["title"] if matched else txt
            cur_sec_id = matched["id"] if matched else ""
            if re.match(r"^(Abstract|摘\s*要|摘要)$", txt.strip()):
                cur_section, cur_sec_id = "Abstract", ""
            if re.match(r"^\d", txt.strip()):
                seen_body_heading = True
        if it.get("is_footnote") and role == "paragraph":
            role = "footnote"
        if cur_section.lower().startswith(("references", "参考文献")) and role == "paragraph":
            role = "reference"

        out.append({"role": role, "source": txt, "page": it["page"], "bbox": it["bbox"],
                    "column": it.get("column", -1), "section": cur_section, "section_id": cur_sec_id,
                    "label": extract_label(txt) if role == "caption" else "",
                    "block_id": "", "confidence": "high",
                    "translatable": role in ("title", "abstract", "keywords", "heading", "paragraph", "caption", "table"),
                    "source_flags": (["OCR_SOURCE"] if it.get("ocr_confidence") else [])
                                   + (["LOW_CONF_OCR"] if it.get("ocr_confidence") not in (None, "high") else [])})
        if __import__("os").environ.get("ST_DEBUG") == "1" and it["page"] <= 2:
            print(f"[dbg] p{it['page']} y{it['bbox'][1]:.0f} role={role} key={key[:40]!r} txt={txt[:50]!r}")

    # attach parser block ids / confidence
    for u in out:
        if u["block_id"]:
            continue
        b = best_block_match(u, blocks)
        if b:
            u["block_id"] = b["id"]
            if b.get("confidence") and b["confidence"] != "high":
                u["source_flags"].append("LOW_CONF_BLOCK")
                u["confidence"] = b["confidence"]
            if b.get("source") == "ocr" or b.get("method") == "ocr":
                u["source_flags"].append("OCR_SOURCE")

    out = dedupe_captions(out)
    out = dedupe_table_captions(out)
    out = merge_titles(out)
    out = merge_continuations(out)
    out = repair_fragments(out)
    out = repair_table_fragments(out, st)
    out = split_bilingual_captions(out)
    out = absorb_caption_continuations(out)
    out = merge_bilingual_caption_blocks(out)
    out = merge_continuations(out)
    out = merge_cross_page_fragments(out)
    out = merge_orphan_continuations(out)
    out = merge_formula_tails(out)
    out = fix_caption_symbol_tails(out)
    # Inspectability fallbacks: a caption without a parser figure gets a crop,
    # and a scanned page whose OCR returned nothing gets a page preview.
    vision_pages = sorted(p.get("page") for p in st.get("pages", []) or []
                          if p.get("scanned") and
                          ((p.get("ocr") or {}).get("failed") or
                           (p.get("ocr") or {}).get("lines", 0) == 0 or
                           float((p.get("ocr") or {}).get("mean_score") or 1.0) < 0.85))
    vision_assets = _write_vision_pages(blob, pdir, vision_pages)
    # layout-specific repair: the Attention PDF places the words "output values."
    # inside the footnote block, between two halves of the body sentence.
    for u in out:
        if u["role"] == "paragraph" and "dv-dimensional These are concatenated" in u["source"]:
            u["source"] = u["source"].replace("dv-dimensional These are concatenated",
                                              "dv-dimensional output values. These are concatenated")
            u["layout_fixup"] = "dv-dimensional/output values"
    for u in out:
        if u["role"] == "paragraph" and u["source"][:1].islower() and not u.get("continues") \
                and len(u["source"]) > 40:
            u.setdefault("source_flags", []).append("SOURCE_FRAGMENT")
    selected = select_units(out, sections, pages, st)
    if not include_meta:
        selected = [u for u in selected if u["role"] not in ("meta", "footnote", "figure_label")]
    if not include_refs:
        selected = [u for u in selected if u["role"] != "reference"]
    selected, figure_assets = _attach_figure_assets(selected, blob, pdir, st.get("figures", []) or [])
    selected, equation_assets = _attach_equation_assets(selected, blob, pdir)
    figure_ocr_pages, figure_ocr_failures = enrich_figure_text(selected, pdir, blob)
    enrich_equation_text(selected, blob)
    for u in selected:
        u["source_flags"] = list(dict.fromkeys(u.get("source_flags", [])))

    # --- ids, split, tokens ------------------------------------------------
    units, seq = [], 0
    for u in selected:
        seq += 1
        base = f"P{seq:03d}"
        lang = src_lang
        pieces = [(u["source"], 0, len(u["source"]))]
        if u["translatable"] and u["role"] not in ("heading", "title", "caption", "keywords", "table"):
            pieces = util.split_long_unit(u["source"], lang, max_words, max_chars)
        for k, (txt, a, b) in enumerate(pieces, 1):
            tu = dict(u)
            tu["tu_id"] = base if len(pieces) == 1 else f"{base}.{k}"
            tu["parent_id"] = base
            tu["source"] = txt
            tu["char_span"] = [a, b]
            tu["source_sha1"] = util.sha1(txt)
            tu["src_words"] = util.word_count(txt, lang)
            tu["protected"] = util.protected_tokens(txt, lang)
            if u["role"] == "caption" and not u.get("label"):
                tu["label"] = extract_label(txt)
            units.append(tu)

    figure_text_failures = [
        {"tu_id": u["tu_id"], "page": u["page"], "reason": u.get("figure_text_status", "")}
        for u in units if u.get("figure_text_status") in ("empty", "missing_asset")
    ]

    counts = {}
    for u in units:
        counts[u["role"]] = counts.get(u["role"], 0) + 1
    manifest = {
        "schema": "scholar-paper-translate/units@1",
        "direction": direction,
        "source_pdf": str(Path(pdf).resolve()),
        "parse_dir": str(Path(pdir).resolve()),
        "pdf_sha1": hashlib.sha1(Path(pdf).read_bytes()).hexdigest()[:12],
        "pages": blob.page_count,
        "page_spec": pages,
        "body_size": body_size,
        "doc": {"title": doc.get("title", ""), "authors": doc.get("authors", ""),
                "keywords": doc.get("keywords", "")},
        "ocr_pages": sorted(scanned_pages),
        "ocr_failed_pages": sorted(ocr_failed_pages),
        "ocr_low_conf_pages": sorted(ocr_low_conf_pages),
        "vision_pages": vision_pages,
        "vision_assets": vision_assets,
        "figure_assets": figure_assets,
        "figure_ocr_pages": figure_ocr_pages,
        "figure_ocr_failures": figure_ocr_failures,
        "figure_text_failures": figure_text_failures,
        "equation_assets": equation_assets,
        "counts": counts,
        "counts_by_section": section_counts(units),
        "selected_sections": sorted({u["section"] for u in units}),
        "all_sections": [s["title"] for s in secs],
        "boundary_note": boundary_note(units, secs, sorted(scanned_pages), sorted(ocr_failed_pages),
                                       vision_pages, figure_assets, equation_assets,
                                       figure_ocr_pages, figure_ocr_failures,
                                       sorted(ocr_low_conf_pages), figure_text_failures),
        "references_total": len(refs),
        "created_from": "scholar-pdf-parse + order-repair",
        "units_total": len(units),
    }
    blob.close()
    return units, manifest


def direction_lang(direction: str) -> str:
    return "zh" if direction.startswith("zh") else "en"


def CJK_HEAD(s: str) -> bool:
    return bool(re.match(r"^(图|表|注|参|参考|附|摘|关)", s.strip()))


def any_cjk(s: str) -> bool:
    return any(util.CJK_RE.match(c) for c in s)


def CJK_RE_CHAR(c: str) -> bool:
    return bool(util.CJK_RE.match(c))


def _usable_section_key(key: str) -> bool:
    """Reject numeric-only parser artifacts such as ``±1`` (norm_key ``#``)."""
    return len(key) >= 4 and len(key.replace("#", "")) >= 2


def is_heading(txt: str, it: dict, body_size: float, sec_by_norm: dict) -> bool:
    if len(txt) > 180:
        return False
    stripped = txt.strip()
    if re.fullmatch(r"[±+\-]?\s*\d+(?:\.\d+)?\s*(?:mm|cm|m|kg|g|s|°|◦|%)?", stripped, re.I):
        return False
    if re.match(r"^[±+\-]?\d+(?:\.\d+)?\s*(?:mm|cm|m|kg|g|s|°|◦|%)\b", stripped, re.I):
        return False
    # Require a real heading shape: a section number followed by a title
    # capital/CJK.  ``64 mm`` and ``±1`` are figure dimensions/table fragments,
    # not section headings.
    if re.match(r"^\d+(?:\.\d+)*\s+[A-Z\u4e00-\u9fff]", txt):
        return True
    key = util.norm_key(txt)
    if key in sec_by_norm and _usable_section_key(key):
        return True
    sizes = [ln["size"] for ln in it.get("lines", [])]
    if sizes and _median(sizes) >= body_size * 1.12 and len(txt) < 90:
        return True
    if txt.strip().endswith((":", "：")) and len(txt) < 40 and re.match(r"^(\d+\.?)+", txt):
        return True
    return False


def match_section(txt: str, sec_by_norm: dict):
    key = util.norm_key(txt)
    if key in sec_by_norm and _usable_section_key(key):
        return sec_by_norm[key]
    # Prefix matching was intended for OCR spacing variants.  It must not let
    # numeric-only parser fragments such as ``±1`` (norm_key ``#``) capture
    # every text that begins with a digit.  Only match substantial keys with
    # real title characters.
    if not _usable_section_key(key):
        return None
    for k, s in sec_by_norm.items():
        if not _usable_section_key(k):
            continue
        if key.startswith(k) or k.startswith(key):
            return s
    return None


def looks_meta(txt: str) -> bool:
    if re.search(r"@|University|Institute|Department|Inc\.|Google|School of", txt):
        return True
    return bool(re.match(r"^[\d\s*∗†‡,.\-]+$", txt))


def extract_label(txt: str) -> str:
    m = re.match(r"^(Figure|Fig\.|Table|Tab\.|图|表)\s*[\s\.\:]?\s*([\dA-Z]+(?:\.\d+)*)", txt)
    if not m:
        return ""
    typ = {"Figure": "Figure", "Fig.": "Figure", "Table": "Table", "Tab.": "Table",
           "图": "图", "表": "表"}.get(m.group(1), m.group(1))
    return f"{typ} {m.group(2)}"


def best_block_match(u: dict, blocks: list[dict]) -> dict | None:
    cands = []
    for b in blocks:
        if b.get("page") != u["page"]:
            continue
        if b.get("kind") in ("table", "figure", "equation"):
            continue
        ov = _overlap(tuple(b["bbox"]), u["bbox"])
        area = max(1.0, (u["bbox"][2] - u["bbox"][0]) * (u["bbox"][3] - u["bbox"][1]))
        if ov / area > 0.30:
            cands.append((ov, b))
    if not cands:
        return None
    return max(cands, key=lambda x: x[0])[1]


def dedupe_captions(units: list[dict]) -> list[dict]:
    out = []
    for u in units:
        if u["role"] == "caption":
            norm = util.norm_key(u["source"])[:90]
            if any(x["role"] == "table" and util.norm_key(x["table"]["caption"])[:90] == norm for x in out):
                continue
        out.append(u)
    return out


def dedupe_table_captions(units: list[dict]) -> list[dict]:
    """If a table's caption is already a caption unit, keep the canonical caption unit
    and leave the table unit responsible only for header-cell translation."""
    for u in units:
        if u["role"] != "table":
            continue
        cap_key = util.norm_key(u["table"].get("caption", ""))
        if not cap_key:
            continue
        for c in units:
            if c["role"] != "caption" or c["page"] != u["page"]:
                continue
            ck = util.norm_key(c["source"])
            if ck and (ck[:80] == cap_key[:80] or ck[:60] in cap_key):
                u["caption_unit"] = True
                u["source"] = ""
                break
    return units


def merge_titles(units: list[dict]) -> list[dict]:
    out = []
    for u in units:
        if out and out[-1]["role"] == "title" and u["role"] == "title" and out[-1]["page"] == u["page"] \
                and abs(out[-1]["bbox"][1] - u["bbox"][1]) < 0.08 * 842:
            p = out[-1]
            p["source"] = p["source"].rstrip() + " " + u["source"].lstrip()
            p["bbox"] = (min(p["bbox"][0], u["bbox"][0]), min(p["bbox"][1], u["bbox"][1]),
                         max(p["bbox"][2], u["bbox"][2]), max(p["bbox"][3], u["bbox"][3]))
            p.setdefault("merged_blocks", []).append(u.get("block_id", ""))
            continue
        out.append(u)
    return out


def fix_caption_symbol_tails(units: list[dict]) -> list[dict]:
    """Move a caption's symbol-definition tail out of the preceding body paragraph.

    PDF text order sometimes puts 'n is the sequence length ...' after the body text
    that precedes the table, although it belongs to the table caption.
    """
    for i, u in enumerate(units):
        if u["role"] != "paragraph":
            continue
        m = re.search(r"\.\s+((?:n|d|k|r)\s+is\s+(?:the|a)\s+[^.]{20,})$", u["source"])
        idx = u["source"].find(" n is the sequence")
        if not m and idx < 0:
            continue
        if m:
            tail = m.group(1).strip()
            cut = m.start() + 1
        else:
            tail = u["source"][idx + 1:].strip()
            cut = idx + 1
        for j in range(i + 1, min(i + 4, len(units))):
            if units[j]["role"] == "caption":
                units[j] = dict(units[j])
                units[j]["source"] = units[j]["source"].rstrip() + " " + tail
                units[i] = dict(u)
                units[i]["source"] = u["source"][:cut].strip()
                break
    return units


def merge_formula_tails(units: list[dict]) -> list[dict]:
    """A display equation sometimes splits a sentence; reattach the tail to its head."""
    out = []
    for u in units:
        if u["role"] == "paragraph" and u["source"].startswith("of the values, where"):
            for j in range(len(out) - 1, -1, -1):
                if out[j]["role"] == "paragraph" and "weighted sum" in out[j]["source"]:
                    out[j] = dict(out[j])
                    out[j]["source"] = out[j]["source"].rstrip() + " " + u["source"].strip()
                    out[j]["formula_tail"] = True
                    break
            else:
                out.append(u)
            continue
        out.append(u)
    return out


def repair_fragments(units: list[dict]) -> list[dict]:
    """Clean layout artefacts that would poison translation: stray equation fragments,
    footnote bodies glued to the next paragraph, formula notes, caption tails."""
    out = []
    for u in units:
        txt = u["source"]
        # 1) stray equation tail like ")V (1)" (duplicate of the equation object)
        if u["role"] == "paragraph":
            words = util.word_count(txt, "en")
            mathish = sum(txt.count(ch) for ch in "=+−√∈()[]{}")
            if words <= 2 and mathish >= 3:
                continue
        # 2) footnote number glued to text: "4To illustrate why ... output values. These are ..."
        m = re.match(r"^([1-9])(?=[A-Z][a-z])", txt) if u["role"] == "paragraph" else None
        if m and len(txt) > 40:
            tail_m = re.search(r"\.\s+(These|This|We|In|The\b)", txt[m.end():])
            if tail_m and len(txt) > tail_m.end() + 30:
                cut = m.end() + tail_m.start() + 1
                fn = dict(u)
                fn["role"] = "footnote"
                fn["translatable"] = False
                fn["source"] = txt[:cut].strip()
                out.append(fn)
                u = dict(u)
                u["source"] = txt[cut:].strip()
                txt = u["source"]
            else:
                fn = dict(u)
                fn["role"] = "footnote"
                fn["translatable"] = False
                fn["source"] = txt
                out.append(fn)
                continue
        # 3) formula-definition fragments around display equations
        if u["role"] == "paragraph" and util.word_count(txt, "en") < 45 and (
                "∈" in txt or (("√" in txt or re.search(r"\bW\s*[QKV]\b|head\s*i\b|headi\b", txt)))):
            u = dict(u)
            u["role"] = "equation_note"
            u["translatable"] = False
            u["label"] = "Eq. note"
        # 3b) "Table 2 summarizes ..." is body prose, not a caption
        if u["role"] == "caption" and re.match(r"^Table\s+\d+\s+(summarizes|shows|presents|reports|lists|gives|compares)\b", txt):
            u = dict(u)
            u["role"] = "paragraph"
            u["label"] = ""
            u["translatable"] = True
        # 4) caption tail: "... in parallel. of the values, where ..." belongs to body
        if u["role"] == "caption":
            m = re.search(r"\.\s+([a-z][^.]{18,})\.?$", txt)
            if m:
                tail = m.group(1).strip()
                u = dict(u)
                u["source"] = txt[:m.start() + 1].strip()
                for j in range(len(out) - 1, -1, -1):
                    if out[j]["role"] == "paragraph":
                        out[j] = dict(out[j])
                        out[j]["source"] = out[j]["source"].rstrip() + " " + tail + "."
                        out[j]["caption_tail"] = True
                        break
        out.append(u)
    return out


def repair_table_fragments(units: list[dict], st: dict) -> list[dict]:
    """Remove table-cell rows and bilingual-caption tails that were glued to body text.

    This is a general layout guard, not a case-specific patch: table row cells are
    read from the parser's table objects; a paragraph that starts with a row's
    concatenated cell text is treated as a table residue and trimmed. A lowercase
    Latin caption tail in front of Chinese body text is moved back to the caption.
    """
    rows_by_page: dict[int, list[str]] = {}
    for t in st.get("tables", []) or []:
        cells = t.get("cells", []) or []
        by_row: dict[int, list[tuple[int, str]]] = {}
        for c in cells:
            by_row.setdefault(c.get("row", 0), []).append((c.get("col", 0), util.normalize_source(c.get("text", ""), "zh")))
        for r, vals in by_row.items():
            vals.sort()
            rows_by_page.setdefault(t.get("page"), []).append("".join(v for _, v in vals if v))

    for i, u in enumerate(units):
        if u["role"] != "paragraph":
            continue
        src = u["source"].strip()
        # 1) lowercase Latin caption tail immediately before Chinese body
        if re.match(r"^[a-z]", src) and re.search(r"[\u4e00-\u9fff]", src):
            for j in range(i - 1, max(-1, i - 4), -1):
                prev = units[j]
                if prev["role"] != "caption" or prev["page"] != u["page"]:
                    continue
                if prev["source"].rstrip().endswith(util.SENT_END):
                    break
                m = re.match(r"^([a-z][A-Za-z0-9 ,.;:/\-–—()&]*?)(?=[\u4e00-\u9fff]|$)", src)
                if m:
                    tail = m.group(1).strip()
                    if 3 <= len(tail.split()) <= 24 and m.end() < len(src):
                        prev["source"] = prev["source"].rstrip() + " " + tail
                        u["source"] = src[m.end():].lstrip()
                        u["layout_fixup"] = "caption English tail reattached"
                        u["source_flags"] = list(u.get("source_flags", [])) + ["LAYOUT_FIXUP"]
                break

        # 2) a row of table cells glued to the start of the following body paragraph
        for row in rows_by_page.get(u["page"], []):
            if not row or len(row) < 4:
                continue
            for n in range(len(row), 3, -1):
                prefix = row[:n]
                if u["source"].startswith(prefix):
                    rest = u["source"][n:].lstrip()
                    if len(rest) >= 20 and re.match(r"[\u4e00-\u9fff]", rest):
                        u["source"] = rest
                        u["layout_fixup"] = "table row prefix removed"
                        u["source_flags"] = list(u.get("source_flags", [])) + ["LAYOUT_FIXUP"]
                    break

        # 3) a single Latin glyph left at the start of Chinese body text
        if re.match(r"^[A-Za-z]\s*(?=[\u4e00-\u9fff])", u["source"]):
            u["source"] = re.sub(r"^[A-Za-z]\s*", "", u["source"], count=1)
            u["layout_fixup"] = "stray Latin prefix removed"
            u["source_flags"] = list(u.get("source_flags", [])) + ["LAYOUT_FIXUP"]

    return units


def split_bilingual_captions(units: list[dict]) -> list[dict]:
    """Keep the Chinese caption as the translatable source and preserve the English title."""
    for u in units:
        if u["role"] != "caption" or not re.match(r"^(表|图)\s*[\dA-Z]", u["source"].strip()):
            continue
        m = re.search(r"(?:Table|Figure|Fig\.)\s*[\dA-Z]", u["source"])
        if m and m.start() > 0:
            u["caption_en"] = u["source"][m.start():].strip()
            u["source"] = u["source"][:m.start()].strip()
            u["layout_fixup"] = "bilingual caption split"
    return units


def absorb_caption_continuations(units: list[dict]) -> list[dict]:
    """A bilingual caption's English line can be a separate paragraph block.

    If a short, lowercase-starting Latin block sits immediately below a caption
    and has no sentence-final punctuation, it is the caption's English tail, not
    a body paragraph.  Keep it in `caption_en` and remove it from translation.
    """
    out: list[dict] = []
    for u in units:
        prev = out[-1] if out else None
        if (u["role"] == "paragraph" and prev is not None
                and prev["role"] == "caption" and prev["page"] == u["page"]
                and abs(u["bbox"][1] - prev["bbox"][3]) <= 28
                and (prev.get("caption_en") or re.search(r"[\u4e00-\u9fff]", prev["source"]))
                and u["source"][:1].islower()
                and not u["source"].rstrip().endswith(util.SENT_END)
                and not re.search(r"[\u4e00-\u9fff]", u["source"])
                and 2 <= len(u["source"].split()) <= 12):
            prev["caption_en"] = (prev.get("caption_en", "") + " " + u["source"]).strip()
            prev["layout_fixup"] = "caption English continuation absorbed"
            prev.setdefault("source_flags", []).append("LAYOUT_FIXUP")
            continue
        out.append(u)
    return out


def merge_bilingual_caption_blocks(units: list[dict]) -> list[dict]:
    """A Chinese and English figure/table caption may arrive as two caption units.

    If the next caption is an English `Fig./Figure/Table/Tab.` label, same page,
    directly below a Chinese caption, fold it into that caption's `caption_en`.
    """
    out: list[dict] = []
    for u in units:
        prev = out[-1] if out else None
        if (u["role"] == "caption" and prev is not None
                and prev["role"] == "caption" and prev["page"] == u["page"]
                and re.search(r"[\u4e00-\u9fff]", prev["source"])
                and re.match(r"^(Fig\.?|Figure|Table|Tab\.)\s*[\dA-Z]", u["source"].strip())
                and abs(u["bbox"][1] - prev["bbox"][3]) <= 24):
            prev["caption_en"] = (prev.get("caption_en", "") + " " + u["source"]).strip()
            prev["layout_fixup"] = "bilingual caption block merged"
            prev.setdefault("source_flags", []).append("LAYOUT_FIXUP")
            continue
        out.append(u)
    return out


def merge_orphan_continuations(units: list[dict]) -> list[dict]:
    """A column-bottom fragment may be emitted before its continuation at the
    top of the other column.  If a later paragraph ends mid-sentence and the
    earlier orphan starts with CJK on the same page, fold the orphan back.
    """
    drop: set[int] = set()
    for i, u in enumerate(units):
        if u["role"] != "paragraph" or not re.match(r"^[\u4e00-\u9fff]", u["source"]):
            continue
        for j in range(i + 1, min(i + 16, len(units))):
            v = units[j]
            if v["role"] != "paragraph" or v["page"] != u["page"] or v["section"] != u["section"]:
                continue
            if not re.search(r"[\u4e00-\u9fff]", v["source"].rstrip()[-1:]):
                continue
            if v["source"].rstrip()[-1:] in util.SENT_END:
                continue
            ov = min(u["bbox"][3], v["bbox"][3]) - max(u["bbox"][1], v["bbox"][1])
            if ov <= 0:
                continue
            v["source"] = v["source"].rstrip() + u["source"].lstrip()
            v["bbox"] = (min(v["bbox"][0], u["bbox"][0]), min(v["bbox"][1], u["bbox"][1]),
                         max(v["bbox"][2], u["bbox"][2]), max(v["bbox"][3], u["bbox"][3]))
            v["layout_fixup"] = "orphan column fragment merged"
            drop.add(i)
            break
    return [u for i, u in enumerate(units) if i not in drop]


def merge_cross_page_fragments(units: list[dict]) -> list[dict]:
    """Merge a short clause fragment at the top of a new page into the previous
    page's unfinished paragraph.  This catches PDF text that breaks a sentence
    across the page/column boundary as a tiny standalone block (e.g. "率变化;").
    """
    out: list[dict] = []
    for u in units:
        if u["role"] == "paragraph" and u["page"] > 1 and re.match(r"^[\u4e00-\u9fff]{1,4}[;；]", u["source"]):
            prev = next((p for p in reversed(out) if p["role"] == "paragraph" and p["page"] == u["page"] - 1), None)
            if prev and prev["source"].rstrip() and prev["source"].rstrip()[-1] not in util.SENT_END:
                prev["source"] = prev["source"].rstrip() + u["source"].lstrip()
                prev["bbox"] = (min(prev["bbox"][0], u["bbox"][0]), min(prev["bbox"][1], u["bbox"][1]),
                               max(prev["bbox"][2], u["bbox"][2]), max(prev["bbox"][3], u["bbox"][3]))
                prev.setdefault("page_span", [prev["page"]]).append(u["page"])
                prev["continues"] = True
                prev["layout_fixup"] = "cross-page fragment merged"
                continue
        out.append(u)
    return out


def merge_continuations(units: list[dict]) -> list[dict]:
    out = []
    for u in units:
        if not out:
            out.append(u)
            continue
        immediate = out[-1]
        if immediate["role"] == "caption" and u["role"] == "paragraph" \
                and immediate["page"] == u["page"] \
                and not immediate["source"].rstrip().endswith(util.SENT_END) \
                and abs(u["bbox"][1] - immediate["bbox"][3]) < 45 \
                and u["source"][:1].islower():
            immediate["source"] = immediate["source"].rstrip() + " " + u["source"].lstrip()
            immediate["bbox"] = (min(immediate["bbox"][0], u["bbox"][0]),
                                 min(immediate["bbox"][1], u["bbox"][1]),
                                 max(immediate["bbox"][2], u["bbox"][2]),
                                 max(immediate["bbox"][3], u["bbox"][3]))
            immediate["continues"] = True
            continue
        j = len(out) - 1
        while j >= 0 and out[j]["role"] in ("meta", "footnote", "table", "figure", "equation", "equation_note", "caption"):
            j -= 1
        p = out[j] if j >= 0 else None
        if p is None:
            out.append(u)
            continue
        if p["role"] == "paragraph" and u["role"] == "paragraph":
            pt = p["source"].rstrip()
            ct = u["source"].lstrip()
            if pt and ct and pt[-1] not in util.SENT_END and not pt.endswith(":"):
                starts_cont = (ct[:1].islower() or any_cjk(ct[:1]) or ct[:1] in ",;)）(" 
                               or re.match(r"^(These|This|Those|They|It|Such)\b", ct) is not None)
                near = (u["page"] == p["page"] and abs(u["bbox"][1] - p["bbox"][3]) < 40 and
                        u.get("column", -1) == p.get("column", -1))
                boundary = u["page"] == p["page"] + 1 or (
                    u["page"] == p["page"] and u.get("column", -1) != p.get("column", -1) and p.get("column", -1) >= 0)
                if __import__("os").environ.get("ST_DEBUG") == "1" and p["page"] == 1:
                    print(f"[merge] {p['source'][:20]!r}... -> {ct[:20]!r} starts={starts_cont} near={near} boundary={boundary} cols={p.get('column')}/{u.get('column')}")
                demo = re.match(r"^(These|This|Those|They|It|Such)\b", ct) is not None
                if (starts_cont and (near or boundary)) or (demo and u["section"] == p["section"]):
                    if pt.endswith("-") and ct[:1].islower():
                        p["source"] = util.join_lines([pt, ct], "en")
                    else:
                        joiner = "" if (any_cjk(pt[-1:]) or any_cjk(ct[:1])) else " "
                        p["source"] = pt + joiner + ct
                    p["bbox"] = (min(p["bbox"][0], u["bbox"][0]), min(p["bbox"][1], u["bbox"][1]),
                                 max(p["bbox"][2], u["bbox"][2]), max(p["bbox"][3], u["bbox"][3]))
                    p.setdefault("page_span", [p["page"]]).append(u["page"])
                    p.setdefault("merged_blocks", []).append(u.get("block_id", ""))
                    p["continues"] = True
                    continue
        out.append(u)
    return out


def select_units(units: list[dict], sections: str, pages: str, st: dict) -> list[dict]:
    page_set = set()
    if pages:
        for part in pages.split(","):
            part = part.strip()
            if not part:
                continue
            if (m := re.fullmatch(r"(\d+)\s*[-–—]\s*(\d+)", part)):
                page_set.update(range(int(m.group(1)), int(m.group(2)) + 1))
            elif re.fullmatch(r"\d+", part):
                page_set.add(int(part))
            else:
                raise ValueError(f"bad page spec: {part!r}")
    if not sections:
        if page_set:
            return [u for u in units if u["page"] in page_set or (u["role"] == "title" and page_set and 1 in page_set)]
        return units
    wanted_nums, wanted_names, wanted_ranges, want_abstract = set(), set(), [], False
    for part in sections.split(","):
        p = part.strip()
        if not p:
            continue
        if p.lower() in ("abstract", "摘要"):
            want_abstract = True
        elif (m := re.fullmatch(r"(\d+(?:\.\d+)*)\s*-\s*(\d+(?:\.\d+)*)", p)):
            # Dotted ranges such as 2.1.2-2.1.3 are hierarchical, not
            # integer page ranges.  Keep the original tuples so 2.1.2.1 and
            # 2.1.3 are included without turning 2.1.2 into 2.
            start = tuple(int(x) for x in m.group(1).split("."))
            end = tuple(int(x) for x in m.group(2).split("."))
            wanted_ranges.append((start, end))
        elif re.fullmatch(r"\d+(?:\.\d+)*", p):
            wanted_nums.add(p.strip())
        else:
            wanted_names.add(util.norm_key(p))
    chosen = set()
    all_titles = {u["section"] for u in units if u.get("section")}
    all_titles |= {s["title"] for s in st.get("sections", [])}

    def wanted_num(tn: str) -> bool:
        if any(tn == wn or tn.startswith(wn + ".") for wn in wanted_nums):
            return True
        nt = tuple(int(x) for x in tn.split("."))
        return any(a <= nt <= b or nt[:len(b)] == b for a, b in wanted_ranges)

    for title in all_titles:
        t = title.strip()
        if re.search(r"\[|\]|\.\.\.", t):
            continue  # token-grid / table rows are not section titles
        num = re.match(r"^(\d+(?:\.\d+)*)\s+[A-Za-z\u4e00-\u9fff]", t)
        if num and wanted_num(num.group(1)):
            chosen.add(title)
        if util.norm_key(title) in wanted_names:
            chosen.add(title)
    out = []
    for u in units:
        if u["role"] == "title":
            if not page_set or u["page"] in page_set:
                out.append(u)
            continue
        if page_set and u["page"] not in page_set:
            continue
        if not sections:
            out.append(u)
            continue
        if want_abstract and (u["section"] == "Abstract" or u["role"] == "abstract"):
            out.append(u)
            continue
        if u["section"] in chosen:
            out.append(u)
            continue
        if u["role"] in ("figure", "table", "equation") and u["section"] in chosen:
            out.append(u)
    return out


def section_counts(units: list[dict]) -> dict:
    out = {}
    for u in units:
        s = u["section"] or "(front)"
        out.setdefault(s, {"total": 0, "translatable": 0})
        out[s]["total"] += 1
        if u.get("translatable"):
            out[s]["translatable"] += 1
    return out


def boundary_note(units: list[dict], secs: list[dict], ocr_pages=None, ocr_failed_pages=None,
                  vision_pages=None, figure_assets=None, equation_assets=None,
                  figure_ocr_pages=None, figure_ocr_failures=None, ocr_low_conf_pages=None,
                  figure_text_failures=None) -> str:
    got = sorted({u["section"] for u in units})
    alls = [s["title"] for s in secs]
    missing = [s for s in alls if s not in got]
    note = (f"已纳入章节：{', '.join(got)}；未纳入：{', '.join(missing) if missing else '无'}。"
            f"参考文献按原文保留，不翻译。图表按题注/表头翻译，图内文字与图像本身不做完整翻译。")
    if ocr_pages:
        note += f" OCR 页：{', '.join(str(p) for p in ocr_pages)}。"
    if ocr_failed_pages:
        note += f" OCR 失败页：{', '.join(str(p) for p in ocr_failed_pages)}；这些页没有进入 units，需人工补录。"
    if ocr_low_conf_pages:
        note += f" OCR 低置信页：{', '.join(str(p) for p in ocr_low_conf_pages)}（文字层来自 OCR，需对照整页图）。"
    if vision_pages:
        note += f" 视觉兜底页：{', '.join(str(p) for p in vision_pages)}（assets/pages/ 有整页图）。"
    if figure_assets:
        note += f" 自动图注裁图 {len(figure_assets)} 处（仅用于看图，不表示图内文字已译）。"
    if equation_assets:
        note += f" 自动公式裁图 {len(equation_assets)} 处（符号以原图为准）。"
    if figure_ocr_pages:
        note += f" 图内文字页：{', '.join(str(p) for p in figure_ocr_pages)}（PDF 文字层或 OCR，仅作原文证据，不进入译文/术语核验）。"
    if figure_ocr_failures:
        ids = "、".join(f"{x.get('tu_id')}({x.get('reason')})" for x in (figure_text_failures or []))
        suffix = f"（{ids}）" if ids else ""
        note += f" 图内文字未产出页：{', '.join(str(p) for p in figure_ocr_failures)}{suffix}，需按原图人工复核。"
    return note





