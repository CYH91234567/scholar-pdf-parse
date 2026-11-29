#!/usr/bin/env python3
"""Deterministic self-test for the scholar-paper-translate verifier.

Run from the skill directory:
    python scripts/selftest.py

The test injects known-good and known-bad paragraph pairs directly into
stlib.checks.check_units, so it does not need a PDF or an LLM call.  It covers
the failure modes that matter for the fixed research cases: missing paragraph,
lost number, lost negation, forbidden term, changed equation, and a zh-en
glossary target that must match case-insensitively.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from stlib import checks as C  # noqa: E402
from stlib import extract as X  # noqa: E402
from stlib import glossary as G  # noqa: E402
from stlib import render as R  # noqa: E402
from stlib import util as U  # noqa: E402


def unit(tu_id: str, source: str, role: str = "paragraph", translatable: bool = True) -> dict:
    return {
        "tu_id": tu_id,
        "source": source,
        "role": role,
        "page": 1,
        "bbox": [0, 0, 100, 20],
        "column": 0,
        "section": "TEST",
        "section_id": "SEC1",
        "label": "",
        "block_id": "S001",
        "confidence": "high",
        "translatable": translatable,
        "source_flags": [],
        "parent_id": tu_id,
        "char_span": [0, len(source)],
        "source_sha1": "test",
        "src_words": len(source),
    }


def gloss(entries: list[dict]) -> dict:
    return {"schema": "scholar-paper-translate/glossary@1", "entries": entries}


def one(units: list[dict], targets: list[dict], glossary: dict, direction: str) -> dict:
    tmap = {t["tu_id"]: t for t in targets}
    return C.check_units(units, tmap, glossary, direction)


CASES = []


def case(name: str):
    def deco(fn):
        CASES.append((name, fn))
        return fn
    return deco


@case("ok_en_zh")
def _():
    u = unit("P001", "Attention is all you need. The model uses 8 attention heads.")
    g = gloss([{"term_id": "T1", "src": "attention", "target": "注意力", "policy": "translate", "forbidden": ["关注度"]}])
    r = one([u], [{"tu_id": "P001", "target": "注意力就是你所需要的一切。该模型使用 8 个注意力头。"}], g, "en-zh")
    assert not r["records"][0]["flags"], r["records"][0]["flags"]
    assert r["metrics"]["term_consistency_rate"] == 1.0
    assert r["metrics"]["protected_token_recall"] == 1.0


@case("ok_zh_en_case_insensitive")
def _():
    u = unit("P001", "机器人化复合材料自动铺层技术综述")
    g = gloss([
        {"term_id": "C001", "src": "复合材料", "target": "composite material", "policy": "translate", "forbidden": ["compound material"]},
        {"term_id": "C002", "src": "自动铺层", "target": "automated layup", "policy": "translate", "forbidden": ["automatic layering"]},
        {"term_id": "C046", "src": "综述", "target": "review", "policy": "translate", "forbidden": ["summary"]},
    ])
    r = one([u], [{"tu_id": "P001", "target": "Robotic Automated Layup Technology for Composite Materials: A Review"}], g, "zh-en")
    assert not r["records"][0]["flags"], r["records"][0]["flags"]
    assert r["metrics"]["term_ok_pairs"] == 3, r["metrics"]


@case("missing_target")
def _():
    u = unit("P001", "We use 15% of the tokens.")
    r = one([u], [], gloss([]), "en-zh")
    assert "MISSING_TARGET" in r["records"][0]["flags"]


@case("lost_number")
def _():
    u = unit("P001", "We use 15% of the tokens.")
    r = one([u], [{"tu_id": "P001", "target": "我们使用这些词元。"}], gloss([]), "en-zh")
    assert "NUMBER_MISSING" in r["records"][0]["flags"]


@case("lost_negation")
def _():
    u = unit("P001", "The model does not use recurrence.")
    r = one([u], [{"tu_id": "P001", "target": "该模型使用循环结构。"}], gloss([]), "en-zh")
    assert "NEGATION_MISSING" in r["records"][0]["flags"]


@case("forbidden_term")
def _():
    u = unit("P001", "The Transformer uses attention.")
    g = gloss([{"term_id": "T1", "src": "Transformer", "target": "Transformer", "policy": "keep", "forbidden": ["变换器"]}])
    r = one([u], [{"tu_id": "P001", "target": "变换器使用注意力。"}], g, "en-zh")
    assert "TERM_FORBIDDEN" in r["records"][0]["flags"]


@case("equation_changed")
def _():
    u = unit("P001", "E = mc^2 (1)", role="equation", translatable=False)
    r = one([u], [{"tu_id": "P001", "target": "E = mc^3 (1)"}], gloss([]), "en-zh")
    assert "EQ_MISMATCH" in r["records"][0]["flags"]


@case("equation_anchor_and_source_map")
def _():
    u = unit("P001", "E = mc^2 (1)", role="equation", translatable=False)
    u["equation"] = {"latex": "E = mc^2", "number": "1", "number_status": "attached",
                     "asset": "assets/equations/E001.png"}
    t = {"tu_id": "P001", "target": "E = mc^2 (1)", "notes": "公式原样保留"}
    r = one([u], [t], gloss([]), "en-zh")
    eq_ids = R._equation_id_map([u])
    md = R.render_bilingual(Path("."), [u], {"P001": t},
                           {**r, "flags_by_tu": result_flags(r)}, gloss([]),
                           {"doc": {"title": "Test"}, "source_pdf": "test.pdf", "pages": 1,
                            "direction": "en-zh", "boundary_note": "test"},
                           {"status": "pass", "reasons": []})
    assert '<a id="E001"></a>' in md
    assert "$$" in md and "E = mc^2" in md
    assert "```latex" not in md
    sm = R.build_source_map([u], {"P001": t}, {**r, "flags_by_tu": result_flags(r)},
                            gloss([]), {"doc": {"title": "Test"}, "source_pdf": "test.pdf",
                                        "pages": 1, "direction": "en-zh", "boundary_note": "test"}, eq_ids)
    assert sm["blocks"][0]["id"] == "E001"
    assert sm["equations"][0]["image_path"] == "assets/equations/E001.png"
    u["equation"].update({"text_layer": "E = mc^{2}", "text_layer_similarity": 0.9,
                          "text_layer_partial": False})
    sm2 = R.build_source_map([u], {"P001": t}, {**r, "flags_by_tu": result_flags(r)},
                             gloss([]), {"doc": {"title": "Test"}, "source_pdf": "test.pdf",
                                          "pages": 1, "direction": "en-zh", "boundary_note": "test"}, eq_ids)
    assert sm2["equations"][0]["text_layer"] == "E = mc^{2}", sm2["equations"][0]
    assert sm2["equations"][0]["text_layer_partial"] is False, sm2["equations"][0]


@case("source_map_has_page_index")
def _():
    u1 = unit("P001", "First.")
    u2 = unit("P002", "Second.")
    t = {x["tu_id"]: {"tu_id": x["tu_id"], "target": "译"} for x in (u1, u2)}
    r = one([u1, u2], list(t.values()), gloss([]), "en-zh")
    sm = R.build_source_map([u1, u2], t, {**r, "flags_by_tu": result_flags(r)},
                            gloss([]), {"doc": {"title": "Test"}, "source_pdf": "test.pdf",
                                        "pages": 1, "direction": "en-zh", "boundary_note": "test"}, {})
    assert sm["pages"][0]["page"] == 1
    assert sm["pages"][0]["block_ids"] == ["P001", "P002"]


@case("zh_table_row_and_caption_fragment")
def _():
    cap = unit("P004", "表 2 不同拾取原理的优劣对比Table 2 Comparison of the advantages and", "caption")
    body = unit("P005", "disadvantages of different pick-up principles流产生力, 颗粒填充物填充在缓冲垫内.", "paragraph")
    table = unit("P007", "", "table")
    row_tail = unit("P008", "真空吸取无高中亚琛工业大学的 Kordi 等[29] 是较早开展机械臂铺片操作的科研团队.", "paragraph")
    st = {"tables": [{"page": 1, "cells": [
        {"row": 0, "col": 0, "text": "真空吸取"}, {"row": 0, "col": 1, "text": "无"},
        {"row": 0, "col": 2, "text": "高"}, {"row": 0, "col": 3, "text": "中"},
        {"row": 0, "col": 4, "text": "中"},
    ]}]}
    units = X.repair_table_fragments([cap, body, table, row_tail], st)
    units = X.split_bilingual_captions(units)
    assert units[0]["source"] == "表 2 不同拾取原理的优劣对比", units[0]["source"]
    assert units[0]["caption_en"].startswith("Table 2 Comparison"), units[0]["caption_en"]
    assert units[1]["source"].startswith("流产生力"), units[1]["source"]
    assert units[3]["source"].startswith("亚琛工业大学"), units[3]["source"]
    assert units[1]["layout_fixup"] and units[3]["layout_fixup"]


@case("bilingual_caption_tail")
def _():
    caption = unit("P004", "表 2 不同拾取原理的优劣对比Table 2 Comparison of the advantages and",
                   role="caption")
    tail = unit("P005", "disadvantages of different pick-up principles")
    tail["bbox"] = [81, 303, 255, 313]
    caption["bbox"] = [79, 279, 258, 301]
    caption["page"] = tail["page"] = 5
    merged = X.merge_continuations([caption, tail])
    merged = X.split_bilingual_captions(merged)
    assert len(merged) == 1, merged
    assert merged[0]["source"] == "表 2 不同拾取原理的优劣对比", merged[0]["source"]
    assert "disadvantages of different pick-up principles" in merged[0]["caption_en"], merged[0]


@case("bilingual_caption_block")
def _():
    zh = unit("P019", "图 3 拾取末端设计举例", role="caption")
    en = unit("P020", "Fig. 3 Examples of pick-up end effector", role="caption")
    zh["page"] = en["page"] = 6
    zh["bbox"] = [92, 300, 252, 312]
    en["bbox"] = [92, 316, 252, 328]
    units = X.merge_bilingual_caption_blocks([zh, en])
    assert len(units) == 1, units
    assert units[0]["source"].startswith("图 3"), units[0]["source"]
    assert units[0]["caption_en"].startswith("Fig. 3"), units[0]["caption_en"]


@case("orphan_column_fragment")
def _():
    host = unit("P010", "底架和缓冲垫组成一个柔软的可变形部分, 真空连接器在内部连通气")
    orphan = unit("P005", "流产生力, 颗粒填充物填充在缓冲垫内.")
    orphan["section"] = host["section"]
    orphan["bbox"] = [308, 72, 539, 312]
    host["bbox"] = [52, 292, 539, 744]
    units = X.merge_orphan_continuations([orphan, host])
    assert len(units) == 1, units
    assert "连通气流产生力" in units[0]["source"], units[0]["source"]


@case("section_number_is_not_measurement")
def _():
    secs = {"#": {"title": "±1"}, "###铺放末端设计": {"title": "2.1.2 铺放末端设计"}}
    measurement = unit("P001", "64 mm", role="paragraph")
    measurement["lines"] = [{"text": "64 mm", "bbox": [0, 0, 30, 8], "size": 8.0}]
    assert not X.is_heading("64 mm", measurement, 10.0, secs)
    assert X.match_section("64 mm", secs) is None
    assert X.is_heading("2.1.2 铺放末端设计", measurement, 10.0, secs)


@case("section_selector_keeps_hyphenated_title")
def _():
    title = "3.2.1 Scaled Dot-Product Attention"
    u = unit("P001", "Attention(Q, K, V).", role="paragraph")
    u["section"] = title
    st = {"sections": [{"title": title, "id": "SEC1"}]}
    selected = X.select_units([u], title, "", st)
    assert len(selected) == 1, selected
    assert selected[0]["section"] == title


@case("section_selector_dotted_range")
def _():
    a = unit("P001", "A.", role="paragraph")
    b = unit("P002", "B.", role="paragraph")
    c = unit("P003", "C.", role="paragraph")
    d = unit("P004", "D.", role="paragraph")
    a["section"], b["section"], c["section"], d["section"] = (
        "2.1.2 Picking", "2.1.3 Gripping", "2.2 Layup", "2.1.3.1 Detail")
    st = {"sections": [{"title": x, "id": "SEC%d" % i}
                       for i, x in enumerate([a["section"], b["section"], c["section"], d["section"]], 1)]}
    selected = X.select_units([a, b, c, d], "2.1.2-2.1.3", "", st)
    assert {x["tu_id"] for x in selected} == {"P001", "P002", "P004"}, selected


@case("scanned_page_uses_ocr_blocks")
def _():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        pdf = root / "blank.pdf"
        doc = pymupdf.open()
        doc.new_page(width=612, height=792)
        doc.save(pdf)
        doc.close()

        parse = root / "parse"
        parse.mkdir()
        (parse / "structure.json").write_text(json.dumps({
            "pages": [{"page": 1, "width": 612, "height": 792, "chars": 0,
                       "scanned": True, "garbled": False, "columns": 1}],
            "sections": [{"id": "SEC1", "title": "Abstract", "page": 1, "level": 1}],
            "doc": {"title": "Scanned test"},
        }), encoding="utf-8")
        rows = [
            {"id": "S001", "page": 1, "bbox": [72, 80, 180, 94], "kind": "heading",
             "text": "Abstract", "source": "ocr", "method": "ocr", "confidence": "medium"},
            {"id": "S002", "page": 1, "bbox": [72, 100, 540, 160], "kind": "abstract",
             "text": "We test the OCR fallback. It must not disappear.",
             "source": "ocr", "method": "ocr", "confidence": "medium"},
        ]
        (parse / "blocks.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        units, manifest = X.extract(str(pdf), str(parse), "en-zh", "abstract", "",
                                    220, 420, False, False)
        assert len(units) == 2, units
        assert units[1]["source"].startswith("We test the OCR fallback"), units[1]["source"]
        assert "OCR_SOURCE" in units[1]["source_flags"], units[1]["source_flags"]
        assert manifest["ocr_pages"] == [1], manifest


@case("scanned_page_ocr_failure_is_explicit")
def _():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        pdf = root / "blank.pdf"
        doc = pymupdf.open()
        doc.new_page(width=612, height=792)
        doc.save(pdf)
        doc.close()

        parse = root / "parse"
        parse.mkdir()
        (parse / "structure.json").write_text(json.dumps({
            "pages": [{"page": 1, "width": 612, "height": 792, "chars": 0,
                       "scanned": True, "garbled": False, "columns": 1,
                       "ocr": {"engine": "test", "failed": True}}],
            "sections": [{"id": "SEC1", "title": "Abstract", "page": 1, "level": 1}],
            "doc": {"title": "Scanned failure"},
        }), encoding="utf-8")
        (parse / "blocks.jsonl").write_text("", encoding="utf-8")
        units, manifest = X.extract(str(pdf), str(parse), "en-zh", "abstract", "",
                                    220, 420, False, False)
        assert units == [], units
        assert manifest["ocr_failed_pages"] == [1], manifest
        assert "OCR 失败页" in manifest["boundary_note"], manifest["boundary_note"]


@case("figure_text_ocr_attached_without_translation")
def _():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        asset = root / "assets" / "figures" / "F001.png"
        asset.parent.mkdir(parents=True)
        asset.write_bytes(b"placeholder")
        fig = unit("P001", "", role="figure")
        fig["page"] = 1
        fig["translatable"] = False
        fig["figure"] = {"asset": "assets/figures/F001.png"}
        old = X._figure_ocr
        X._figure_ocr = lambda _p: ("Linear | Softmax", 0.9, ["FIGURE_TEXT_OCR"])
        try:
            pages, failures = X.enrich_figure_text([fig], root)
        finally:
            X._figure_ocr = old
        assert pages == [1] and failures == [], (pages, failures)
        assert fig["figure_text"] == "Linear | Softmax", fig
        assert fig.get("figure_text_status") == "ocr", fig
        assert fig.get("translatable") is False, fig
        assert "FIGURE_TEXT_OCR" in fig["source_flags"], fig["source_flags"]


@case("figure_vector_text_preferred_over_ocr")
def _():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        pdf = root / "vector.pdf"
        doc = pymupdf.open()
        page = doc.new_page(width=300, height=200)
        page.insert_text((72, 70), "Softmax", fontsize=10)
        page.insert_text((72, 100), "Linear", fontsize=10)
        doc.save(pdf)
        fig = unit("P001", "", role="figure")
        fig["page"] = 1
        fig["bbox"] = [60, 50, 200, 120]
        fig["translatable"] = False
        fig["figure"] = {"asset": "assets/figures/F001.png"}
        old = X._figure_ocr
        X._figure_ocr = lambda _p: (_ for _ in ()).throw(AssertionError("OCR should not run for vector text"))
        try:
            pages, failures = X.enrich_figure_text([fig], root, doc)
        finally:
            X._figure_ocr = old
            doc.close()
        assert pages == [1] and failures == [], (pages, failures)
        assert "Softmax" in fig["figure_text"] and "Linear" in fig["figure_text"], fig
        assert fig["figure_text_source"] == "pdf_text", fig
        assert fig.get("figure_text_status") == "pdf_text", fig
        assert "FIGURE_TEXT_VECTOR" in fig["source_flags"], fig["source_flags"]


@case("figure_text_glossary_gloss_is_partial")
def _():
    fig = unit("P001", "", role="figure")
    fig["page"] = 5
    fig["translatable"] = False
    fig["figure_text"] = "Input [CLS] my dog is cute | Token Embeddings E[CLS]"
    glossary = {"entries": [
        {"term_id": "T001", "src": "dog", "target": "狗", "policy": "translate"},
        {"term_id": "T002", "src": "token embeddings", "target": "词元嵌入", "policy": "translate"},
        {"term_id": "T003", "src": "Input", "target": "输入", "policy": "keep"},
    ]}
    recs = G.gloss_figure_text([fig], glossary, "en")
    assert fig["figure_text"] == "Input [CLS] my dog is cute | Token Embeddings E[CLS]", fig
    assert "狗" in fig["figure_text_gloss"], fig
    assert "词元嵌入" in fig["figure_text_gloss"], fig
    assert "cute" in fig["figure_text_gloss"], fig
    assert "输入" not in fig["figure_text_gloss"], fig
    assert fig["figure_text_gloss_terms"] == ["T001", "T002"], fig
    assert fig["figure_text_gloss_status"] == "term_map", fig
    assert recs and recs[0]["tu_id"] == "P001", recs


@case("figure_text_glossary_does_not_split_chinese_compound")
def _():
    fig = unit("P011", "", role="figure")
    fig["translatable"] = False
    fig["figure_text"] = "双曲率加强筋 | 悬垂"
    glossary = {"entries": [
        {"term_id": "T001", "src": "曲率", "target": "curvature", "policy": "translate"},
        {"term_id": "T002", "src": "悬垂", "target": "draping", "policy": "translate"},
    ]}
    G.gloss_figure_text([fig], glossary, "zh")
    assert "双曲率加强筋" in fig["figure_text_gloss"], fig
    assert "双curvature" not in fig["figure_text_gloss"], fig
    assert "draping" in fig["figure_text_gloss"], fig


@case("evidence_review_surfaces_empty_figure_and_partial_formula")
def _():
    fig = unit("P010", "", role="figure", translatable=False)
    fig["page"] = 7
    fig["figure_text"] = ""
    fig["figure_text_status"] = "empty"
    eq = unit("P030", "QK^{T}", role="equation", translatable=False)
    eq["equation"] = {"text_layer": "QK^{T}", "text_layer_partial": True, "text_layer_similarity": 0.8}
    ev = C.evidence_review([fig, eq], {"ocr_low_conf_pages": [7], "ocr_failed_pages": []})
    assert ev["has_issues"] is True, ev
    assert ev["figure_text_failures"][0]["tu_id"] == "P010", ev
    assert ev["formula_text_layer_partial"] == ["P030"], ev
    assert ev["ocr_low_conf_pages"] == [7], ev



@case("formula_script_detects_superscript_and_subscript")
def _():
    sup = {"text": "2", "size": 7.0, "origin": (132, 96)}
    sub = {"text": "k", "size": 7.0, "origin": (132, 104)}
    normal = {"text": "E = mc", "size": 10.0, "origin": (72, 100)}
    assert X._formula_script(sup, 10.0, 100.0) == "sup", sup
    assert X._formula_script(sub, 10.0, 100.0) == "sub", sub
    assert X._formula_script(normal, 10.0, 100.0) is None, normal


@case("figure_text_does_not_leak_to_body_units")
def _():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        pdf = root / "mixed.pdf"
        doc = pymupdf.open()
        page = doc.new_page(width=300, height=200)
        page.insert_text((72, 70), "Body paragraph text", fontsize=10)
        page.insert_text((72, 120), "Softmax", fontsize=10)
        doc.save(pdf)
        para = unit("P001", "Body paragraph text")
        para["bbox"] = [60, 50, 250, 85]
        fig = unit("P002", "", role="figure")
        fig["page"] = 1
        fig["bbox"] = [60, 100, 200, 140]
        fig["translatable"] = False
        fig["figure"] = {"asset": "assets/figures/F001.png"}
        old = X._figure_ocr
        X._figure_ocr = lambda _p: (_ for _ in ()).throw(AssertionError("OCR should not run"))
        try:
            pages, failures = X.enrich_figure_text([para, fig], root, doc)
        finally:
            X._figure_ocr = old
            doc.close()
        assert pages == [1] and failures == [], (pages, failures)
        assert "figure_text" not in para, para
        assert "Softmax" in fig["figure_text"], fig


@case("scanned_low_confidence_page_gets_preview")
def _():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        pdf = root / "blank.pdf"
        doc = pymupdf.open()
        doc.new_page(width=612, height=792)
        doc.save(pdf)
        doc.close()
        parse = root / "parse"
        parse.mkdir()
        (parse / "structure.json").write_text(json.dumps({
            "pages": [{"page": 1, "width": 612, "height": 792, "chars": 0,
                       "scanned": True, "garbled": False, "columns": 1,
                       "ocr": {"engine": "test", "failed": False, "lines": 2, "mean_score": 0.42}}],
            "sections": [{"id": "SEC1", "title": "Abstract", "page": 1, "level": 1}],
            "doc": {"title": "Scanned low confidence"},
        }), encoding="utf-8")
        rows = [
            {"id": "S001", "page": 1, "bbox": [72, 80, 180, 94], "kind": "heading",
             "text": "Abstract", "source": "ocr", "method": "ocr", "confidence": "medium"},
            {"id": "S002", "page": 1, "bbox": [72, 100, 540, 160], "kind": "abstract",
             "text": "Low confidence OCR still needs a page image.",
             "source": "ocr", "method": "ocr", "confidence": "medium"},
        ]
        (parse / "blocks.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        units, manifest = X.extract(str(pdf), str(parse), "en-zh", "abstract", "",
                                    220, 420, False, False)
        assert len(units) == 2, units
        assert manifest["vision_pages"] == [1], manifest
        assert manifest["ocr_low_conf_pages"] == [1], manifest
        assert "OCR 低置信页" in manifest["boundary_note"], manifest["boundary_note"]
        assert manifest["vision_assets"] and (parse / manifest["vision_assets"][0]["asset"]).exists(), manifest


@case("figure_caption_gets_asset_fallback")
def _():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        pdf = root / "blank.pdf"
        doc = pymupdf.open()
        doc.new_page(width=612, height=792)
        doc.save(pdf)
        doc.close()
        parse = root / "parse"
        parse.mkdir()
        (parse / "structure.json").write_text(json.dumps({
            "pages": [{"page": 1, "width": 612, "height": 792, "chars": 0,
                       "scanned": False, "garbled": False, "columns": 1}],
            "sections": [{"id": "SEC1", "title": "Abstract", "page": 1, "level": 1}],
            "doc": {"title": "Figure fallback"},
        }), encoding="utf-8")
        rows = [
            {"id": "S001", "page": 1, "bbox": [72, 80, 180, 94], "kind": "heading",
             "text": "Abstract", "source": "text_layer", "method": "text", "confidence": "high"},
            {"id": "S002", "page": 1, "bbox": [72, 110, 540, 150], "kind": "paragraph",
             "text": "This is an abstract for the figure fallback test.",
             "source": "text_layer", "method": "text", "confidence": "high"},
            {"id": "S003", "page": 1, "bbox": [72, 200, 540, 216], "kind": "paragraph",
             "text": "Figure 1: A test figure caption.",
             "source": "text_layer", "method": "text", "confidence": "high"},
        ]
        (parse / "blocks.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        units, manifest = X.extract(str(pdf), str(parse), "en-zh", "", "",
                                    220, 420, False, False)
        cap = [u for u in units if u.get("role") == "caption" and u.get("figure_asset")]
        assert cap, units
        assert (parse / cap[0]["figure_asset"]).exists(), cap[0]["figure_asset"]
        assert manifest["figure_assets"], manifest


@case("figure_caption_skips_existing_parser_figure")
def _():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        pdf = root / "blank.pdf"
        doc = pymupdf.open()
        doc.new_page(width=612, height=792)
        doc.save(pdf)
        doc.close()
        parse = root / "parse"
        parse.mkdir()
        (parse / "structure.json").write_text(json.dumps({
            "pages": [{"page": 1, "width": 612, "height": 792, "chars": 0,
                       "scanned": False, "garbled": False, "columns": 1}],
            "sections": [{"id": "SEC1", "title": "Abstract", "page": 1, "level": 1}],
            "doc": {"title": "Figure dedup"},
            "figures": [{"id": "F001", "page": 1, "bbox": [200, 200, 400, 300]}],
        }), encoding="utf-8")
        rows = [
            {"id": "S001", "page": 1, "bbox": [72, 80, 180, 94], "kind": "heading",
             "text": "Abstract", "source": "text_layer", "method": "text", "confidence": "high"},
            {"id": "S002", "page": 1, "bbox": [200, 310, 440, 328], "kind": "caption",
             "text": "Figure 1: Existing parser figure caption.",
             "source": "text_layer", "method": "text", "confidence": "high"},
        ]
        (parse / "blocks.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        units, manifest = X.extract(str(pdf), str(parse), "en-zh", "", "",
                                    220, 420, False, False)
        cap = [u for u in units if u.get("role") == "caption"]
        assert cap, units
        assert not cap[0].get("figure_asset"), cap[0]
        assert manifest["figure_assets"] == [], manifest


@case("equation_without_asset_gets_crop")
def _():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        pdf = root / "blank.pdf"
        doc = pymupdf.open()
        doc.new_page(width=612, height=792)
        doc.save(pdf)
        doc.close()
        parse = root / "parse"
        parse.mkdir()
        (parse / "structure.json").write_text(json.dumps({
            "pages": [{"page": 1, "width": 612, "height": 792, "chars": 0,
                       "scanned": False, "garbled": False, "columns": 1}],
            "sections": [{"id": "SEC1", "title": "Abstract", "page": 1, "level": 1}],
            "doc": {"title": "Equation fallback"},
            "equations": [{"id": "E001", "page": 1, "bbox": [200, 300, 400, 330],
                            "latex": "x = y", "raw": "x = y", "number": "1",
                            "number_status": "attached", "confidence": "high"}],
        }), encoding="utf-8")
        (parse / "blocks.jsonl").write_text(json.dumps({
            "id": "B1", "page": 1, "bbox": [72, 80, 540, 100], "text": "Abstract",
            "kind": "para", "source": "text_layer", "method": "text", "confidence": "high",
        }), encoding="utf-8")
        units, manifest = X.extract(str(pdf), str(parse), "en-zh", "", "",
                                    220, 420, False, False)
        eq = [u for u in units if u.get("role") == "equation"]
        assert eq and (eq[0].get("equation") or {}).get("asset"), units
        assert (parse / eq[0]["equation"]["asset"]).exists(), eq[0]["equation"]
        assert manifest["equation_assets"], manifest


@case("decimal_number_is_not_split_into_fragments")
def _():
    assert U.protected_tokens("28.4 BLEU and 3.5 days", "en")["numbers"] == ["28.4", "3.5"]
    assert U.protected_tokens("二十八点四，三点五天", "zh")["numbers"] == []


@case("negation_added_to_positive_source_is_surfaced")
def _():
    u = unit("P001", "The model uses recurrence.")
    r = one([u], [{"tu_id": "P001", "target": "该模型不使用循环。"}], gloss([]), "en-zh")
    rec = r["records"][0]
    assert "NEGATION_EXTRA" in rec["flags"], rec["flags"]
    assert r["metrics"]["relations"]["negation_extra"] == 1, r["metrics"]["relations"]


@case("explicit_causal_cue_loss_is_reviewable")
def _():
    u = unit("P001", "Because the model is fast, it scales.")
    r = one([u], [{"tu_id": "P001", "target": "该模型很快，它可扩展。"}], gloss([]), "en-zh")
    rec = r["records"][0]
    assert "CAUSAL_MISSING" in rec["flags"], rec["flags"]
    assert r["metrics"]["relations"]["causal_missing"] == 1, r["metrics"]["relations"]
    cl = C.human_checklist([u], r)
    assert any("CAUSAL_MISSING" in (x["soft"] or []) for x in cl), cl


@case("term_used_without_source_term_is_surfaced")
def _():
    u = unit("P001", "The model uses attention.")
    g = gloss([{"term_id": "T1", "src": "recurrence", "target": "循环", "policy": "translate"}])
    r = one([u], [{"tu_id": "P001", "target": "该模型使用循环。"}], g, "en-zh")
    rec = r["records"][0]
    assert "TERM_EXTRA" in rec["flags"], rec["flags"]
    assert r["metrics"]["term_extra_units"] == 1, r["metrics"]


@case("source_coverage_missing_block_blocks_pass")
def _():
    u = unit("P001", "We use 15% of the tokens.")
    qa = {
        "overall": "pass",
        "checks": [
            {"id": "C1", "status": "pass", "detail": {"overall": 0.99, "missing": 1, "per_page": []}},
            {"id": "C2", "status": "pass", "detail": {"missing": [{"id": "S009", "page": 1}]}},
            {"id": "C4", "status": "pass", "detail": {"cross_column": [], "row_conflicts": [], "x_jumps": []}},
        ],
    }
    sc = C.source_coverage([u], {}, qa)
    assert sc["status"] == "fail", sc
    assert sc["missing_blocks"] == 1, sc
    r = one([u], [{"tu_id": "P001", "target": "我们使用 15% 的词元。"}], gloss([]), "en-zh")
    r["metrics"]["source_coverage"] = sc
    status, reasons = C.status_of(r["metrics"])
    assert status == "fail", (status, reasons)
    assert any("源文覆盖" in x for x in reasons), reasons


def result_flags(result: dict) -> dict:
    return {r["tu_id"]: r["flags"] for r in result["records"] if r.get("role")}


def main() -> int:
    passed, failed = 0, []
    for name, fn in CASES:
        try:
            fn()
            passed += 1
            print(f"PASS  {name}")
        except Exception as exc:  # noqa: BLE001 - report every failure, do not abort the suite
            failed.append((name, repr(exc)))
            print(f"FAIL  {name}: {exc!r}")
    print(f"\n{passed}/{len(CASES)} cases passed")
    if failed:
        print("Failures:")
        for name, msg in failed:
            print(f"- {name}: {msg}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
