#!/usr/bin/env python3
"""Harbor / 案例运行入口：读 case.json，解析材料 PDF，写出 result.json。

约定（与题目 runtime contract 对齐）：
    输入  /input/case.json（+ task.md，可缺）；材料 PDF 在 /input 下
    工作  /app/work      （解析中间产物、日志）
    输出  /app/output    （result.json + artifacts/ + run.log）

用法：
    python scripts/run_case.py                       # 默认 /input /app/work /app/output
    python scripts/run_case.py --case case.json --in . --work work --out out
    python scripts/run_case.py --pdf paper.pdf --work work --out out --case-id demo

退出码：0 success｜2 partial（能交付但有 warn/低置信）｜3 unsupported（无材料/加密/空文档）｜4 failed

设计原则：
1. case.json 的字段名不假设固定，按同义词表匹配；匹配不到就如实写进 unmapped_contract_fields。
2. 只在材料里取事实，取不到就给 null + 原因，不编造；每个结论都带 block 锚点（页码+bbox）。
3. 需要阅读理解才能填的字段（结论/答案/分析）标 pending_agent_fields，交回给调用它的 Agent，
   由 Agent 用 scripts/query.py 取证据后填写——不预置答案。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from sparse import retrieve  # noqa: E402

SCHEMA = "scholar-pdf-parse/result/v1"

CASE_ID_KEYS = ("case_id", "caseid", "id", "case", "name", "slug", "task_id", "uid")
TASK_KEYS = ("task", "instruction", "instructions", "prompt", "description", "statement",
             "requirement", "requirements", "question", "questions", "ask", "goal", "objective")
QUESTION_KEYS = ("questions", "qa", "asks", "query", "queries")
MATERIAL_KEYS = ("materials", "files", "inputs", "attachments", "documents", "resources",
                 "pdfs", "pdf", "paper", "papers", "source", "sources")
CONTRACT_KEYS = ("output_contract", "outputcontract", "expected_fields", "expected_outputs",
                 "contract", "result_schema", "schema", "fields", "required_fields")

CANON = {
    "title": "title", "paper_title": "title", "document_title": "title", "name_of_paper": "title",
    "authors": "authors", "author": "authors", "author_names": "authors",
    "affiliations": "affiliations", "affiliation": "affiliations", "organizations": "affiliations",
    "abstract": "abstract", "summary": "abstract",
    "keywords": "keywords", "key_words": "keywords", "index_terms": "keywords",
    "doi": "doi", "arxiv": "arxiv", "arxiv_id": "arxiv",
    "language": "language", "lang": "language",
    "sections": "sections", "section_tree": "sections", "outline": "sections", "toc": "sections",
    "table_of_contents": "sections", "headings": "sections", "structure": "sections",
    "tables": "tables", "table": "tables", "table_list": "tables", "table_count": "table_count",
    "figures": "figures", "figure": "figures", "figure_list": "figures", "figure_count": "figure_count",
    "equations": "equations", "equation": "equations", "formulas": "equations", "formula": "equations",
    "formula_list": "equations", "equation_count": "equation_count",
    "references": "references", "bibliography": "references", "refs": "references",
    "citations": "references", "reference_list": "references", "reference_count": "reference_count",
    "footnotes": "footnotes", "notes": "footnotes",
    "headers_footers": "chrome", "page_header": "chrome", "chrome": "chrome", "running_head": "chrome",
    "full_text": "full_text", "text": "full_text", "content": "full_text", "markdown": "full_text",
    "paper_markdown": "full_text", "plain_text": "full_text", "body": "full_text",
    "page_count": "page_count", "pages": "page_count", "num_pages": "page_count", "n_pages": "page_count",
    "metadata": "metadata", "document_metadata": "metadata", "stats": "stats", "statistics": "stats",
    "evidence": "evidence", "evidence_anchors": "evidence", "anchors": "evidence", "sources": "sources",
    "status": "status", "uncertainty": "uncertainty", "limitations": "uncertainty", "warnings": "uncertainty",
    "answers": "answers", "qa": "answers", "answer": "answers",
    "abstract_translation": "pending", "translation": "pending", "summary_zh": "pending",
    "conclusion": "pending_section", "conclusions": "pending_section", "method": "pending_section",
    "methods": "pending_section", "results": "pending_section", "discussion": "pending_section",
    "introduction": "pending_section", "related_work": "pending_section", "experiments": "pending_section",
}

PENDING_HINT = {
    "pending": "需要阅读理解/翻译的字段：用 scripts/query.py 取原文片段后填写，并附锚点",
    "pending_section": "按章节标题定位后摘取；章节缺失时如实写 not_reported，不要补写",
}


# ---------------------------------------------------------------- 小工具


def norm_key(name: str) -> str:
    s = re.sub(r"[^0-9a-zA-Z]+", "_", str(name)).strip("_").lower()
    return s


def load_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cite(page, printed_page, block_id, bbox) -> str:
    pg = printed_page if printed_page is not None else page
    box = ",".join(str(round(float(v), 1)) for v in bbox) if bbox else "?"
    return f"p.{pg} [{block_id}] bbox={box}"


def excerpt(text: str, n: int = 160) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    return t if len(t) <= n else t[:n] + "…"


# ---------------------------------------------------------------- case.json 读取


def pick(obj: dict, keys: tuple[str, ...]):
    for k in keys:
        for kk, vv in obj.items():
            if norm_key(kk) == norm_key(k) and vv:
                return vv
    return None


def collect_contract(spec) -> tuple[list[str], dict, list]:
    """归一化 output_contract：返回 (字段名列表, 字段说明, 原始形状)。"""
    names: list[str] = []
    hints: dict = {}
    raw = spec

    def add(name, hint=""):
        n = str(name).strip()
        if not n or n.lower().startswith("$"):
            return
        if n not in names:
            names.append(n)
        if hint:
            hints[n] = hint

    if spec is None:
        return names, hints, raw
    if isinstance(spec, str):
        for line in spec.splitlines():
            m = re.match(r"\s*[-*•]?\s*([A-Za-z_][\w\- ]{1,40})\s*(?::|-|—|：)\s*(.*)", line)
            if m:
                add(m.group(1), m.group(2))
    elif isinstance(spec, list):
        for item in spec:
            if isinstance(item, str):
                add(item)
            elif isinstance(item, dict):
                nm = item.get("name") or item.get("field") or item.get("key") or item.get("id")
                if nm:
                    add(nm, str(item.get("description") or item.get("desc") or item.get("type") or ""))
                else:
                    for k, v in item.items():
                        add(k, str(v) if not isinstance(v, (dict, list)) else "")
    elif isinstance(spec, dict):
        # JSON Schema 风格
        props = spec.get("properties")
        if isinstance(props, dict):
            for k, v in props.items():
                add(k, str((v or {}).get("description", "")) if isinstance(v, dict) else "")
            req = spec.get("required")
            if isinstance(req, list):
                for k in req:
                    add(k)
        else:
            for k, v in spec.items():
                add(k, str(v) if isinstance(v, str) else (v.get("description", "") if isinstance(v, dict) else ""))
    return names, hints, raw


def material_paths(value, base: Path) -> list[Path]:
    out: list[Path] = []

    def walk(v):
        if v is None:
            return
        if isinstance(v, str):
            for token in [t for t in re.split(r"[,\n;]", v) if t.strip()]:
                p = Path(token.strip())
                cand = p if p.is_absolute() else (base / p)
                if cand.exists() and cand.is_file():
                    out.append(cand.resolve())
                elif cand.exists() and cand.is_dir():
                    out.extend(sorted(x.resolve() for x in cand.rglob("*") if x.is_file()))
        elif isinstance(v, dict):
            for key in ("path", "file", "filename", "pdf", "name", "src", "url"):
                if key in v:
                    walk(v[key])
                    break
            else:
                for vv in v.values():
                    walk(vv)
        elif isinstance(v, list):
            for vv in v:
                walk(vv)

    walk(value)
    return out


def question_list(case: dict, task_md: str) -> list[dict]:
    qs: list[dict] = []
    raw = pick(case, QUESTION_KEYS)
    if isinstance(raw, str):
        raw = [raw]
    if isinstance(raw, list):
        for i, item in enumerate(raw, 1):
            if isinstance(item, str) and item.strip():
                qs.append({"n": i, "question": item.strip()})
            elif isinstance(item, dict):
                text = item.get("question") or item.get("q") or item.get("text") or item.get("prompt")
                if text:
                    qs.append({"n": i, "question": str(text).strip(),
                               "id": item.get("id") or item.get("name")})
    if not qs and task_md:
        # task.md 里的编号问句：1. ... ？ / Q1 ... ?
        for m in re.finditer(r"(?:^|\n)\s*(?:Q\s*\d+|\d+[.、)])\s*(.{6,300}?[?？])", task_md):
            qs.append({"n": len(qs) + 1, "question": m.group(1).strip()})
    return qs[:20]


# ---------------------------------------------------------------- 解析一篇文章


def run_parser(pdf: Path, work: Path, log: Path, extra_args: list[str] | None = None) -> dict:
    target = work / "parse"
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    cmd = [sys.executable, str(HERE / "parse_pdf.py"), str(pdf), "-o", str(target)] + (extra_args or [])
    env = dict(os.environ)
    env["PYTHONPATH"] = str(HERE) + os.pathsep + env.get("PYTHONPATH", "")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, cwd=str(HERE))
    seconds = round(time.time() - t0, 2)
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n$ {' '.join(cmd)}\n")
        fh.write(proc.stdout or "")
        if proc.stderr:
            fh.write("\n[stderr]\n" + proc.stderr)
        fh.write(f"\n[exit {proc.returncode}] {seconds}s\n")
    return {
        "returncode": proc.returncode,
        "seconds": seconds,
        "stdout": (proc.stdout or "").strip(),
        "stderr_tail": "\n".join((proc.stderr or "").strip().splitlines()[-12:]),
        "run_dir": target,
    }


def load_run(run_dir: Path, pdf: Path) -> dict:
    structure = load_json(run_dir / "structure.json", {}) or {}
    source_map = load_json(run_dir / "source_map.json", {}) or {}
    qa = load_json(run_dir / "qa_report.json", {}) or {}
    status = load_json(run_dir / "run_status.json", {}) or {}
    paper_md = run_dir / "paper.md"
    stats = dict(structure.get("stats", {}) or {})
    # structure.stats 不含页数，用 run_status/source_map 补齐（page_count 字段要用）
    stats.setdefault("pages", (status.get("stats") or {}).get("pages")
                     or len(source_map.get("pages") or []) or None)
    if stats.get("pages") is None:
        stats["pages"] = len({b.get("page") for b in (source_map.get("blocks") or [])})
    return {
        "pdf": pdf, "run_dir": run_dir, "structure": structure, "source_map": source_map,
        "qa": qa, "run_status": status, "paper_md": paper_md,
        "doc": structure.get("document", {}) or {}, "stats": stats,
        "blocks": source_map.get("blocks", []) or [],
    }


# ---------------------------------------------------------------- 字段解析


def anchors_of(run: dict, kinds=None, limit=None) -> list[dict]:
    out = []
    for b in run["blocks"]:
        if kinds and b.get("kind") not in kinds:
            continue
        out.append({
            "cite": cite(b.get("page"), b.get("printed_page"), b.get("id"), b.get("bbox")),
            "block_id": b.get("id"), "page": b.get("page"),
            "printed_page": b.get("printed_page"), "bbox": b.get("bbox"),
            "kind": b.get("kind"), "confidence": b.get("confidence"),
            "text": excerpt(b.get("text_plain") or b.get("text"), 160),
        })
        if limit and len(out) >= limit:
            break
    return out


def sections_of(run: dict) -> list[dict]:
    s = run["structure"].get("sections", []) or []
    return [{
        "level": x.get("level"), "numbering": x.get("numbering"),
        "title": x.get("title"), "full_title": x.get("full_title"),
        "page": x.get("page"), "anchor": cite(x.get("page"), x.get("page"), x.get("block_id") or x.get("id"), x.get("bbox")),
        "path": x.get("path"),
    } for x in s]


def tables_of(run: dict) -> list[dict]:
    t = run["structure"].get("tables", []) or []
    return [{
        "id": x.get("id"), "page": x.get("page"),
        "caption": x.get("caption"), "rows": x.get("nrows"), "cols": x.get("ncols"),
        "merged_cells": x.get("merged_cells"), "csv": x.get("csv"), "markdown_available": True,
        "anchor": cite(x.get("page"), x.get("page"), x.get("id"), x.get("bbox")),
        "confidence": x.get("confidence"),
    } for x in t]


def figures_of(run: dict) -> list[dict]:
    f = run["structure"].get("figures", []) or []
    return [{
        "id": x.get("id"), "page": x.get("page"), "label": x.get("label"),
        "caption": excerpt(x.get("caption"), 240), "asset": x.get("asset"),
        "method": x.get("method"),
        "anchor": cite(x.get("page"), x.get("page"), x.get("id"), x.get("bbox")),
    } for x in f]


def equations_of(run: dict) -> list[dict]:
    e = run["structure"].get("equations", []) or []
    return [{
        "id": (x or {}).get("id"), "number": (x or {}).get("number"),
        "number_status": (x or {}).get("number_status"),
        "latex": (x or {}).get("latex"), "raw": (x or {}).get("raw"),
        "page": (x or {}).get("page"),
        "anchor": cite((x or {}).get("page"), (x or {}).get("page"), (x or {}).get("id"), (x or {}).get("bbox")),
    } for x in e if x]


def references_of(run: dict) -> list[dict]:
    r = run["structure"].get("references", []) or []
    return [{
        "n": x.get("n"), "marker": x.get("marker"), "text": x.get("text"),
        "year": x.get("year"), "doi": x.get("doi"), "arxiv": x.get("arxiv"),
        "page": x.get("page"),
        "anchor": cite(x.get("page"), x.get("page"), x.get("block_id"), x.get("bbox")),
    } for x in r]


def full_text_of(run: dict, cap: int = 90000) -> dict:
    md = run["paper_md"].read_text(encoding="utf-8") if run["paper_md"].exists() else ""
    return {"markdown": md[:cap], "chars": len(md), "truncated": len(md) > cap,
            "artifact": "artifacts/" + run["paper_md"].name}


def section_text(run: dict, wanted: str) -> tuple[str | None, str | None]:
    """按章节标题取该节正文（块序中该节标题之后、下一节之前）。"""
    secs = run["structure"].get("sections", []) or []
    if not secs:
        return None, None
    idx = None
    for i, s in enumerate(secs):
        blob = f"{s.get('title','')} {s.get('full_title','')}".lower()
        if wanted.lower() in blob:
            idx = i
            break
    if idx is None:
        return None, None
    body_kinds = {"paragraph", "body", "list", "caption", "abstract"}
    chunks, first_anchor = [], None
    for b in run["blocks"]:
        if b.get("section_id") == secs[idx].get("id") and b.get("kind") in body_kinds:
            if first_anchor is None:
                first_anchor = cite(b.get("page"), b.get("printed_page"), b.get("id"), b.get("bbox"))
            chunks.append(b.get("text_plain") or b.get("text") or "")
    text = re.sub(r"\s+", " ", " ".join(chunks)).strip()
    return (text[:6000] if text else None), first_anchor


def resolve_field(name: str, ctx: dict) -> tuple[object, str, str]:
    """返回 (value, state, note)。state: filled / partial / pending / not_reported。"""
    canon = CANON.get(norm_key(name), None)
    runs = ctx["runs"]
    run = runs[0]

    if canon == "status":
        return ctx["status"], "filled", "顶层 status 同值"
    if canon == "sources":
        return ctx["sources"], "filled", ""
    if canon == "evidence":
        return {"anchors": ctx["evidence"]["anchors"][:60]}, "partial", "完整证据见 evidence 段与 source_map.json"
    if canon == "uncertainty":
        return ctx["uncertainty"], "filled", ""
    if canon == "stats":
        return run["stats"], "filled", ""
    if canon == "answers":
        qs = ctx["answers"]
        if not qs:
            return None, "not_reported", "案例没有提出问题，answers 不适用"
        waiting = sum(1 for a in qs if a.get("answer") is None)
        if waiting:
            return qs, "partial", (f"{len(qs)} 个问题已给页码+bbox 引文，结论由 Agent 在这些引文范围内撰写"
                                   f"（{waiting} 个待写；写不出就如实写“材料未报告”）")
        return qs, "filled", ""
    if canon == "title":
        v = run["doc"].get("title")
        return (v, "filled", "") if v else (None, "not_reported", "首屏没有识别到题名")
    if canon == "authors":
        v = run["doc"].get("authors")
        return (v, "filled", "") if v else (None, "not_reported", "作者行未识别")
    if canon == "affiliations":
        v = run["doc"].get("affiliations")
        if not v:
            auth = run["doc"].get("authors") or ""
            v = auth if re.search(r"Universit|Institute|College|Lab|School|大学|学院|研究所|公司", auth) else None
        return (v, "filled", "") if v else (None, "not_reported", "单位信息未独立成行")
    if canon == "abstract":
        v = run["doc"].get("abstract")
        return (v, "filled", ctx["abstract_anchor"]) if v else (None, "not_reported", "摘要未识别")
    if canon == "keywords":
        v = run["doc"].get("keywords")
        return (v, "filled", "") if v else (None, "not_reported", "原文无关键词段或未识别")
    if canon == "doi":
        v = run["doc"].get("doi")
        return (v, "filled", "") if v else (None, "not_reported", "正文层未见 DOI")
    if canon == "arxiv":
        for b in run["blocks"] + run["structure"].get("chrome", []):
            m = re.search(r"arXiv:\s*(\d{4}\.\d{4,5}(?:v\d+)?)", b.get("text") or b.get("text_plain") or "")
            if m:
                return m.group(1), "filled", "来自版面戳记"
        return None, "not_reported", "无 arXiv 戳记"
    if canon == "language":
        return run["doc"].get("lang"), "filled", ""
    if canon == "sections":
        v = sections_of(run)
        return (v, "filled", f"{len(v)} 个标题；层级按编号判定") if v else ([], "not_reported", "未识别到章节标题（可能本无章节）")
    if canon == "tables":
        v = tables_of(run)
        return (v, "filled", "") if v else ([], "not_reported", "未识别到表格")
    if canon == "figures":
        v = figures_of(run)
        return (v, "filled", "") if v else ([], "not_reported", "未识别到图")
    if canon == "equations":
        v = equations_of(run)
        return (v, "filled", "LaTeX 为保真近似") if v else ([], "not_reported", "未识别到公式")
    if canon == "references":
        v = references_of(run)
        return (v, "filled", "") if v else ([], "not_reported", "未识别到参考文献")
    if canon == "footnotes":
        v = run["structure"].get("footnotes", [])
        return ([{k: x.get(k) for k in ("page", "text", "block_id")} for x in v], "filled", "") if v else ([], "not_reported", "无脚注")
    if canon == "chrome":
        v = run["structure"].get("chrome", [])
        return ([{k: x.get(k) for k in ("page", "text")} for x in v], "filled", "页眉页脚/页码已从正文剔除并单列") if v else ([], "not_reported", "无页眉页脚")
    if canon == "full_text":
        v = full_text_of(run)
        return v, "filled", "正文逐段带锚点，完整件见 artifacts/paper.md"
    if canon == "page_count":
        return run["stats"].get("pages"), "filled", ""
    if canon == "table_count":
        return run["stats"].get("tables"), "filled", ""
    if canon == "figure_count":
        return run["stats"].get("figures"), "filled", ""
    if canon == "equation_count":
        return run["stats"].get("equations"), "filled", ""
    if canon == "reference_count":
        return run["stats"].get("references"), "filled", ""
    if canon == "metadata":
        return {"document": run["doc"], "sha256": ctx["sources"][0]["sha256"] if ctx["sources"] else None,
                "pages": run["stats"].get("pages"), "parser": run["run_status"].get("version")}, "filled", ""
    if canon in ("pending", "pending_section"):
        if canon == "pending_section":
            want = norm_key(name).split("_")[0]
            text, anchor = section_text(run, want)
            if text:
                return {"section": want, "text": text, "anchor": anchor}, "partial", "已定位章节原文；结论需 Agent 归纳"
            return None, "pending", f"未找到「{want}」章节；原文可能没有该节，不要补写"
        return None, "pending", PENDING_HINT["pending"]
    # 未知字段：给可能的替代，但标 pending，不假装填上
    return None, "pending", "该字段不在解析器的结构化范围内，需要 Agent 阅读原文后填写（或说明未报告）"


# ---------------------------------------------------------------- 主流程


def build_sources(runs: list, extra: list[Path]) -> list[dict]:
    out = []
    for r in runs:
        out.append({"role": "material_pdf", "path": str(r["pdf"]), "name": r["pdf"].name,
                    "sha256": sha256_file(r["pdf"]), "pages": r["stats"].get("pages"),
                    "size_bytes": r["pdf"].stat().st_size})
    for p in extra:
        out.append({"role": "case_file", "path": str(p), "name": p.name, "sha256": sha256_file(p)})
    return out


def collect_uncertainty(runs: list) -> list[dict]:
    out: list[dict] = []
    for r in runs:
        name = r["pdf"].name
        qa = r["qa"]
        for c in qa.get("checks", []):
            if c.get("status") in ("warn", "fail"):
                out.append({"kind": "qa_" + c.get("status"), "item": c.get("id"), "what": c.get("name"),
                            "detail": c.get("metric"), "document": name,
                            "where": (qa.get("human_checklist") or [""])[:2]})
        for c in qa.get("human_checklist") or []:
            out.append({"kind": "human_check", "what": c, "document": name})
        for b in (r["source_map"].get("low_confidence_blocks") or [])[:20]:
            out.append({"kind": "low_confidence_block", "document": name,
                        "block": b.get("id") if isinstance(b, dict) else b,
                        "cite": cite(b.get("page"), b.get("printed_page"), b.get("id"), b.get("bbox")) if isinstance(b, dict) else None})
        for w in r["run_status"].get("warnings") or []:
            out.append({"kind": "parser_warning", "what": w, "document": name})
        ocr = r["structure"].get("ocr") or {}
        review = ocr.get("review") if isinstance(ocr, dict) else None
        for item in (review or [])[:20]:
            out.append({"kind": "ocr_review", "document": name, "item": item})
    out.append({"kind": "scope", "what": "只解析文字层与版面结构：图表内部的示意文字、手写标注、彩色高亮的语义不进入正文流；"
                                        "公式给保真近似 LaTeX，不保证可编译"})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run a fixed case through scholar-pdf-parse and emit result.json.")
    ap.add_argument("--case", default="")
    ap.add_argument("--in", dest="indir", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--pdf", default="", help="直接指定 PDF（没有 case.json 时）")
    ap.add_argument("--case-id", default="")
    ap.add_argument("--pages", default="")
    ap.add_argument("--ocr", default="auto", choices=["auto", "force", "off", "agent"])
    args = ap.parse_args(argv)

    t0 = time.time()
    indir = Path(args.indir).resolve()
    work = Path(args.work).resolve()
    outdir = Path(args.out).resolve()
    work.mkdir(parents=True, exist_ok=True)
    outdir.mkdir(parents=True, exist_ok=True)
    log = outdir / "run.log"

    def logline(msg):
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(msg.rstrip() + "\n")
        print(msg)

    logline(f"# scholar-pdf-parse run_case  {time.strftime('%Y-%m-%dT%H:%M:%S')}")
    logline(f"# python {sys.version.split()[0]}  in={indir}  work={work}  out={outdir}")

    # 1. case.json
    case_path = Path(args.case) if args.case else (indir / "case.json")
    if not case_path.exists():
        cand = sorted(indir.glob("*.json")) if indir.exists() else []
        case_path = cand[0] if cand else None
    case = load_json(case_path, {}) if case_path and case_path.exists() else {}
    if not isinstance(case, dict):
        case = {"raw": case}
    task_md = ""
    for name in ("task.md", "TASK.md", "task.txt", "prompt.md"):
        p = indir / name
        if p.exists():
            task_md = p.read_text(encoding="utf-8", errors="replace")
            break
    logline(f"# case file: {case_path}  ({'found' if case else 'missing/empty'})  task.md chars={len(task_md)}")

    # 2. 字段抽取
    case_id = args.case_id or str(pick(case, CASE_ID_KEYS) or (case_path.stem if case_path else "case"))
    task_text = pick(case, TASK_KEYS)
    if isinstance(task_text, (dict, list)):
        task_text = json.dumps(task_text, ensure_ascii=False)[:4000]
    task_text = (task_text or task_md or "").strip()
    contract_names, contract_hints, contract_raw = collect_contract(pick(case, CONTRACT_KEYS))
    questions = question_list(case, task_md)

    # 3. 材料
    base = case_path.parent if case_path and case_path.exists() else indir
    mats = material_paths(pick(case, MATERIAL_KEYS), base)
    if args.pdf:
        mats = [Path(args.pdf)] + mats
    if not mats and indir.exists():
        mats = sorted(p for p in indir.rglob("*.pdf") if p.is_file())
    pdfs = [p for p in mats if p.suffix.lower() == ".pdf"]
    if not pdfs and mats:
        logline(f"# 材料里没有 PDF：{', '.join(p.name for p in mats[:8])}")
    logline(f"# materials: {len(mats)} file(s), pdf={len(pdfs)} → {', '.join(p.name for p in pdfs[:6]) or '-'}")
    if not pdfs:
        result = {
            "schema": SCHEMA, "case_id": case_id, "status": "unsupported",
            "status_reasons": [f"输入中没有可解析的 PDF（材料：{[p.name for p in mats][:10] or '空'}）"],
            "task": {"text": task_text[:6000], "questions": questions},
            "results": {n: None for n in contract_names}, "pending_agent_fields": contract_names,
            "uncertainty": [{"kind": "missing_material", "what": "case.json 未指向任何 PDF；不要凭标签推断内容"}],
            "sources": build_sources([], [p for p in [case_path] if p]),
            "runtime": {"seconds": round(time.time() - t0, 2), "parser": "scholar-pdf-parse"},
            "changes": ["未运行解析：无 PDF 输入"],
        }
        (outdir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        logline("# exit 3 (unsupported: no pdf)")
        return 3

    # 4. 解析
    runs: list[dict] = []
    status = "success"
    reasons: list[str] = []
    for n, pdf in enumerate(pdfs, 1):
        logline(f"\n## [{n}/{len(pdfs)}] parse {pdf.name} ({pdf.stat().st_size/1e6:.1f} MB)")
        extra = []
        if args.pages:
            extra += ["--pages", args.pages]
        if args.ocr:
            extra += ["--ocr", args.ocr]
        pr = run_parser(pdf, work, log, extra)
        if pr["returncode"] in (3, 4) or not (pr["run_dir"] / "run_status.json").exists():
            logline(f"# parse failed rc={pr['returncode']}: {pr['stderr_tail'][:400] or pr['stdout'][:400]}")
            status = "unsupported" if pr["returncode"] == 3 else "failed"
            reasons.append(f"{pdf.name}: 解析失败（rc={pr['returncode']}）{pr['stderr_tail'].splitlines()[-1:] or ''}")
            continue
        run = load_run(pr["run_dir"], pdf)
        run["seconds"] = pr["seconds"]
        runs.append(run)
        logline(f"# parsed: pages={run['stats'].get('pages')} blocks={len(run['blocks'])} "
                f"sections={run['stats'].get('sections')} tables={run['stats'].get('tables')} "
                f"figures={run['stats'].get('figures')} eqs={run['stats'].get('equations')} "
                f"refs={run['stats'].get('references')} qa={run['qa'].get('overall')}")

    if not runs:
        result = {
            "schema": SCHEMA, "case_id": case_id, "status": status,
            "status_reasons": reasons or ["解析未产出可用结果"],
            "task": {"text": task_text[:6000], "questions": questions},
            "results": {n: None for n in contract_names}, "pending_agent_fields": contract_names,
            "uncertainty": [{"kind": "parse_failure", "what": r} for r in reasons],
            "sources": build_sources([], [p for p in [case_path] if p]),
            "runtime": {"seconds": round(time.time() - t0, 2), "parser": "scholar-pdf-parse"},
            "changes": ["解析失败：未生成结构化结果，见 run.log"],
        }
        (outdir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        code = 4 if status == "failed" else 3
        logline(f"# exit {code} ({status})")
        return code

    # 5. 证据 / 不确定
    primary = runs[0]
    abstract_anchor = ""
    for b in primary["blocks"]:
        if b.get("kind") == "abstract":
            abstract_anchor = "摘要块 " + cite(b.get("page"), b.get("printed_page"), b.get("id"), b.get("bbox"))
            break
    evidence_anchors = []
    for b in primary["blocks"]:
        if b.get("kind") in ("title", "authors", "abstract", "heading"):
            evidence_anchors.append({"cite": cite(b.get("page"), b.get("printed_page"), b.get("id"), b.get("bbox")),
                                     "block_id": b.get("id"), "kind": b.get("kind"),
                                     "page": b.get("page"), "printed_page": b.get("printed_page"),
                                     "bbox": b.get("bbox"), "confidence": b.get("confidence"),
                                     "text": excerpt(b.get("text_plain") or b.get("text"), 120)})
    evidence_anchors += [{"cite": t["anchor"], "block_id": t["id"], "kind": "table", "page": t["page"],
                          "text": excerpt(t.get("caption") or f"table {t['rows']}x{t['cols']}", 120)} for t in tables_of(primary)]
    evidence_anchors += [{"cite": f["anchor"], "block_id": f["id"], "kind": "figure", "page": f["page"],
                          "text": excerpt(f.get("caption") or "", 120)} for f in figures_of(primary)]

    sources = build_sources(runs, [p for p in [case_path] if p and p.exists()])

    # 6. 逐字段填 results
    ctx = {"runs": runs, "status": status, "sources": sources, "abstract_anchor": abstract_anchor,
           "evidence": {"anchors": evidence_anchors}, "uncertainty": [], "answers": []}
    ctx["uncertainty"] = collect_uncertainty(runs)

    answers = []
    for q in questions:
        hits = retrieve.search(q["question"], primary["blocks"], k=4)
        hint = retrieve.language_hint(q["question"], primary["blocks"])
        weak = (not hits) or all(h.get("low_coverage") for h in hits)
        orientation = []
        if weak:
            if primary["doc"].get("abstract"):
                orientation.append({"cite": abstract_anchor, "block_id": None, "what": "abstract",
                                    "quote": excerpt(primary["doc"]["abstract"], 240)})
            for s in sections_of(primary)[:8]:
                orientation.append({"cite": s["anchor"], "block_id": None,
                                    "what": "section", "quote": s.get("full_title") or s.get("title")})
        answers.append({
            "n": q["n"], "question": q["question"], "answer": None,
            "evidence": [{"cite": retrieve.cite(h), "block_id": h.get("id"), "page": h.get("page"),
                          "quote": h.get("quote"), "score": h.get("score"),
                          "coverage": h.get("coverage"), "low_coverage": h.get("low_coverage")} for h in hits],
            "orientation": orientation,
            "language_hint": hint,
            "needs_agent_reading": True,
            "note": ("证据片段相关度不足（coverage<0.5）：先按 language_hint 换关键词用 query.py 重查"
                     if weak else "证据按相关度排序；答案只能在这些引文范围内写，逐句标锚点"),
        })
    ctx["answers"] = answers

    results, pending, unmapped = {}, [], []
    field_states = {}
    for fname in contract_names:
        value, state, note = resolve_field(fname, ctx)
        results[fname] = value
        field_states[fname] = {"state": state, "note": note}
        if state in ("pending", "not_reported") and value is None:
            pending.append({"field": fname, "why": note, "hint": contract_hints.get(fname, "")})
        if CANON.get(norm_key(fname)) is None:
            unmapped.append({"field": fname, "why": note, "declared": contract_hints.get(fname, "")})

    if not contract_names:
        # 没给契约：给一份默认结构化结果，仍是同一套事实
        for fname in ("title", "authors", "abstract", "sections", "tables", "figures", "equations",
                      "references", "page_count"):
            value, state, note = resolve_field(fname, ctx)
            results[fname] = value
            field_states[fname] = {"state": state, "note": note}

    qa_overall = [r["qa"].get("overall") for r in runs]
    if status == "success" and any(o not in ("pass", "skipped", None) for o in qa_overall):
        status = "partial"
        reasons.append(f"自检未全 pass：{qa_overall}")

    # 7. 产物
    art = outdir / "artifacts"
    art.mkdir(exist_ok=True)
    written = []
    for r in runs:
        dest = art / r["pdf"].stem
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        for fn in ("paper.md", "structure.json", "source_map.json", "blocks.jsonl",
                   "qa_report.json", "run_status.json", "evidence.json"):
            src = r["run_dir"] / fn
            if src.exists():
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest / fn)
                written.append(f"artifacts/{dest.name}/{fn}")
        td = r["run_dir"] / "assets" / "tables"
        if td.exists():
            (dest / "tables").mkdir(parents=True, exist_ok=True)
            for f in sorted(td.glob("*.csv")):
                shutil.copy2(f, dest / "tables" / f.name)
                written.append(f"artifacts/{dest.name}/tables/{f.name}")

    result = {
        "schema": SCHEMA,
        "case_id": case_id,
        "status": status,
        "status_reasons": reasons or ["解析完成：结构化结果与锚点齐全"],
        "task": {"text": task_text[:6000], "questions": questions, "output_contract_declared": contract_raw},
        "results": results,
        "field_states": field_states,
        "pending_agent_fields": pending,
        "unmapped_contract_fields": unmapped,
        "answers": answers,
        "evidence": {
            "anchors": evidence_anchors[:80],
            "citation_format": "p.<印刷页码> [S###] bbox=x0,y0,x1,y1（pt，左上原点）",
            "source_map": [f"artifacts/{r['pdf'].stem}/source_map.json" for r in runs],
        },
        "uncertainty": ctx["uncertainty"],
        "sources": sources,
        "artifacts": written,
        "runtime": {
            "parser": f"scholar-pdf-parse {primary['run_status'].get('version','').replace('scholar-pdf-parse ','')}",
            "python": sys.version.split()[0], "seconds": round(time.time() - t0, 2),
            "per_document": [{"name": r["pdf"].name, "pages": r["stats"].get("pages"),
                              "seconds": r["seconds"], "qa": r["qa"].get("overall")} for r in runs],
            "options": {"ocr": args.ocr, "pages": args.pages or "all"},
        },
        "changes": [
            f"从 {len(pdfs)} 份 PDF 解析出 {sum((r['stats'].get('pages') or 0) for r in runs)} 页、"
            f"{sum(len(r['blocks']) for r in runs)} 个块锚点",
            f"契约字段 {len(contract_names)} 个：自动填 {sum(1 for v in field_states.values() if v['state']=='filled')} 个，"
            f"待 Agent 阅读 {len(pending)} 个",
            "页眉页脚/页码/侧边戳记已剔除并单列（chrome），不计入正文",
        ],
    }
    (outdir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    logline(f"# result.json written: status={status} fields={len(results)} pending={len(pending)} artifacts={len(written)}")
    logline(f"# exit {0 if status == 'success' else 2}")
    return 0 if status == "success" else 2


if __name__ == "__main__":
    sys.exit(main())
