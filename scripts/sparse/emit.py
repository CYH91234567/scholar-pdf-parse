"""输出层：Markdown 正文、结构化 JSON、证据索引、nature-reader 兼容 source_map、图表/公式裁剪件。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pymupdf

from . import model as M
from .tables import to_html, to_markdown

MARKER = "<!-- {id} | p.{page} | {bbox} -->"


def bbox_str(b) -> str:
    return ",".join(f"{v:.1f}" for v in b)


def dump_json(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def dump_jsonl(path: Path, rows) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def crop_asset(doc, page_no: int, bbox, out_path: Path, dpi: int = 200) -> bool:
    try:
        page = doc[page_no - 1]
        rect = pymupdf.Rect(bbox) & page.rect
        if rect.is_empty or rect.width < 8 or rect.height < 8:
            return False
        out_path.parent.mkdir(parents=True, exist_ok=True)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72, dpi / 72), clip=rect, alpha=False)
        pix.save(str(out_path))
        return True
    except Exception:  # noqa: BLE001
        return False


def render_markdown(name: str, meta: dict, blocks: list[dict], sections: list[dict], tables, figures,
                    equations, references, footnotes, chrome, pages_meta, opts) -> str:
    out = []
    out.append(f"<!-- scholar-pdf-parse v1.2.1 | source: {name} | pages: {len(pages_meta)} -->")
    if meta.get("title"):
        out.append(f"# {meta['title']}")
    if meta.get("authors"):
        out.append(f"*{meta['authors']}*")
    if meta.get("affiliations"):
        out.append(f"<sub>{meta['affiliations']}</sub>")
    out.append("")
    cur_page = None
    for b in blocks:
        if b.get("absorbed_by") or b.get("merged_into"):
            continue
        if b["kind"] == "footnote":
            continue
        if b["page"] != cur_page:
            cur_page = b["page"]
            pm = pages_meta[b["page"] - 1]
            out.append(f"<!-- === page {b['page']} / printed {pm['printed']} | columns={pm['columns']} === -->")
            out.append("")
        kind = b["kind"]
        anchor = MARKER.format(id=b["id"], page=b["page"], bbox=bbox_str(b["bbox"]))
        if kind == "title":
            continue
        elif kind in ("authors", "affiliation"):
            continue
        elif kind == "heading":
            lvl = min(6, b.get("heading", {}).get("level", 1) + 1)
            out.append("")
            out.append("#" * lvl + " " + b["text_plain"].strip())
            out.append(anchor)
        elif kind == "abstract":
            out.append(f"> **摘要**：{b.get('value') or b['text_plain'].strip()}")
            out.append(anchor)
        elif kind == "keywords":
            out.append(f"**关键词**：{b.get('value') or b['text_plain'].strip()}")
            out.append(anchor)
        elif kind == "caption":
            out.append(f"*{b['text_plain'].strip()}*　{anchor}")
        elif kind == "table":
            cap = b.get("caption")
            if cap:
                out.append(f"**{cap}**")
            out.append(to_markdown(b))
            out.append(f"<details><summary>表格结构（含合并单元格）</summary>{to_html(b)}</details>")
            out.append(anchor)
        elif kind == "figure":
            asset = b.get("asset")
            if asset:
                out.append(f"![{b['id']}]({asset})")
            else:
                out.append(f"> [图像 {b['id']} 未裁剪，位置见 {bbox_str(b['bbox'])}]")
            out.append(anchor)
        elif kind == "equation":
            num = b.get("equation", {}).get("number")
            latex = b.get("equation", {}).get("latex") if opts.get("equation_render", "latex") == "latex" else b["text_plain"]
            tail = f"  ({num})" if num else ""
            out.append("$$")
            out.append(latex)
            out.append("$$" + tail)
            out.append(anchor)
        elif kind == "reference_group":
            for entry in b.get("reference_entries", []):
                # 无编号文献（ACL/MLA 体例）不能印出 "None"，直接给正文
                lead = f"{entry['marker']} " if entry.get("marker") else ""
                out.append(f"{lead}{entry['text']}")
            out.append(anchor)
        else:
            out.append(b["text"].strip() if b.get("text") else b["text_plain"].strip())
            out.append(anchor)
        out.append("")
    if references:
        out.append(f"\n<!-- 参考文献条目共 {len(references)} 条，明细见 structure.json -->")
    if footnotes:
        out.append("\n## 脚注（版式层，已从正文剥离）\n")
        for f in footnotes:
            out.append(f"- p.{f['page']}：{f['text']}")
    if chrome:
        out.append("\n## 页眉页脚（已剔除，保留供核对）\n")
        for c in chrome:
            out.append(f"- p.{c['page']}：`{c['text']}`")
    return "\n".join(out).replace("\n\n\n", "\n\n")


def build_source_map(name: str, sha: str, meta: dict, blocks: list[dict], tables, figures, equations,
                     pages_meta, opts) -> dict:
    """对齐 nature-reader 的 source_map.json 契约：块锚点 + 图表/公式 + 低置信清单。"""
    blocks_out = []
    for b in blocks:
        if b.get("absorbed_by") or b.get("merged_into"):
            continue
        blocks_out.append(
            {
                "id": b["id"],
                "page": b["page"],
                "printed_page": pages_meta[b["page"] - 1]["printed"],
                "bbox": b["bbox"],
                "kind": b["kind"],
                "section": b.get("section_id"),
                "section_title": b.get("section_title"),
                "text": b["text_plain"],
                "text_with_scripts": b.get("text"),
                "confidence": b.get("confidence", "high"),
                "method": b.get("method", "text_layer"),
                "asset": b.get("asset"),
            }
        )
    low = [b["id"] for b in blocks
           if b.get("confidence") == "low" and not (b.get("absorbed_by") or b.get("merged_into"))]
    return {
        "schema": "scholar-pdf-parse/source_map@1",
        "compatible_with": ["nature-reader/output-contract", "nature-paper-card"],
        "source": {
            "file": name,
            "sha256": sha,
            "pages": len(pages_meta),
            "lang": meta.get("lang"),
            "doi": meta.get("doi"),
            "parser": "scholar-pdf-parse v1.2.1",
            "options": opts,
        },
        "document": {
            "title": meta.get("title"),
            "authors": meta.get("authors"),
            "affiliations": meta.get("affiliations"),
            "abstract": meta.get("abstract"),
            "keywords": meta.get("keywords"),
        },
        "blocks": blocks_out,
        "equations": equations,
        "figures": figures,
        "tables": tables,
        "low_confidence_blocks": low,
    }


def build_evidence(blocks, tables, equations, figures, refs) -> dict:
    idx = {}
    for b in blocks:
        if b.get("absorbed_by") or b.get("merged_into"):
            continue
        idx[b["id"]] = {
            "page": b["page"],
            "bbox": b["bbox"],
            "kind": b["kind"],
            "method": b.get("method", "text_layer"),
            "confidence": b.get("confidence", "high"),
            "source": b.get("source", "text_layer"),
            "in_raw_layer": b.get("in_raw_layer"),
            "columns": b.get("columns_used"),
        }
    for t in tables:
        idx.setdefault(t["id"], {"page": t["page"], "bbox": t["bbox"], "kind": "table",
                                 "method": t["method"], "confidence": t["confidence"],
                                 "cells": [{"r": c["row"], "c": c["col"], "rowspan": c["rowspan"],
                                            "colspan": c["colspan"], "bbox": c["bbox"]} for c in t["cells"]]})
    for e in equations:
        idx.setdefault(e["id"], {"page": e["page"], "bbox": e["bbox"], "kind": "equation",
                                 "method": e["method"], "confidence": e["confidence"]})
    for f in figures:
        idx.setdefault(f["id"], {"page": f["page"], "bbox": f["bbox"], "kind": "figure",
                                 "confidence": f.get("confidence", "high"), "asset": f.get("asset")})
    for r in refs:
        idx.setdefault(f"R{r['n']:03d}", {"page": r["page"], "bbox": r["bbox"], "kind": "reference",
                                         "block": r["block_id"], "offset": r["offset_in_block"]})
    return {"schema": "scholar-pdf-parse/evidence@1", "units": idx}


def build_structure(meta, sections, tables, figures, equations, references, footnotes, chrome, pages_meta, ocr_info) -> dict:
    return {
        "schema": "scholar-pdf-parse/structure@1",
        "document": meta,
        "pages": pages_meta,
        "sections": sections,
        "tables": [
            {
                "id": t["id"], "page": t["page"], "bbox": t["bbox"], "nrows": t["nrows"], "ncols": t["ncols"],
                "caption": t.get("caption"), "label": t.get("label"), "number": t.get("number"),
                "caption_block": t.get("caption_block"), "caption_bbox": t.get("caption_bbox"),
                "confidence": t["confidence"], "method": t["method"],
                "fill_ratio": t.get("fill_ratio"), "continued_from": t.get("continued_from"),
                "continued_to": t.get("continued_to"), "asset": t.get("asset"), "csv": t.get("csv"),
                "cells": [
                    {"row": c["row"], "col": c["col"], "rowspan": c["rowspan"], "colspan": c["colspan"],
                     "text": c["text"], "bbox": c["bbox"]}
                    for c in t["cells"]
                ],
                "merged_cells": [
                    {"row": c["row"], "col": c["col"], "rowspan": c["rowspan"], "colspan": c["colspan"],
                     "text": c["text"]}
                    for c in t["cells"] if c["rowspan"] > 1 or c["colspan"] > 1
                ],
            }
            for t in tables
        ],
        "figures": figures,
        "equations": equations,
        "references": references,
        "footnotes": footnotes,
        "chrome": chrome,
        "ocr": ocr_info,
        "stats": {
            "sections": len(sections),
            "tables": len(tables),
            "figures": len(figures),
            "equations": len(equations),
            "equations_numbered": sum(1 for e in equations if e.get("number")),
            "references": len(references),
            "merged_cells": sum(1 for t in tables for c in t["cells"] if c["rowspan"] > 1 or c["colspan"] > 1),
        },
    }
