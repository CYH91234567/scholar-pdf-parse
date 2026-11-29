"""scholar-paper-translate CLI.

Subcommands
  ingest  : PDF -> translation units (TU) + glossary candidates
  plan    : TUs -> chunks with context + locked-term prescriptions
  prompt  : render one chunk's translation prompt (context-aware, fresh)
  merge   : collect work/out/*.jsonl, validate coverage
  check   : run the verifier (numbers/citations/terms/negation/...)
  fix     : deterministic term back-fill
  render  : bilingual.md + alignment.jsonl + report + qa.json
  status  : progress snapshot
  compare : two runs on the same TU subset, same verifier
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import time
from pathlib import Path

from stlib import checks, extract, glossary as G, render, util

ROOT = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def load_run(run: Path) -> tuple[list[dict], dict, dict]:
    units = util.read_jsonl(run / "work" / "units.jsonl")
    manifest = util.read_json(run / "work" / "manifest.json", {}) or {}
    state = util.read_json(run / "work" / "state.json", {}) or {}
    return units, manifest, state


def save_state(run: Path, **kw):
    st = util.read_json(run / "work" / "state.json", {}) or {}
    st.update(kw)
    st["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    util.write_json(run / "work" / "state.json", st)


def _now() -> float:
    return time.time()


def _status(success: bool, partial: bool = False, reasons=None, warnings=None) -> dict:
    return {"status": "success" if success and not partial else ("partial" if partial else "failed"),
            "exit_code": 0 if success and not partial else (2 if partial else 4),
            "reasons": reasons or [], "warnings": warnings or []}


# ---------------------------------------------------------------------------
# ingest
# ---------------------------------------------------------------------------
def cmd_ingest(args):
    t0 = _now()
    run = Path(args.out)
    run.mkdir(parents=True, exist_ok=True)
    units, manifest = extract.extract(
        args.pdf, args.parse_dir or str(run / "parse"), args.direction,
        sections=args.sections, pages=args.pages,
        max_words=args.max_words, max_chars=args.max_chars,
        include_refs=args.refs, include_meta=args.meta)
    util.write_json(run / "work" / "manifest.json", manifest)
    src_assets = Path(args.parse_dir or (run / "parse")) / "assets"
    if src_assets.exists():
        dst = run / "assets"
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src_assets, dst)

    seed = None
    if args.glossary:
        seed = G.load(args.glossary)
        errs = G.validate(seed, args.direction)
        if errs:
            util.write_json(run / "work" / "glossary_errors.json", {"errors": errs})
        util.write_json(run / "work" / "glossary.lock.json", seed)
    if seed is None and args.seed:
        seed = G.load(args.seed)
    # Figure labels are evidence, not translation units.  An optional locked-term
    # gloss makes them more useful without pretending to be a full translation.
    figure_gloss = []
    if args.figure_labels == "map" and args.mode == "skill" and args.glossary and seed:
        figure_gloss = G.gloss_figure_text(units, seed, "zh" if args.direction.startswith("zh") else "en")
    util.write_jsonl(run / "work" / "units.jsonl", units)
    if figure_gloss:
        util.write_json(run / "work" / "figure_label_gloss.json",
                        {"schema": "scholar-paper-translate/figure-label-gloss@1",
                         "note": "仅锁表命中的图内术语映射；不是完整图注翻译，不进入译文/术语核验。",
                         "records": figure_gloss})
        manifest["figure_label_gloss"] = {
            "units": len(figure_gloss),
            "term_map_only": True,
            "sidecar": "work/figure_label_gloss.json",
        }
        manifest["boundary_note"] = (manifest.get("boundary_note") or "") + \
            " 图内术语映射仅做锁表命中的术语提示，不是完整图注翻译。"
        util.write_json(run / "work" / "manifest.json", manifest)
    cands = G.candidates(units, seed, "zh" if args.direction.startswith("zh") else "en")
    G.write_candidates_csv(str(run / "work" / "glossary.candidates.csv"), cands)

    if args.mode == "baseline":
        util.write_json(run / "work" / "glossary.lock.json",
                        {"schema": "scholar-paper-translate/glossary@1", "direction": args.direction,
                         "domain": "baseline", "entries": []})
    save_state(run, phase="ingested", direction=args.direction, mode=args.mode,
               units=len(units), pdf=str(Path(args.pdf).resolve()))
    ocr_failed = manifest.get("ocr_failed_pages") or []
    vision_pages = manifest.get("vision_pages") or []
    warnings = ([f"OCR failed on pages {ocr_failed}; those pages are not in units"] if ocr_failed else []) + \
               ([f"vision fallback pages {vision_pages}; use assets/pages/"] if vision_pages else [])
    st = _status(True, partial=bool(ocr_failed or vision_pages), warnings=warnings)
    st.update({"phase": "ingest", "units": len(units), "counts": manifest.get("counts"),
               "glossary_candidates": len(cands), "seconds": round(_now() - t0, 2),
               "outputs": ["work/units.jsonl", "work/manifest.json", "work/glossary.candidates.csv"] +
                          (["work/figure_label_gloss.json"] if figure_gloss else [])})
    util.write_json(run / "run_status.json", st)
    print(json.dumps({"ok": st["status"] == "success", "status": st["status"],
                      "units": len(units), "candidates": len(cands),
                      "warnings": st.get("warnings", []),
                      "boundary": manifest.get("boundary_note")}, ensure_ascii=False))


# ---------------------------------------------------------------------------
# plan / prompt
# ---------------------------------------------------------------------------
def _chunk_units(units, target_words):
    """Pack whole sections together; split a section only when it alone exceeds the budget."""
    usable = [u for u in units if u["role"] not in ("figure", "meta", "footnote", "figure_label", "equation_note")]
    groups, cur = [], []
    for u in usable:
        if cur and u["section"] != cur[-1]["section"]:
            groups.append(cur)
            cur = []
        cur.append(u)
    if cur:
        groups.append(cur)
    chunks, cur, cur_words = [], [], 0
    for g in groups:
        gw = sum(u.get("src_words", 0) for u in g)
        if cur and cur_words + gw > target_words:
            chunks.append(cur)
            cur, cur_words = [], 0
        if gw > target_words and len(g) > 1:
            for u in g:
                w = u.get("src_words", 0)
                if cur and cur_words + w > target_words:
                    chunks.append(cur)
                    cur, cur_words = [], 0
                cur.append(u)
                cur_words += w
        else:
            cur.extend(g)
            cur_words += gw
    if cur:
        chunks.append(cur)
    return chunks


def _prev_context(run: Path, chunks: list[list[dict]], i: int) -> dict:
    if i == 0:
        return {"prev_source": "", "prev_target": ""}
    prev = chunks[i - 1]
    prev_src = " ".join(u["source"] for u in prev[-2:])
    prev_tgt = ""
    # previous chunk output may already exist (resume)
    for name in sorted((run / "work" / "out").glob("chunk_*.jsonl")):
        try:
            rows = util.read_jsonl(name)
        except Exception:
            continue
        ids = {r.get("tu_id") for r in rows}
        if any(u["tu_id"] in ids for u in prev):
            hit = [r for r in rows if r.get("tu_id") in {u["tu_id"] for u in prev}]
            prev_tgt = (hit[-1].get("target") or "")
    return {"prev_source": prev_src[-900:], "prev_target": prev_tgt[-600:]}


def _term_card(chunk_units, glossary, src_lang):
    return G.prescribe(chunk_units, glossary, src_lang)


def cmd_plan(args):
    run = Path(args.run)
    units, manifest, state = load_run(run)
    glossary = util.read_json(run / "work" / "glossary.lock.json", {"entries": []}) or {"entries": []}
    target_words = 10 ** 9 if args.single_chunk else args.chunk_words
    usable = [u for u in units if u["role"] not in ("figure", "meta", "footnote", "figure_label", "equation_note")]
    chunks = [usable] if args.single_chunk else _chunk_units(units, target_words)
    # never split: rebuild per section when single_chunk False
    plan = []
    for i, cu in enumerate(chunks, 1):
        cid = f"chunk_{i:03d}"
        ctx = _prev_context(run, chunks, i - 1)
        terms = _term_card(cu, glossary, "zh" if manifest.get("direction", "").startswith("zh") else "en")
        plan.append({"chunk_id": cid, "tu_ids": [u["tu_id"] for u in cu],
                     "section": cu[0]["section"] if cu else "", "src_words": sum(u.get("src_words", 0) for u in cu),
                     "context": ctx, "terms": terms, "status": "pending"})
    util.write_json(run / "work" / "plan.json", {"schema": "scholar-paper-translate/plan@1",
                                                "chunks": plan, "chunk_words": target_words})
    (run / "work" / "out").mkdir(parents=True, exist_ok=True)
    save_state(run, phase="planned", chunks=len(plan))
    print(json.dumps({"ok": True, "chunks": len(plan),
                      "sizes": [len(c["tu_ids"]) for c in plan][:12]}, ensure_ascii=False))


def _unit_block(u: dict) -> str:
    obj = {"tu_id": u["tu_id"], "role": u["role"], "page": u["page"], "section": u["section"],
           "label": u.get("label", ""), "source": u["source"]}
    if u["role"] == "table":
        obj["table"] = {"caption": u["table"].get("caption", ""),
                        "header": [c.get("text", "") for c in u["table"].get("cells", []) if c.get("row") == 0],
                        "nrows": u["table"].get("nrows"), "ncols": u["table"].get("ncols")}
        obj["table_note"] = "只译表题与表头单元格；数据单元格原样保留，不改数字。"
    if u["role"] == "equation":
        obj["equation"] = {"latex": u["equation"].get("latex"), "number": u["equation"].get("number"),
                           "number_status": u["equation"].get("number_status")}
        obj["note"] = "公式不翻译：target 必须与 source 逐字一致；编号不能丢。"
    return json.dumps(obj, ensure_ascii=False)


def build_prompt(run: Path, chunk: dict, manifest: dict, units_by_id: dict, baseline: bool = False) -> str:
    direction = manifest.get("direction", "")
    src_lang = "zh" if direction.startswith("zh") else "en"
    tgt_lang = "en" if src_lang == "zh" else "zh"
    glossary = util.read_json(run / "work" / "glossary.lock.json", {"entries": []}) or {"entries": []}
    lines = []
    lines.append(f"# 翻译任务 {chunk['chunk_id']} · {direction} · {chunk['section']}")
    lines.append("")
    lines.append(f"把下面 {len(chunk['tu_ids'])} 个段落逐段译成{'英文' if tgt_lang == 'en' else '简体中文'}。"
                 f"这是科研论文，要求**信息等价**而非改写：不漏句、不并段、不添解释、不编造。")
    lines.append("")
    lines.append("## 硬规则")
    lines.append("")
    lines.append("1. **段号一对一**：每个 `tu_id` 输出且只输出一条；不得合并、拆分或重排；顺序与输入一致。")
    lines.append("2. **数字/单位/编号零改写**：小数、百分比、层数、头数、BLEU、GPU 数、年份、页码一律保留原值；"
                 "`[12]`、`[31–34]`、`(Vaswani et al., 2017)`、`Fig. 1`、`Table 2`、`Eq. (1)`、`§3.1` 原样保留。")
    lines.append("3. **公式**：`role=equation` 的 target 必须与 source 完全一致（含编号）；正文中的 `$...$` 与 `⟦EQ:E###⟧` 不得改写。")
    lines.append("4. **否定与限定**：not/no/never/without/only/solely/at most/at least/rather than 等必须显式译出，"
                 "不能改成肯定或无条件表述。")
    if baseline:
        lines.append("5. **术语**：本组不提供锁定术语表；按你通常的学术译法处理，不要求跨段强制统一。")
    else:
        lines.append("5. **术语锁定**：下表术语在本段出现时，必须使用“锁定译名”（含禁用变体不得出现）。"
                     "首次出现可加英文原词括号：`译名（source term）`。")
    lines.append("6. **不确定标注**：原文残缺、歧义、无法确认的术语/指代，在译文中写 `⟦UNSURE:原因⟧`，不要猜。"
                 "不要用含糊措辞掩盖。")
    lines.append("7. **图表**：caption 译“图N/表N + 说明”；table 只译 caption 与 header，数据格不动；figure 不译图内文字。")
    lines.append("8. **风格**：学术书面语，术语统一，长句按中文/英文习惯拆分但不改变逻辑关系；不添加原文没有的评价。")
    lines.append("")
    lines.append(f"范围说明：{manifest.get('boundary_note', '')}")
    lines.append("")
    if chunk.get("context", {}).get("prev_source") or chunk.get("context", {}).get("prev_target"):
        lines.append("## 上文（只用于衔接，不要翻译进本段）")
        lines.append("")
        if chunk["context"].get("prev_source"):
            lines.append("上一段原文结尾：")
            lines.append(f"> …{chunk['context']['prev_source']}")
            lines.append("")
        if chunk["context"].get("prev_target"):
            lines.append("上一段译文结尾：")
            lines.append(f"> …{chunk['context']['prev_target']}")
            lines.append("")
    if not baseline and chunk.get("terms"):
        lines.append("## 本段术语卡（必须执行）")
        lines.append("")
        lines.append("| term_id | 原文 | 锁定译名 | 策略 | 禁用变体 | 出现次数 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for t in chunk["terms"]:
            lines.append(f"| {t['term_id']} | {t['src']} | {t['target']} | {t['policy']} | "
                         f"{', '.join(t.get('forbidden') or []) or '—'} | {t['occurrences']} |")
        lines.append("")
    elif baseline:
        entries = glossary.get("entries", [])
        if entries:
            lines.append("## 参考术语表（仅供参考，不强制）")
            lines.append("")
            lines.append("| 原文 | 译名 |")
            lines.append("| --- | --- |")
            for e in entries[:120]:
                lines.append(f"| {e['src']} | {e['target']} |")
            lines.append("")
    lines.append("## 待译段落（JSONL，一行一段）")
    lines.append("")
    for uid in chunk["tu_ids"]:
        u = units_by_id[uid]
        lines.append(f"### {uid} · p.{u['page']} · {u['section']}")
        lines.append("")
        lines.append("```json")
        lines.append(_unit_block(u))
        lines.append("```")
        lines.append("")
    lines.append("## 输出格式")
    lines.append("")
    lines.append("写入 `work/out/" + chunk["chunk_id"] + ".jsonl`，每行一个 JSON 对象，字段：")
    lines.append("")
    lines.append("```json")
    lines.append('{"tu_id":"P001","target":"译文","terms":["G001"],"notes":"译法依据/取舍","confidence":"high|medium|low","flags":[]}')
    lines.append("```")
    lines.append("")
    lines.append("- `terms`：本段实际使用的 term_id 列表（用于核对术语卡是否执行）。")
    lines.append("- `notes`：一句话说明译法依据；遇到被动/指代/省略主语等难点必须写。")
    lines.append("- `flags`：`SOURCE_UNCERTAIN`（原文低置信/OCR）、`TERM_CHOICE_UNCERTAIN` 等。")
    lines.append("- 表格另带 `table.header` 数组；公式只回填 target；没有译文的段不要输出。")
    lines.append("")
    return "\n".join(lines)


def cmd_prompt(args):
    run = Path(args.run)
    units, manifest, _ = load_run(run)
    by_id = {u["tu_id"]: u for u in units}
    plan = util.read_json(run / "work" / "plan.json", {"chunks": []}) or {"chunks": []}
    glossary = util.read_json(run / "work" / "glossary.lock.json", {"entries": []}) or {"entries": []}
    if args.all:
        outdir = run / "work" / "prompts"
        outdir.mkdir(parents=True, exist_ok=True)
        for c in plan["chunks"]:
            text = build_prompt(run, c, manifest, by_id, baseline=args.baseline)
            (outdir / f"{c['chunk_id']}.md").write_text(text, encoding="utf-8")
        print(json.dumps({"ok": True, "prompts": len(plan["chunks"]), "dir": str(outdir)}, ensure_ascii=False))
        return
    cid = args.chunk
    chunk = next((c for c in plan["chunks"] if c["chunk_id"] == cid), None)
    if chunk is None:
        raise SystemExit(f"chunk {cid} not found")
    print(build_prompt(run, chunk, manifest, by_id, baseline=args.baseline))


# ---------------------------------------------------------------------------
# merge / check / fix / render
# ---------------------------------------------------------------------------
def _collect_targets(run: Path, units: list[dict]) -> tuple[dict, dict]:
    outdir = run / "work" / "out"
    rows, dup, bad = {}, [], []
    for f in sorted(outdir.glob("*.jsonl")):
        for r in util.read_jsonl(f):
            tid = r.get("tu_id")
            if not tid:
                bad.append({"file": f.name, "row": r})
                continue
            if tid in rows:
                dup.append(tid)
            rows[tid] = r
    ids = {u["tu_id"] for u in units}
    unknown = [t for t in rows if t not in ids]
    missing = [u["tu_id"] for u in units if u.get("translatable") and u["tu_id"] not in rows]
    return rows, {"duplicates": sorted(set(dup)), "unknown": unknown, "missing": missing,
                  "files": [f.name for f in sorted(outdir.glob("*.jsonl"))]}


def cmd_merge(args):
    run = Path(args.run)
    units, manifest, _ = load_run(run)
    rows, report = _collect_targets(run, units)
    util.write_jsonl(run / "work" / "targets.jsonl", [rows[k] for k in sorted(rows)])
    util.write_json(run / "work" / "merge_report.json", report)
    save_state(run, phase="merged", translated=len(rows), missing=len(report["missing"]))
    print(json.dumps({"ok": True, "targets": len(rows), "missing": len(report["missing"]),
                      "duplicates": report["duplicates"], "unknown": report["unknown"]}, ensure_ascii=False))


def _check_run(run: Path, glossary_path: str | None = None) -> tuple[dict, dict, dict, dict]:
    units, manifest, _ = load_run(run)
    targets = {r["tu_id"]: r for r in util.read_jsonl(run / "work" / "targets.jsonl")}
    gl_path = glossary_path or str(run / "work" / "glossary.lock.json")
    glossary = util.read_json(gl_path, {"entries": []}) or {"entries": []}
    result = checks.check_units(units, targets, glossary, manifest.get("direction", "en-zh"))
    result["source_coverage"] = checks.source_coverage(units, manifest)
    result["metrics"]["source_coverage"] = result["source_coverage"]
    status_code, reasons = checks.status_of(result["metrics"])
    result["evidence"] = checks.evidence_review(units, manifest)
    result["checklist"] = checks.human_checklist(units, result)
    result["flags_by_tu"] = {r["tu_id"]: r["flags"] for r in result["records"] if r.get("role")}
    result["status"] = status_code
    result["reasons"] = reasons
    util.write_jsonl(run / "work" / "checks.jsonl",
                     [{**{k: v for k, v in r.items() if k != "info"}, "info": r.get("info", {})}
                      for r in result["records"] if r.get("role")])
    util.write_json(run / "work" / "qa.json", {
        "schema": "scholar-paper-translate/qa@1",
        "direction": manifest.get("direction"),
        "status": status_code,
        "reasons": reasons,
        "metrics": result["metrics"],
        "source_coverage": result.get("source_coverage", {}),
        "evidence": result.get("evidence", {}),
        "term_summary": result["term_summary"],
        "term_stats": result["term_stats"],
        "checklist": result["checklist"],
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
    })
    return result, targets, glossary, manifest


def cmd_check(args):
    run = Path(args.run)
    result, _, _, manifest = _check_run(run, args.glossary)
    print(json.dumps({"ok": True, "status": result["status"], "metrics": result["metrics"],
                      "reasons": result["reasons"]}, ensure_ascii=False))


def cmd_fix(args):
    run = Path(args.run)
    units, manifest, _ = load_run(run)
    targets = util.read_jsonl(run / "work" / "targets.jsonl")
    glossary = util.read_json(run / "work" / "glossary.lock.json", {"entries": []}) or {"entries": []}
    fixed, log = G.backfill(targets, glossary)
    util.write_jsonl(run / "work" / "targets.jsonl", fixed)
    util.write_jsonl(run / "work" / "backfill_log.jsonl", log)
    print(json.dumps({"ok": True, "replacements": len(log), "log": "work/backfill_log.jsonl"}, ensure_ascii=False))


def cmd_render(args):
    run = Path(args.run)
    result, targets, glossary, manifest = _check_run(run, args.glossary)
    units = util.read_jsonl(run / "work" / "units.jsonl")
    alignment = render.build_alignment(units=units, targets=targets, result=result, glossary=glossary)
    util.write_jsonl(run / "work" / "alignment.jsonl", alignment)
    # root copy is the user-facing deliverable; work/ copy stays next to checks
    util.write_jsonl(run / "alignment.jsonl", alignment)
    eq_ids = render._equation_id_map(units)
    util.write_json(run / "source_map.json",
                    render.build_source_map(units, targets, {**result, "flags_by_tu": result["flags_by_tu"]},
                                            glossary, manifest, eq_ids))
    # materialise standard deliverables
    md = render.render_bilingual(run, units, targets,
                                 {**result, "flags_by_tu": result["flags_by_tu"]}, glossary, manifest,
                                 {"status": result["status"], "reasons": result["reasons"]})
    (run / "bilingual.md").write_text(md, encoding="utf-8")
    render.write_glossary_tsv(run / "glossary_used.tsv", glossary, result["term_stats"])
    render.write_report(run / "translation_report.md", result, manifest,
                        {"status": result["status"], "reasons": result["reasons"]}, glossary)
    util.write_json(run / "qa_report.json", util.read_json(run / "work" / "qa.json"))
    st = _status(result["status"] in ("pass", "warn"), partial=result["status"] == "warn",
                 reasons=result["reasons"], warnings=[])
    ev = result.get("evidence") or {}
    review_warnings = []
    if ev.get("figure_text_failures"):
        review_warnings.append(f"evidence: {len(ev['figure_text_failures'])} figure text unit(s) empty/missing")
    if ev.get("formula_text_layer_partial") or ev.get("formula_text_layer_missing"):
        review_warnings.append("evidence: formula text layer partial/missing; inspect original crops")
    st.update({
        "phase": "rendered", "direction": manifest.get("direction"),
        "units_total": result["metrics"]["units_total"],
        "units_translatable": result["metrics"]["units_translatable"],
        "units_translated": result["metrics"]["units_translated"],
        "metrics": result["metrics"], "status_label": result["status"],
        "evidence": ev, "warnings": review_warnings,
        "outputs": ["bilingual.md", "alignment.jsonl", "source_map.json", "glossary_used.tsv", "translation_report.md",
                    "qa_report.json", "work/checks.jsonl"],
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
    })
    util.write_json(run / "run_status.json", st)
    state = util.read_json(run / "work" / "state.json", {}) or {}
    state.update({"phase": "rendered", "updated_at": dt.datetime.now().isoformat(timespec="seconds")})
    util.write_json(run / "work" / "state.json", state)
    print(json.dumps({"ok": True, "status": st["status"], "label": result["status"],
                      "metrics": result["metrics"]}, ensure_ascii=False))


def cmd_status(args):
    run = Path(args.run)
    state = util.read_json(run / "work" / "state.json", {}) or {}
    qa = util.read_json(run / "work" / "qa.json", {}) or {}
    plan = util.read_json(run / "work" / "plan.json", {"chunks": []}) or {"chunks": []}
    done = [f.stem for f in sorted((run / "work" / "out").glob("*.jsonl"))]
    print(json.dumps({"state": state, "chunks": len(plan["chunks"]), "done_chunks": done,
                      "qa_status": qa.get("status"), "metrics": qa.get("metrics"),
                      "evidence": qa.get("evidence")}, ensure_ascii=False))


def cmd_compare(args):
    ra, rb = Path(args.a), Path(args.b)
    qa_a = util.read_json(ra / "work" / "qa.json", {}) or {}
    qa_b = util.read_json(rb / "work" / "qa.json", {}) or {}
    chk_a = {r["tu_id"]: r for r in util.read_jsonl(ra / "work" / "checks.jsonl")}
    chk_b = {r["tu_id"]: r for r in util.read_jsonl(rb / "work" / "checks.jsonl")}
    common = [tid for tid in chk_a if tid in chk_b]
    if not common:
        raise SystemExit("no common TU ids")
    def agg(chk):
        req = sum(len(chk[t].get("info", {}).get("term_missing", []) ) for t in common)
        return req
    out = {"schema": "scholar-paper-translate/compare@1", "common_tus": len(common),
           "delta_definition": "delta = a - b；a 为技能运行，b 为基线运行，正值表示技能更好",
           "a": {"run": str(ra), "status": qa_a.get("status"), "metrics": qa_a.get("metrics")},
           "b": {"run": str(rb), "status": qa_b.get("status"), "metrics": qa_b.get("metrics")},
           "delta": {k: round((qa_a.get("metrics", {}).get(k, 0) or 0) - (qa_b.get("metrics", {}).get(k, 0) or 0), 4)
                     for k in ("completeness_rate", "term_consistency_rate", "fact_accuracy", "protected_token_recall")}}
    util.write_json(Path(args.out), out)
    print(json.dumps(out, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Scholarly paper translation with locked terminology and verifiable alignment")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest")
    p.add_argument("--pdf", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--direction", default="en-zh", choices=["en-zh", "zh-en"])
    p.add_argument("--sections", default="")
    p.add_argument("--pages", default="")
    p.add_argument("--parse-dir", default="", help="reuse an existing scholar-pdf-parse output")
    p.add_argument("--glossary", default="", help="locked glossary JSON (optional)")
    p.add_argument("--seed", default="", help="seed glossary used only for candidate hints")
    p.add_argument("--mode", default="skill", choices=["skill", "baseline"])
    p.add_argument("--figure-labels", default="map", choices=["map", "off"],
                   help="map locked terms in figure text to a gloss; off keeps raw evidence only")
    p.add_argument("--max-words", type=int, default=220)
    p.add_argument("--max-chars", type=int, default=420)
    p.add_argument("--refs", action="store_true")
    p.add_argument("--meta", action="store_true")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("plan")
    p.add_argument("--run", required=True)
    p.add_argument("--chunk-words", type=int, default=900)
    p.add_argument("--single-chunk", action="store_true")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("prompt")
    p.add_argument("--run", required=True)
    p.add_argument("--chunk", default="")
    p.add_argument("--all", action="store_true")
    p.add_argument("--baseline", action="store_true")
    p.set_defaults(func=cmd_prompt)

    p = sub.add_parser("merge")
    p.add_argument("--run", required=True)
    p.set_defaults(func=cmd_merge)

    p = sub.add_parser("check")
    p.add_argument("--run", required=True)
    p.add_argument("--glossary", default="")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("fix")
    p.add_argument("--run", required=True)
    p.set_defaults(func=cmd_fix)

    p = sub.add_parser("render")
    p.add_argument("--run", required=True)
    p.add_argument("--glossary", default="")
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("status")
    p.add_argument("--run", required=True)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("compare")
    p.add_argument("--a", required=True)
    p.add_argument("--b", required=True)
    p.add_argument("--out", default="compare.json")
    p.set_defaults(func=cmd_compare)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
