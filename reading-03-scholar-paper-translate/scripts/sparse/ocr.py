"""扫描件层：无文字层页面检测、图像渲染、RapidOCR 识别与可疑项标注。"""

from __future__ import annotations

import re

import pymupdf

from . import model as M

_ENGINE = None
SUSPECT = [
    (re.compile(r"[0-9]+[OoIl|]"), "数字与字母混淆"),
    (re.compile(r"[�\ufffd]"), "替换字符"),
    (re.compile(r"[\ue000-\uf8ff]"), "私用区乱码"),
    (re.compile(r"[口日曰]{2,}"), "汉字粘连"),
]


class OCRUnavailable(RuntimeError):
    """OCR 依赖缺失。"""


def _engine():
    global _ENGINE
    if _ENGINE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception as exc:  # noqa: BLE001
            raise OCRUnavailable(
                "rapidocr-onnxruntime 未安装：pip install rapidocr-onnxruntime，"
                "或改用 --ocr agent 由多模态视觉逐页识读"
            ) from exc
        _ENGINE = RapidOCR()
    return _ENGINE


def page_text_chars(page) -> int:
    return len(page.get_text("text").strip())


def page_is_scanned(page, median_chars: float) -> bool:
    chars = page_text_chars(page)
    if chars >= 40:
        return False
    if median_chars and chars > 0.15 * median_chars:
        return False
    pix_area = page.rect.width * page.rect.height
    img_area = 0.0
    for blk in page.get_text("dict")["blocks"]:
        if blk["type"] == 1:
            b = blk["bbox"]
            img_area += max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    return img_area >= 0.35 * pix_area or chars == 0


def ocr_page(page, page_index: int, dpi: int = 300, retry_dpi: int = 420):
    """整页 OCR，返回与文本层同构的行模型。"""
    engine = _engine()
    import numpy as np

    best = None
    for d in (dpi, retry_dpi):
        pix = page.get_pixmap(matrix=pymupdf.Matrix(d / 72, d / 72), colorspace=pymupdf.csRGB, alpha=False)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)[:, :, ::-1]
        result, _ = engine(img)
        if result and (best is None or len(result) > len(best[0])):
            best = (result, d)
        if result and len(result) >= 4:
            break
    if not best or not best[0]:
        return {"lines": [], "images": [], "width": page.rect.width, "height": page.rect.height, "ocr": {"engine": "rapidocr", "dpi": dpi, "lines": 0, "failed": True}}
    result, used_dpi = best
    scale = 72.0 / used_dpi
    lines = []
    for box, text, score in result:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        bbox = [min(xs) * scale, min(ys) * scale, max(xs) * scale, max(ys) * scale]
        txt = M.clean_text(text).strip()
        if not txt:
            continue
        size = round(max(6.0, (bbox[3] - bbox[1]) * 0.78), 2)
        lines.append(
            {
                "id": f"p{page_index + 1}_o{len(lines) + 1}",
                "page": page_index + 1,
                "bbox": M.rect(bbox),
                "text": txt,
                "size": size,
                "bold": False,
                "italic": False,
                "font": "ocr",
                "spans": [{"text": txt, "bbox": M.rect(bbox), "size": size, "flags": 0, "font": "ocr"}],
                "chrome": False,
                "footnote": False,
                "in_table": False,
                "column": None,
                "spanning": False,
                "rotated": False,
                "source": "ocr",
                "score": round(float(score), 3),
            }
        )
    return {
        "lines": lines,
        "images": [],
        "width": page.rect.width,
        "height": page.rect.height,
        "ocr": {
            "engine": "rapidocr-onnxruntime",
            "dpi": used_dpi,
            "lines": len(lines),
            "mean_score": round(sum(l["score"] for l in lines) / max(1, len(lines)), 3),
            "failed": False,
        },
    }


def review_lines(lines) -> list[dict]:
    """不自动改字：只把低置信与可疑模式挑出来交给人工/Agent 复核。"""
    out = []
    for ln in lines:
        flags = []
        if ln.get("score") is not None and ln["score"] < 0.60:
            flags.append(f"low_score={ln['score']}")
        for rx, name in SUSPECT:
            if rx.search(ln["text"]):
                flags.append(name)
        if flags:
            out.append(
                {
                    "line_id": ln["id"],
                    "page": ln["page"],
                    "bbox": ln["bbox"],
                    "text": ln["text"],
                    "flags": flags,
                }
            )
    return out


def render_pages_for_vision(doc, outdir, pages=(0,), dpi: int = 220):
    """OCR 不可用时的保底路径：把页面渲染成 PNG，交给多模态视觉逐页识读。"""
    from pathlib import Path

    paths = []
    Path(outdir).mkdir(parents=True, exist_ok=True)
    for idx in pages:
        page = doc[idx]
        pix = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72, dpi / 72), alpha=False)
        p = Path(outdir) / f"page-{idx + 1:03d}.png"
        pix.save(str(p))
        paths.append(str(p))
    return paths
