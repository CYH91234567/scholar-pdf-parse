"""Render bilingual markdown + machine-readable alignment + human QA report."""
from __future__ import annotations

import csv
import re
from pathlib import Path

from . import glossary as G
from . import util


def build_alignment(units: list[dict], targets: dict[str, dict], result: dict, glossary: dict) -> list[dict]:
    by_id = {r["tu_id"]: r for r in result["records"] if r.get("role")}
    term_forms = {e["term_id"]: e for e in glossary.get("entries", [])}
    out = []
    for u in units:
        t = targets.get(u["tu_id"], {}) or {}
        r = by_id.get(u["tu_id"], {})
        terms_used = [tid for tid in (t.get("terms") or []) if tid in term_forms]
        used_forms = []
        for tid in terms_used:
            e = term_forms[tid]
            if any(f and f in (t.get("target") or "") for f in G.target_forms(e)):
                used_forms.append({"term_id": tid, "src": e["src"], "target": e["target"]})
        out.append({
            "tu_id": u["tu_id"],
            "page": u["page"],
            "page_span": u.get("page_span", [u["page"]]),
            "bbox": [round(v, 1) for v in u["bbox"]],
            "column": u.get("column", -1),
            "section": u["section"],
            "section_id": u.get("section_id", ""),
            "role": u["role"],
            "label": u.get("label", ""),
            "source_anchor": u.get("block_id", ""),
            "source": u["source"],
            "target": t.get("target", ""),
            "source_sha1": u.get("source_sha1", ""),
            "confidence": t.get("confidence", "medium"),
            "terms": terms_used,
            "terms_verified": used_forms,
            "flags": r.get("flags", []),
            "info": r.get("info", {}),
            "notes": t.get("notes", ""),
            "method": t.get("method", ""),
            "layout_fixup": u.get("layout_fixup", ""),
            "figure_text": u.get("figure_text", ""),
            "figure_text_confidence": u.get("figure_text_confidence", 0.0),
            "figure_text_source": u.get("figure_text_source", ""),
            "figure_text_gloss": u.get("figure_text_gloss", ""),
            "figure_text_gloss_terms": u.get("figure_text_gloss_terms", []),
            "figure_text_gloss_coverage": u.get("figure_text_gloss_coverage", 0.0),
            "equation_text_layer": (u.get("equation") or {}).get("text_layer", ""),
            "table": t.get("table") if u["role"] == "table" else None,
        })
    return out


def _md_cell(s: str) -> str:
    return str(s).replace("|", "\\|").replace("\n", "<br>")


def table_markdown(u: dict, tgt: dict) -> str:
    tb = u.get("table") or {}
    header_src = [c.get("text", "") for c in tb.get("cells", []) if c.get("row") == 0]
    header_tgt = ((tgt or {}).get("table") or {}).get("header") or []
    lines = []
    if header_src:
        lines.append("| 表头（原文） | 表头（译文） |")
        lines.append("| --- | --- |")
        for i, h in enumerate(header_src):
            t = header_tgt[i] if i < len(header_tgt) else ""
            lines.append(f"| {_md_cell(h)} | {_md_cell(t)} |")
    asset = tb.get("asset")
    if asset:
        lines.append("")
        lines.append(f"![{u.get('label') or u['tu_id']}]({asset})")
        lines.append("")
        lines.append(f"_数据区按原图保留，未改写数字；原图：`{asset}`，单元格坐标见 `alignment.jsonl`。_")
    if tb.get("asset") and not header_src:
        lines.append("")
        lines.append(f"_表图资源：`{asset}`_")
    return "\n".join(lines)


def _math_block(s: str) -> str:
    """Return a portable display-math block without double-wrapping delimiters."""
    s = (s or "").strip()
    if s.startswith("$$") and s.endswith("$$"):
        return s
    if s.startswith("$") and s.endswith("$") and len(s) > 2:
        s = s[1:-1].strip()
    return "$$\n" + s + "\n$$"


def _equation_id_map(units: list[dict]) -> dict[str, str]:
    """Prefer the parser's E-number (matching assets/equations/E###.png); fall back to order."""
    out, used = {}, set()
    seq = 1
    for u in [x for x in units if x.get("role") == "equation"]:
        asset = ((u.get("equation") or {}).get("asset") or "")
        stem = Path(asset).stem if asset else ""
        if re.fullmatch(r"E\d{3,}", stem) and stem not in used:
            eid = stem
        else:
            while f"E{seq:03d}" in used:
                seq += 1
            eid = f"E{seq:03d}"
        out[u["tu_id"]] = eid
        used.add(eid)
    return out


def build_source_map(units: list[dict], targets: dict[str, dict], result: dict,
                     glossary: dict, manifest: dict, eq_ids: dict[str, str]) -> dict:
    """Export a nature-reader-style source map keyed by stable TU/block anchors."""
    role_map = {
        "title": "heading", "abstract": "paragraph", "heading": "heading",
        "paragraph": "paragraph", "caption": "caption", "table": "table",
        "figure": "figure", "equation": "equation", "equation_note": "note",
        "reference": "reference", "meta": "note", "footnote": "note",
    }
    blocks, pages = [], {}
    for u in units:
        tid = u["tu_id"]
        t = targets.get(tid, {}) or {}
        is_eq = u.get("role") == "equation"
        item = {
            "id": eq_ids.get(tid, tid) if is_eq else tid,
            "tu_id": tid,
            "source_block_id": u.get("block_id", ""),
            "page": u["page"],
            "page_span": u.get("page_span", [u["page"]]),
            "type": role_map.get(u.get("role"), "paragraph"),
            "role": u.get("role"),
            "section": u.get("section", ""),
            "section_id": u.get("section_id", ""),
            "order": len(blocks) + 1,
            "original_text": u.get("source", ""),
            "translation": (t.get("target") or ""),
            "bbox": [round(v, 1) for v in u.get("bbox", [])],
            "confidence": t.get("confidence", "medium"),
            "flags": result.get("flags_by_tu", {}).get(tid, []),
            "source_sha1": u.get("source_sha1", ""),
            "notes": t.get("notes", ""),
            "layout_fixup": u.get("layout_fixup", ""),
        }
        if u.get("caption_en"):
            item["caption_en"] = u["caption_en"]
        if u.get("figure_asset"):
            item["figure_asset"] = u["figure_asset"]
            item["figure_asset_guess"] = bool(u.get("figure_asset_guess"))
        if u.get("role") == "equation":
            eq = u.get("equation") or {}
            item["equation_id"] = eq_ids.get(tid, "")
            item["equation_number"] = eq.get("number")
            item["latex"] = eq.get("latex") or u.get("source", "")
            if eq.get("text_layer"):
                item["text_layer"] = eq["text_layer"]
                item["text_layer_similarity"] = eq.get("text_layer_similarity")
                item["text_layer_partial"] = bool(eq.get("text_layer_partial"))
            item["image_path"] = eq.get("asset")
        blocks.append(item)
        pages.setdefault(u["page"], []).append(tid)

    figures, equations = [], []
    for u in units:
        if u.get("role") == "figure":
            fig = u.get("figure") or {}
            figures.append({
                "id": u["tu_id"], "page": u["page"],
                "caption_id": (fig.get("caption_unit") or u.get("caption_id") or ""),
                "image_path": fig.get("asset"), "bbox": [round(v, 1) for v in u.get("bbox", [])],
                "text_ocr": u.get("figure_text", ""),
                "text_ocr_confidence": u.get("figure_text_confidence", 0.0),
                "text_ocr_source": u.get("figure_text_source", ""),
                "text_gloss": u.get("figure_text_gloss", ""),
                "text_gloss_terms": u.get("figure_text_gloss_terms", []),
                "text_gloss_coverage": u.get("figure_text_gloss_coverage", 0.0),
                "placement_hint": "near_first_mention",
            })
        elif u.get("figure_asset"):
            figures.append({
                "id": u["tu_id"] + "-figure",
                "page": u["page"],
                "caption_id": u["tu_id"],
                "image_path": u["figure_asset"],
                "bbox": [round(v, 1) for v in u.get("bbox", [])],
                "auto_cropped": True,
                "text_ocr": u.get("figure_text", ""),
                "text_ocr_confidence": u.get("figure_text_confidence", 0.0),
                "text_ocr_source": u.get("figure_text_source", ""),
                "text_gloss": u.get("figure_text_gloss", ""),
                "text_gloss_terms": u.get("figure_text_gloss_terms", []),
                "text_gloss_coverage": u.get("figure_text_gloss_coverage", 0.0),
                "placement_hint": "near_caption",
            })
        if u.get("role") == "equation":
            eq = u.get("equation") or {}
            item = {
                "id": eq_ids.get(u["tu_id"], u["tu_id"]), "tu_id": u["tu_id"], "page": u["page"],
                "equation_number": eq.get("number"), "latex": eq.get("latex") or u.get("source", ""),
                "bbox": [round(v, 1) for v in u.get("bbox", [])],
                "confidence": "low" if eq.get("number_status") == "absent" else "medium",
                "image_path": eq.get("asset"),
            }
            if eq.get("text_layer"):
                item["text_layer"] = eq["text_layer"]
                item["text_layer_similarity"] = eq.get("text_layer_similarity")
                item["text_layer_partial"] = bool(eq.get("text_layer_partial"))
            equations.append(item)

    return {
        "schema": "scholar-paper-translate/source-map@1",
        "paper": {
            "title": (manifest.get("doc") or {}).get("title", ""),
            "source_pdf": manifest.get("source_pdf", ""),
            "source_type": "pdf", "language": manifest.get("direction", "").split("-")[0],
            "direction": manifest.get("direction", ""),
            "pages": manifest.get("pages"),
            "boundary_note": manifest.get("boundary_note", ""),
            "source_coverage": result.get("source_coverage") or {},
        },
        "blocks": blocks,
        "pages": [{"page": p, "block_ids": ids} for p, ids in sorted(pages.items())],
        "figures": figures,
        "equations": equations,
        "glossary": [{
            "term_id": e.get("term_id"), "term": e.get("src"), "translation": e.get("target"),
            "policy": e.get("policy"), "forbidden": e.get("forbidden") or [],
        } for e in glossary.get("entries", [])],
    }


def _figure_text_line(u: dict) -> str:
    """Label figure text by provenance; OCR confidence is not claimed for PDF text."""
    text = (u.get("figure_text") or "").strip()
    if not text:
        return ""
    source = u.get("figure_text_source") or "ocr"
    if source == "pdf_text":
        return (f"**图内文字（PDF 文字层，原文证据）**：{text}。"
                "文字层来自 PDF 矢量文字，保留排版形式（可能把下划线/上下标拆成相邻字符）；不代表图像本身已译。")
    conf = u.get("figure_text_confidence")
    conf_s = f"，OCR 均分 {conf:.2f}" if isinstance(conf, (int, float)) and conf else ""
    return (f"**图内文字（OCR，原文证据）**：{text}{conf_s}。仅供回看原图，"
            "不作为术语/事实核验来源。")


def _figure_gloss_line(u: dict) -> str:
    gloss = (u.get("figure_text_gloss") or "").strip()
    if not gloss:
        return ""
    terms = u.get("figure_text_gloss_terms") or []
    cov = float(u.get("figure_text_gloss_coverage") or 0.0)
    suffix = f"（覆盖 {cov:.0%}；命中 {', '.join(terms)}）" if terms else ""
    return (f"**图内术语映射（仅锁表命中，非完整翻译）**：{gloss}{suffix}。"
            "未命中的标签和原始文字仍在上一行，翻译时不要把它当成整图译文。")


def render_bilingual(run_dir: Path, units: list[dict], targets: dict[str, dict], result: dict,
                     glossary: dict, manifest: dict, status: dict) -> str:
    m = result["metrics"]
    lines = []
    doc = manifest.get("doc", {})
    title = doc.get("title") or Path(manifest.get("source_pdf", "")).stem
    lines.append(f"# {title} · 双语对照")
    lines.append("")
    scope_label = manifest.get("page_spec") or ("所选章节（见下行）" if manifest.get("selected_sections") else "全文")
    lines.append(f"- 方向：`{manifest.get('direction')}`；源文件：`{Path(manifest.get('source_pdf','')).name}`；"
                 f"共 {manifest.get('pages')} 页，本结果覆盖 {scope_label}")
    lines.append(f"- 范围：{manifest.get('boundary_note')}")
    lines.append(f"- 段号规则：`P###` 为阅读顺序段号，`.1/.2` 表示同一长段按句边界切分；"
                 f"`p.N` 为 PDF 页，`[S###]` 为解析块锚点（含 bbox，见 `alignment.jsonl`）。")
    lines.append(f"- 术语表：{len(glossary.get('entries', []))} 条，锁定译名；"
                 f"术语一致率 **{m['term_consistency_rate']:.1%}**（{m['term_ok_pairs']}/{m['term_required_pairs']} 次）")
    lines.append(f"- 完整性：**{m['completeness_rate']:.1%}**（{m['units_translated']}/{m['units_translatable']} 个可译段）；"
                 f"受保护标记召回 **{m['protected_token_recall']:.1%}**；事实类硬告警段 **{m['fact_flagged_units']}**")
    sc = result.get("source_coverage") or {}
    if sc:
        recall = sc.get("char_recall")
        recall_s = f"{recall:.1%}" if isinstance(recall, (int, float)) else "—"
        lines.append(f"- 源文覆盖：逐字召回 **{recall_s}**；漏段块 **{sc.get('missing_blocks')}**；"
                     f"跨栏 **{sc.get('cross_column')}**；状态 **{sc.get('status')}**（parser C1/C2/C4）")
        if sc.get("low_recall_pages"):
            pages = ", ".join(f"p.{x['page']}({x['recall']:.1%})" for x in sc["low_recall_pages"])
            lines.append(f"- 源文低召回页（需回看原页，不单独判失败）：{pages}")
    rel = m.get("relations") or {}
    lines.append(f"- 关系核验：否定丢失 {rel.get('negation_missing', 0)}、否定增写 {rel.get('negation_extra', 0)}；"
                 f"only 丢失 {rel.get('only_missing', 0)}、增写 {rel.get('only_extra', 0)}；"
                 f"引用丢失 {rel.get('citation_missing', 0)}、增写 {rel.get('citation_extra', 0)}；"
                 f"因果/转折/条件/时序提示缺失 "
                 f"{rel.get('causal_missing', 0)}/{rel.get('contrast_missing', 0)}/"
                 f"{rel.get('condition_missing', 0)}/{rel.get('temporal_missing', 0)}")
    if m.get("term_extra_pairs"):
        lines.append(f"- 术语增写：{m.get('term_extra_units', 0)} 段出现锁表译名但原文未出现对应术语（需确认不是同义替换）。")
    lines.append(f"- 状态：**{status['status']}**；未确定标注 {m['unsure_markers']} 处；待人工确认 {len(result.get('checklist', []))} 条")
    ev = result.get("evidence") or {}
    if ev.get("has_issues"):
        parts = []
        if ev.get("figure_text_failures"):
            parts.append(f"图内文字空/缺 {len(ev['figure_text_failures'])} 段")
        if ev.get("formula_text_layer_partial"):
            parts.append(f"公式文字层 partial {len(ev['formula_text_layer_partial'])} 个")
        if ev.get("formula_text_layer_missing"):
            parts.append(f"公式无文字层 {len(ev['formula_text_layer_missing'])} 个")
        if ev.get("ocr_failed_pages"):
            parts.append(f"OCR 失败页 {len(ev['ocr_failed_pages'])}")
        if ev.get("ocr_low_conf_pages"):
            parts.append(f"OCR 低置信页 {len(ev['ocr_low_conf_pages'])}")
        if parts:
            lines.append("- 证据复核：" + "；".join(parts) + "（不改变 pass/fail，但必须回原页看图）。")
    if manifest.get("vision_pages"):
        lines.append(f"- 视觉兜底：页 {', '.join(str(p) for p in manifest['vision_pages'])} 的整页图在 `assets/pages/`；OCR 无法识别时请用多模态读图，不要把空白页当成原文。")
    if manifest.get("ocr_low_conf_pages"):
        lines.append(f"- OCR 低置信页：{', '.join(str(p) for p in manifest['ocr_low_conf_pages'])}（文字来自 OCR，需对照整页图复核）。")
    if manifest.get("figure_assets"):
        lines.append(f"- 图注裁图：{len(manifest['figure_assets'])} 处自动裁剪，仅用于核对版式；图内文字仍是原文证据。")
    gloss_units = [u for u in units if u.get("figure_text_gloss")]
    if gloss_units:
        lines.append(f"- 图内术语映射：{len(gloss_units)} 段有锁表命中；只是术语提示，不是完整图注翻译。")
    if manifest.get("equation_assets"):
        lines.append(f"- 公式裁图：{len(manifest['equation_assets'])} 处缺少 parser 图片，已按 bbox 自动裁图；符号以原图为准。")
    lines.append("")
    lines.append("> 约定：`原文` 逐字来自 PDF 文字层（已做空格/断词修复）；`译文` 为本次翻译；"
                 "`⟦UNSURE:…⟧` 表示译者无法确认、需人工复核；`译注` 说明译法依据。")
    lines.append("")

    attrs = []
    used_lines = []
    entry_stats = result["term_stats"]
    eq_ids = _equation_id_map(units)
    eq_units = [u for u in units if u.get("role") == "equation"]
    for e in glossary.get("entries", []):
        st = entry_stats.get(e["term_id"], {})
        used_lines.append(f"| {e['term_id']} | {e['src']} | {e['target']} | {e['policy']} | "
                          f"{st.get('required_tus', 0)} | {st.get('consistency', 0) if st.get('consistency') is not None else '—'} |")
    if used_lines:
        lines.append("## 术语表（锁定译名）")
        lines.append("")
        lines.append("| ID | 原文术语 | 锁定译名 | 策略 | 出现段数 | 一致率 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        lines.extend(used_lines)
        lines.append("")

    if len(eq_units) >= 3:
        lines.append("## 公式索引")
        lines.append("")
        for u in eq_units:
            eq = u.get("equation") or {}
            label = u.get("label") or ("Eq. " + str(eq.get("number")) if eq.get("number") else "公式")
            snippet = (eq.get("raw") or u.get("source") or "").replace("\n", " ")[:72]
            lines.append(f"- [{eq_ids[u['tu_id']]} · {label}](#{eq_ids[u['tu_id']]}) — p.{u['page']}，{snippet}")
        lines.append("")

    cur_section = None
    for u in units:
        if u["role"] in ("meta", "footnote", "figure_label"):
            continue
        if u["section"] != cur_section:
            cur_section = u["section"]
            lines.append(f"## {cur_section}")
            lines.append("")
        t = targets.get(u["tu_id"], {}) or {}
        tgt = (t.get("target") or "").strip()
        anchor = f"<a id=\"{u['tu_id']}\"></a>"
        eq_id = eq_ids.get(u["tu_id"], "")
        if eq_id:
            anchor += f"<a id=\"{eq_id}\"></a>"
        span = u.get("page_span") or [u["page"]]
        page_label = f"p.{span[0]}" if len(span) == 1 or span[0] == span[-1] else f"p.{span[0]}–{span[-1]}"
        meta = f"**{u['tu_id']}** · {page_label}"
        if eq_id:
            meta += f" · {eq_id}"
        if u.get("label"):
            meta += f" · {u['label']}"
        if u.get("block_id"):
            meta += f" · [{u['block_id']}]"
        if u.get("layout_fixup"):
            meta += " · 布局修复"
        if u.get("translatable") is False:
            meta += " · 保留不译"
        lines.append(anchor)
        lines.append(f"### {meta}")
        lines.append("")
        if u["role"] in ("equation", "equation_note"):
            eq = u.get("equation") or {}
            asset = eq.get("asset")
            lines.append("**公式原文（不译；符号、编号以原式和原图为准）**")
            lines.append("")
            if asset:
                lines.append(f"![{eq_id or u['tu_id']} 原式]({asset})")
                lines.append("")
            if u["role"] == "equation":
                if eq.get("text_layer"):
                    lines.append("**公式文字层（按字号还原上下标，仍以原图为准）**")
                    lines.append("")
                    lines.append("```latex")
                    lines.append(eq["text_layer"])
                    lines.append("```")
                    lines.append("")
                    if eq.get("text_layer_partial"):
                        lines.append(f"> 文字层与原文相似度 {eq.get('text_layer_similarity', 0):.0%}；"
                                     "仅用于看清上下标，缺失的末尾内容以原式/原图为准。")
                        lines.append("")
                lines.append(_math_block(u["source"]))
                lines.append("")
                lines.append("> 上式按 PDF 文字层保留；PDF 的上标/下标/根号可能被拉平，"
                             "渲染结果与原图不一致时以左侧/上方原图为准。")
            else:
                lines.append("```text")
                lines.append(u["source"])
                lines.append("```")
                lines.append("")
                lines.append("> 公式注释：PDF 文字层在此处被排版切碎，符号按原文保留，未强行重排；"
                             "请对照同页公式图复核。")
            lines.append("")
            if eq.get("number"):
                lines.append(f"> 原式编号：Eq. ({eq['number']})；编号未改写。")
                lines.append("")
            if t.get("notes"):
                lines.append(f"> 译注：{t['notes']}")
                lines.append("")
            continue
        if u["role"] == "table":
            cap = (u.get("table") or {}).get("caption", "")
            if cap and not (u.get("table") or {}).get("caption_unit"):
                lines.append(f"**表题（原文）**：{cap}")
                lines.append("")
            if tgt:
                lines.append(f"**表题（译文）**：{tgt}")
                lines.append("")
            lines.append(table_markdown(u, t))
            lines.append("")
            if t.get("notes"):
                lines.append(f"> 译注：{t['notes']}")
                lines.append("")
            continue
        if u["role"] == "figure":
            fig = u.get("figure") or {}
            if fig.get("asset"):
                lines.append(f"![{u.get('label') or u['tu_id']}]({fig['asset']})")
                lines.append("")
            lines.append(f"**图像**：`{fig.get('asset') or '未裁剪'}`（图内文字不做完整翻译；如需读图请用多模态复核）")
            text_line = _figure_text_line(u)
            if text_line:
                lines.append(text_line)
            else:
                lines.append("**图内文字**：未产出可用文字层，见 `boundary_note` 的失败页提示。")
            gloss_line = _figure_gloss_line(u)
            if gloss_line:
                lines.append("")
                lines.append(gloss_line)
            lines.append("")
            continue
        src = u["source"].replace("\n", "\n> ")
        if u.get("figure_asset"):
            lines.append(f"![{u.get('label') or u['tu_id']}]({u['figure_asset']})")
            lines.append("")
            lines.append("_图注旁的图体为按页面图形区域自动裁剪，仅用于核对版式；图内文字不做完整翻译。_")
            text_line = _figure_text_line(u)
            if text_line:
                lines.append("")
                lines.append(text_line)
                gloss_line = _figure_gloss_line(u)
                if gloss_line:
                    lines.append("")
                    lines.append(gloss_line)
            lines.append("")
        lines.append("**原文**")
        lines.append("")
        lines.append(f"> {src}")
        lines.append("")
        if u.get("caption_en"):
            lines.append(f"**原题注（英文，不译）**：{u['caption_en']}")
            lines.append("")
        lines.append("**译文**")
        lines.append("")
        if tgt:
            tg = tgt.replace("\n", "\n> ")
            lines.append(f"> {tg}")
        else:
            lines.append("> ⟦UNSURE: 该段未产出译文，需人工补译⟧")
        lines.append("")
        flags = [f for f in (result.get("flags_by_tu", {}).get(u["tu_id"]) or []) if f != "MISSING_TARGET"]
        extra = []
        if flags:
            extra.append("核验告警：" + "、".join(flags))
        if t.get("notes"):
            extra.append("译注：" + t["notes"])
        if extra:
            lines.append("`" + "；".join(extra) + "`")
            lines.append("")
    return "\n".join(lines)


def write_glossary_tsv(path: Path, glossary: dict, stats: dict) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["term_id", "src", "target", "policy", "occurrences", "required_tus", "ok_tus",
                    "consistency", "roles", "sections", "forbidden_hits", "first_tu", "note"])
        for e in glossary.get("entries", []):
            st = stats.get(e["term_id"], {})
            w.writerow([e["term_id"], e["src"], e["target"], e["policy"], st.get("occurrences", 0),
                        st.get("required_tus", 0), st.get("ok_tus", 0),
                        st.get("consistency", ""), "|".join(f"{k}:{v}" for k, v in (st.get("roles") or {}).items()),
                        "|".join(f"{k}:{v}" for k, v in (st.get("sections") or {}).items()),
                        st.get("forbidden_hits", 0), st.get("first_tu", ""), e.get("note", "")])


def write_report(path: Path, result: dict, manifest: dict, status: dict, glossary: dict) -> None:
    m = result["metrics"]
    lines = ["# 翻译核验报告", ""]
    lines.append(f"- 方向：{manifest.get('direction')}；范围：{manifest.get('boundary_note')}")
    lines.append(f"- 状态：**{status['status']}**（{'; '.join(status.get('reasons') or ['无阻断项'])}）")
    lines.append("")
    lines.append("## 指标")
    lines.append("")
    lines.append("| 指标 | 数值 | 口径 |")
    lines.append("| --- | --- | --- |")
    rows = [
        ("段落完整率", f"{m['completeness_rate']:.1%}（{m['units_translated']}/{m['units_translatable']}）",
         "可译段是否有非空译文；缺段/空段判失败"),
        ("源文覆盖", f"逐字召回 {m.get('source_coverage', {}).get('char_recall', '—')}；"
                    f"漏段块 {m.get('source_coverage', {}).get('missing_blocks', '—')}；"
                    f"跨栏 {m.get('source_coverage', {}).get('cross_column', '—')}",
         "parser C1 全文逐字召回、C2 原文块覆盖、C4 阅读顺序；漏块/跨栏判失败"),
        ("术语一致率", f"{m['term_consistency_rate']:.1%}（{m['term_ok_pairs']}/{m['term_required_pairs']}）",
         "源段出现术语时，译文是否使用锁定译名；按段落计"),
        ("术语禁用形命中", m["term_forbidden_hits"], "译文中出现术语表 forbidden 变体的次数"),
        ("术语增写段", m.get("term_extra_units", 0), "译文出现锁表译名但原文未出现对应术语；需确认不是同义替换"),
        ("受保护标记召回", f"{m['protected_token_recall']:.1%}（缺 {m['protected_tokens_missing']}/{m['protected_tokens']}）",
         "数字、引用、图/表/式编号、公式、URL 是否原样保留"),
        ("事实类硬告警段", m["fact_flagged_units"], "数字/引用/编号/公式/否定/限定/表头/标题编号任一项不符"),
        ("否定丢失段", m["relations"]["negation_missing"], "源文有否定但译文无否定词"),
        ("否定增写段", m["relations"]["negation_extra"], "源文无否定但译文出现否定词；需复核是否误加"),
        ("限定（仅/只）丢失段", m["relations"]["only_missing"], "源文 only/solely 但译文无限定词"),
        ("限定（仅/只）增写段", m["relations"]["only_extra"], "源文无限定但译文出现 only/仅/只"),
        ("引用标记缺失段", m["relations"]["citation_missing"], "方括号引用或作者-年份引用缺失"),
        ("引用标记增写段", m["relations"]["citation_extra"], "译文出现原文没有的引用标记"),
        ("图/表/式编号不符段", m["relations"]["ref_mismatch"], "类型或编号不一致"),
        ("数字缺失段", m["relations"]["number_missing"], "数字多重集不匹配"),
        ("因果提示缺失段", m["relations"]["causal_missing"], "源文有 because/therefore 等显式因果连接，译文没有对应提示；只作复核信号"),
        ("转折提示缺失段", m["relations"]["contrast_missing"], "源文有 although/however 等显式转折，译文没有对应提示；只作复核信号"),
        ("条件提示缺失段", m["relations"]["condition_missing"], "源文有 if/unless 等显式条件，译文没有对应提示；只作复核信号"),
        ("时序提示缺失段", m["relations"]["temporal_missing"], "源文有 before/after 等显式时序，译文没有对应提示；只作复核信号"),
        ("未译残留段", m["residue_units"], "译文中 ≥4 个连续拉丁词/≥3 个连续汉字未处理"),
        ("长度异常段", m["length_outlier_units"], "译/源长度比超出方向经验带"),
        ("未确定标注", m["unsure_markers"], "⟦UNSURE:…⟧ 数量；必须成对"),
    ]
    for a, b, c in rows:
        lines.append(f"| {a} | {b} | {c} |")
    lines.append("")
    sc = result.get("source_coverage") or {}
    if sc:
        lines.append("## 源文覆盖（parser QA）")
        lines.append("")
        lines.append(f"- schema：`{sc.get('schema')}`；parser overall：`{sc.get('parser_overall')}`；"
                     f"状态：**{sc.get('status')}**")
        lines.append(f"- 逐字召回：{sc.get('char_recall')}；缺失字符：{sc.get('missing_chars')}；"
                     f"漏段块：{sc.get('missing_blocks')}；跨栏：{sc.get('cross_column')}；"
                     f"同行冲突：{sc.get('row_conflicts')}；异常横跳：{sc.get('x_jumps')}")
        if sc.get("missing_block_ids"):
            lines.append(f"- 未覆盖块：{', '.join(sc['missing_block_ids'])}")
        if sc.get("low_recall_pages"):
            lines.append("- 低召回页：" + "；".join(
                f"p.{x['page']} {x['recall']:.1%}（缺 {x.get('missing_chars')} 字）"
                for x in sc["low_recall_pages"]))
        if sc.get("blocking"):
            lines.append(f"- 阻断：{'；'.join(sc['blocking'])}")
        lines.append(f"- 口径：{sc.get('note', '')}")
        lines.append("")
    ev = result.get("evidence") or {}
    if ev.get("has_issues"):
        lines.append("## 证据复核（不改变 pass/fail）")
        lines.append("")
        if ev.get("figure_text_failures"):
            for item in ev["figure_text_failures"]:
                lines.append(f"- 图内文字未产出：`{item.get('tu_id')}` p.{item.get('page')}（{item.get('reason')}）")
        if ev.get("formula_text_layer_partial"):
            lines.append(f"- 公式文字层 partial：{', '.join(ev['formula_text_layer_partial'])}；末尾可能缺字，以原图为准。")
        if ev.get("formula_text_layer_missing"):
            lines.append(f"- 公式无文字层：{', '.join(ev['formula_text_layer_missing'])}；只能看原图。")
        if ev.get("ocr_failed_pages"):
            lines.append(f"- OCR 失败页：{', '.join(str(p) for p in ev['ocr_failed_pages'])}")
        if ev.get("ocr_low_conf_pages"):
            lines.append(f"- OCR 低置信页：{', '.join(str(p) for p in ev['ocr_low_conf_pages'])}")
        lines.append("")
    lines.append("## 分角色")
    lines.append("")
    lines.append("| 角色 | 段数 | 硬告警段 | 术语命中/应有 |")
    lines.append("| --- | --- | --- | --- |")
    for role, d in sorted(m["by_role"].items()):
        lines.append(f"| {role} | {d['total']} | {d['hard']} | {d['term_ok']}/{d['term_req']} |")
    lines.append("")
    lines.append("## 术语审计（仅列有出现或异常的条目）")
    lines.append("")
    lines.append("| ID | 原文 | 译名 | 出现次数 | 应有段 | 命中段 | 一致率 | 禁用形命中 | 角色分布 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for e in glossary.get("entries", []):
        st = result["term_stats"].get(e["term_id"], {})
        if not st.get("occurrences") and not st.get("forbidden_hits"):
            continue
        lines.append(f"| {e['term_id']} | {e['src']} | {e['target']} | {st.get('occurrences', 0)} | "
                     f"{st.get('required_tus', 0)} | {st.get('ok_tus', 0)} | "
                     f"{st.get('consistency', 0) if st.get('consistency') is not None else '—'} | "
                     f"{st.get('forbidden_hits', 0)} | "
                     f"{', '.join(f'{k}:{v}' for k, v in (st.get('roles') or {}).items())} |")
    lines.append("")
    lines.append("## 待人工确认清单（按严重度排序，最多 30 条）")
    lines.append("")
    if not result.get("checklist"):
        lines.append("无。")
    for item in result.get("checklist", [])[:30]:
        codes = "、".join(item["hard"] or item["soft"] or ["长度/残留抽查"])
        anchor = f"[{item['source_anchor']}]" if item.get("source_anchor") else "见 alignment.jsonl"
        lines.append(f"- **{item['tu_id']}** p.{item['page']} · {item['section']}：`{codes}`；"
                     f"定位 {anchor}；原文：{item['source'][:90]}")
    lines.append("")
    lines.append("## 未纳入范围")
    lines.append("")
    lines.append(manifest.get("boundary_note", ""))
    path.write_text("\n".join(lines), encoding="utf-8")
