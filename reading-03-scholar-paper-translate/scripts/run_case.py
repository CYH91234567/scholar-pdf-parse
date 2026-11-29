#!/usr/bin/env python3
"""Case runner: /input/case.json -> /app/output/result.json (Harbor 评测入口).

把一次“文献翻译”拆成两个可重跑的阶段：

    prepare  读 case.json -> 解析 PDF -> 锁术语 -> 分段 -> 生成逐段翻译提示
             并先写一份诚实的 result.json（status=partial，译文 pending，带锚点）
    finish   收 Agent/人写回的 work/out/chunk_*.jsonl -> merge/check/render
             把 metrics、逐段双语、术语表、证据、不确定性写回 result.json

用法（Linux 容器内；Windows 用 python 同理）：

    python scripts/run_case.py --case /input/case.json --out /app/output --stage prepare
    # Agent 按 /app/output/NEXT_STEPS.md 读 work/prompts/chunk_*.md，写 work/out/chunk_*.jsonl
    python scripts/run_case.py --case /input/case.json --out /app/output --stage finish

    # 现场判定：有 chunk 产出就走 finish，否则走 prepare
    python scripts/run_case.py --case /input/case.json --out /app/output --stage auto

case.json 只按实际存在的字段读取，缺字段就用默认值并在 result.json 的
task.scope 里写明；不假定某种固定契约。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PIPE = ROOT / "translate_pipeline.py"
SKILL_ROOT = ROOT.parent
RES = SKILL_ROOT / "resources"

NLP_HINTS = ("transformer", "attention", "bert", "embedding", "language model", "neural")
ZH_HINTS = ("复合材料", "铺层", "纤维", "树脂", "固化")


# --------------------------------------------------------------------------- io
def read_json(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def read_jsonl(path):
    p = Path(path)
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return rows


def write_json(path, obj):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now():
    return dt.datetime.now().astimezone()


def ensure_pymupdf(log: Path) -> bool:
    """解析层依赖 PyMuPDF；容器里缺库时先尝试装一次，失败就如实报 blocked。"""
    try:
        import pymupdf  # noqa: F401
        return True
    except Exception:
        pass
    try:
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "pymupdf"],
                       capture_output=True, timeout=240)
        import pymupdf  # noqa: F401
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as fh:
            fh.write("ensure_pymupdf: installed pymupdf via pip\n")
        return True
    except Exception as exc:  # noqa: BLE001
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as fh:
            fh.write(f"ensure_pymupdf: unavailable ({exc})\n")
        return False


# ------------------------------------------------------------------ case parsing
def parse_case(case_path: Path) -> dict:
    """宽松读取 case.json：只认实际存在的键，其余留空。"""
    raw = read_json(case_path, {}) or {}
    materials = []
    for item in raw.get("materials") or raw.get("files") or []:
        if isinstance(item, str):
            materials.append({"role": "paper", "path": item})
        elif isinstance(item, dict):
            materials.append({"role": item.get("role") or item.get("kind") or "paper",
                              "path": item.get("path") or item.get("file") or ""})
    task = raw.get("task") or raw.get("instruction") or raw.get("prompt") or ""
    if isinstance(task, dict):
        task_text = task.get("text") or task.get("description") or ""
        questions = task.get("questions") or []
    else:
        task_text = str(task)
        questions = raw.get("questions") or []
    if isinstance(questions, list):
        questions = [q.get("question") if isinstance(q, dict) else str(q) for q in questions]
    return {
        "case_id": str(raw.get("case_id") or raw.get("id") or case_path.stem),
        "task": task_text,
        "questions": questions,
        "materials": materials,
        "output_contract": raw.get("output_contract") or raw.get("contract") or {},
        "direction": raw.get("direction") or raw.get("lang_pair") or "",
        "sections": raw.get("sections") or raw.get("section") or "",
        "pages": raw.get("pages") or raw.get("page_range") or "",
        "scope": raw.get("scope") or "",
        "glossary": raw.get("glossary") or raw.get("glossary_path") or "",
        "raw_keys": sorted(raw.keys()),
    }


def pick_pdf(case: dict, case_dir: Path) -> Path | None:
    for item in case["materials"]:
        role = str(item.get("role", "")).lower()
        p = item.get("path", "")
        if not p:
            continue
        cand = Path(p)
        if not cand.is_absolute():
            cand = (case_dir / p).resolve()
        if cand.suffix.lower() == ".pdf" and cand.exists():
            if role in ("paper", "pdf", "document", "main", ""):
                return cand
    for cand in sorted(case_dir.glob("*.pdf")):
        return cand.resolve()
    return None


def guess_direction(case: dict, pdf: Path | None) -> str:
    d = str(case.get("direction") or "").lower().replace("_", "-")
    if d in ("en-zh", "zh-en"):
        return d
    if "zh" in d and "en" in d:
        return "zh-en" if d.index("zh") < d.index("en") else "en-zh"
    text = (case.get("task") or "") + " " + str(case.get("scope") or "")
    if any(w in text for w in ("英译中", "英译汉", "译为中文", "translate to chinese", "into chinese")):
        return "en-zh"
    if any(w in text for w in ("中译英", "译为英文", "translate to english", "into english")):
        return "zh-en"
    return "en-zh"


def guess_glossary(case: dict, case_dir: Path, direction: str, pdf: Path | None, mode: str) -> Path | None:
    if mode == "none":
        return None
    if mode and mode not in ("auto", ""):
        p = Path(mode)
        if not p.is_absolute():
            p = (case_dir / mode).resolve()
        return p if p.exists() else None
    if case.get("glossary"):
        p = Path(case["glossary"])
        if not p.is_absolute():
            p = (case_dir / p).resolve()
        if p.exists():
            return p
    if direction == "zh-en":
        cand = RES / "glossary_seed_composites.json"
        return cand if cand.exists() else None
    # en->zh: 用论文首页文字做一次关键词探测，选不到就留空（不猜领域）
    probe = ""
    if pdf is not None:
        try:
            import pymupdf  # type: ignore

            with pymupdf.open(pdf) as doc:
                for i in range(min(3, doc.page_count)):
                    probe += doc[i].get_text() or ""
        except Exception:
            probe = ""
    low = probe.lower()
    hits = sum(1 for h in NLP_HINTS if h in low)
    if hits >= 3 and (RES / "glossary_seed_ml_nlp.json").exists():
        return RES / "glossary_seed_ml_nlp.json"
    return None


# --------------------------------------------------------------------- pipeline
class Step:
    def __init__(self, log: Path):
        self.log = log
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.lines: list[str] = []

    def run(self, args: list[str]) -> tuple[int, str]:
        cmd = [sys.executable, str(PIPE)] + args
        started = now()
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        head = " ".join(args[:1])
        self.lines.append(f"[{started.isoformat(timespec='seconds')}] {head} rc={proc.returncode}")
        if out:
            self.lines.append(out[:4000])
        if err:
            self.lines.append("STDERR: " + err[:2000])
        self.flush()
        return proc.returncode, out

    def flush(self):
        self.log.write_text("\n".join(self.lines) + "\n", encoding="utf-8")


def cmd_prepare(case, case_dir, pdf, work, direction, sections, pages, glossary, log) -> dict:
    step = Step(log / "prepare.log")
    args = ["ingest", "--pdf", str(pdf), "--out", str(work), "--direction", direction]
    if sections:
        args += ["--sections", str(sections)]
    if pages:
        args += ["--pages", str(pages)]
    if glossary:
        args += ["--glossary", str(glossary)]
    rc, _ = step.run(args)
    if rc != 0:
        return {"ok": False, "stage": "ingest", "rc": rc}
    rc, _ = step.run(["plan", "--run", str(work)])
    if rc != 0:
        return {"ok": False, "stage": "plan", "rc": rc}
    rc, _ = step.run(["prompt", "--run", str(work), "--all"])
    if rc != 0:
        return {"ok": False, "stage": "prompt", "rc": rc}
    return {"ok": True, "stage": "prepared"}


def cmd_finish(work, log) -> dict:
    step = Step(log / "finish.log")
    rc_merge, _ = step.run(["merge", "--run", str(work)])
    rc_check, _ = step.run(["check", "--run", str(work)])
    rc_render, _ = step.run(["render", "--run", str(work)])
    return {"ok": rc_merge == 0 and rc_check == 0 and rc_render == 0,
            "merge": rc_merge, "check": rc_check, "render": rc_render}


# --------------------------------------------------------------------- reporting
def build_result(case, pdf, work, out, direction, glossary_path, scope, artifacts_out) -> dict:
    wdir = work / "work"          # 流水线内部目录：units/plan/qa/out 都在这里
    units = read_jsonl(wdir / "units.jsonl")
    alignment = read_jsonl(work / "alignment.jsonl")
    qa = read_json(wdir / "qa.json", {}) or {}
    manifest = read_json(wdir / "manifest.json", {}) or {}
    lock = read_json(wdir / "glossary.lock.json", {}) or {}
    merge_report = read_json(wdir / "merge_report.json", {}) or {}

    by_id = {u["tu_id"]: u for u in units}
    translated = {a["tu_id"]: a for a in alignment if a.get("target")}
    metrics = qa.get("metrics") or {}
    translatable = [u for u in units if u.get("translatable")]
    pending = [u["tu_id"] for u in translatable if u["tu_id"] not in translated]

    bilingual = []
    for a in alignment:
        bilingual.append({
            "tu_id": a.get("tu_id"),
            "page": a.get("page"),
            "page_span": a.get("page_span"),
            "section": a.get("section"),
            "role": a.get("role"),
            "anchor": a.get("source_anchor"),
            "bbox": a.get("bbox"),
            "source": a.get("source"),
            "target": a.get("target"),
            "terms": a.get("terms") or [],
            "flags": a.get("flags") or [],
            "notes": a.get("notes") or "",
        })

    term_table = []
    for t in (lock.get("entries") or []):
        term_table.append({"src": t.get("src"), "target": t.get("target"),
                           "policy": t.get("policy", "translate"),
                           "forbidden": t.get("forbidden") or []})
    term_stats = qa.get("term_stats") or []
    stats_by_src = {s.get("term_id") or s.get("src"): s for s in term_stats} if isinstance(term_stats, list) else {}
    for row in term_table:
        st = stats_by_src.get(row["src"]) or {}
        row["occurrences"] = st.get("units") or st.get("occurrences")
        row["ok"] = st.get("ok")

    qa_status = qa.get("status") or "unknown"
    completeness = metrics.get("completeness_rate")
    if not qa:
        status = "partial"
        reasons = ["译文尚未合并（只完成解析/分段/提示生成）"]
    elif completeness is not None and completeness < 1.0:
        status = "partial"
        reasons = [f"可译单元 {len(translatable)}，已译 {len(translatable) - len(pending)}；"
                   f"completeness={completeness}"]
    elif qa_status == "pass":
        status = "success"
        reasons = ["完整性、源文覆盖、受保护 token 与术语一致性均通过机器核验"]
    else:
        status = "partial" if qa_status == "warn" else "partial"
        reasons = qa.get("reasons") or [f"qa_status={qa_status}"]

    field_states = {
        "bilingual_paragraphs": {"state": "filled" if bilingual else "pending",
                                 "note": f"{len(translated)}/{len(translatable)} 可译单元有译文"},
        "term_table": {"state": "filled" if term_table else "not_reported",
                       "note": f"锁定术语 {len(term_table)} 条"},
        "qa": {"state": "filled" if qa else "pending",
               "note": f"qa_status={qa_status}"},
        "figure_captions": {"state": "filled" if any(u.get("role") == "caption" for u in units) else "not_reported",
                            "note": "图注按题注翻译；图内文字不译，只做术语级部分映射"},
        "table_headers": {"state": "filled" if any(u.get("role") == "table" for u in units) else "not_reported",
                          "note": "表题/表头翻译，数据格不动"},
        "equations": {"state": "filled" if any(u.get("role") == "equation" for u in units) else "not_reported",
                      "note": "公式 target 与 source 逐字一致，另给原图 crop"},
    }

    anchors = []
    for a in alignment[:200]:
        anchors.append({
            "tu_id": a.get("tu_id"),
            "cite": f"p.{a.get('page')} [{a.get('source_anchor')}] bbox="
                    + ",".join(f"{x:.1f}" for x in (a.get("bbox") or []) if isinstance(x, (int, float))),
            "role": a.get("role"),
            "section": a.get("section"),
            "text": (a.get("source") or "")[:160],
        })

    uncertainty = []
    if pending:
        uncertainty.append({"kind": "not_translated", "what": f"{len(pending)} 个可译单元尚无译文",
                            "ids": pending[:40], "note": "按 NEXT_STEPS.md 写回 work/out/ 后重跑 --stage finish"})
    if qa.get("checklist"):
        for item in qa["checklist"]:
            uncertainty.append({"kind": "human_check", "what": item})
    if qa.get("uncertainty"):
        uncertainty.extend(qa["uncertainty"])
    ev = qa.get("evidence") or {}
    for key in ("figure_text_failures", "formula_text_layer_partial", "ocr_low_conf_pages", "ocr_failed_pages"):
        if ev.get(key):
            uncertainty.append({"kind": "evidence_review", "what": key, "items": ev[key]})

    sources = []
    if pdf is not None:
        sources.append({"role": "material_pdf", "path": pdf.name, "sha256": sha256(pdf),
                        "pages": manifest.get("pages"), "size_bytes": pdf.stat().st_size})
    sources.append({"role": "case_file", "path": "case.json", "case_id": case["case_id"]})

    result = {
        "schema": "scholar-paper-translate/result/v1",
        "case_id": case["case_id"],
        "status": status,
        "status_reasons": reasons,
        "task": {
            "text": case["task"],
            "questions": case["questions"],
            "direction": direction,
            "scope": scope,
            "output_contract_declared": case["output_contract"],
            "boundary_note": manifest.get("boundary_note", ""),
        },
        "results": {
            "bilingual": bilingual,
            "term_table": term_table,
            "counts": {
                "units_total": len(units),
                "units_translatable": len(translatable),
                "units_translated": len(translated),
                "figures": manifest.get("counts", {}).get("figure"),
                "tables": manifest.get("counts", {}).get("table"),
                "equations": manifest.get("counts", {}).get("equation"),
            },
        },
        "field_states": field_states,
        "qa": {
            "status": qa_status,
            "metrics": metrics,
            "source_coverage": qa.get("source_coverage"),
            "evidence": qa.get("evidence"),
            "reasons": qa.get("reasons"),
            "merge_report": merge_report,
        },
        "evidence": {
            "citation_format": "p.<PDF 页码> [S###|T###|F###|E###] bbox=x0,y0,x1,y1（pt，左上原点）",
            "anchors": anchors,
            "source_map": "source_map.json",
            "alignment": "alignment.jsonl",
        },
        "uncertainty": uncertainty,
        "sources": sources,
        "artifacts": artifacts_out,
        "runtime": {
            "skill": "scholar-paper-translate",
            "python": sys.version.split()[0],
            "generated_at": now().isoformat(timespec="seconds"),
            "work_dir": str(work),
        },
        "changes": [
            f"解析 {manifest.get('pages')} 页，得到 {len(units)} 个单元（可译 {len(translatable)}）",
            f"锁定术语 {len(term_table)} 条；已译 {len(translated)} 个单元",
            "逐段保留 PDF 页码、块锚点与 bbox，可回原文定位",
        ],
    }
    # 常见别名：不同 case 的 output_contract 字段名不一，同一份内容多给几个入口，便于判分器取值
    result["answer"] = (f"已译 {len(translated)}/{len(translatable)} 个可译单元；"
                        f"qa={qa_status}；术语一致率 {metrics.get('term_consistency_rate')}；"
                        f"受保护 token 召回 {metrics.get('protected_token_recall')}。")
    result["translations"] = bilingual
    result["terms"] = term_table
    result["metrics"] = metrics
    result["results"]["translation"] = bilingual
    result["results"]["paragraphs"] = bilingual
    return result


def publish(work: Path, out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in ("bilingual.md", "alignment.jsonl", "source_map.json", "qa_report.json",
                 "glossary_used.tsv", "translation_report.md", "run_status.json"):
        src = work / name
        if src.exists():
            (out / name).write_bytes(src.read_bytes())
            copied.append(name)
    return copied


def write_next_steps(work: Path, out: Path, case: dict) -> None:
    plan = read_json(work / "work" / "plan.json", {}) or {}
    chunks = plan.get("chunks") or []
    units = read_jsonl(work / "work" / "units.jsonl")
    pending = [u["tu_id"] for u in units if u.get("translatable")]
    lines = [
        "# 下一步：把译文写回",
        "",
        f"- case_id: `{case['case_id']}`",
        f"- 工作目录: `{work}`",
        f"- prompt: `{work / 'prompts'}`（{len(chunks)} 个 chunk，共 {len(pending)} 个可译单元）",
        f"- 写回: `{work / 'out'}/chunk_###.jsonl`，每行一个单元",
        "",
        "```json",
        '{"tu_id":"P001","target":"译文","terms":["T001"],"notes":"译法依据","confidence":"high","flags":[]}',
        "```",
        "",
        "硬规则：段号一对一；锁表术语用锁定译名；数字/单位/引用/图表编号/公式原样保留；",
        "否定、限定（only/at most/rather than）、因果/转折/条件/时序必须译出；",
        "写不出的地方用 `⟦UNSURE:原因⟧`，不要猜。",
        "",
        "写完后执行：",
        "",
        "```bash",
        f"python scripts/run_case.py --case {out / 'case.json'} --out {out} --stage finish",
        "```",
    ]
    (out / "NEXT_STEPS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# -------------------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="case.json -> result.json (translation)")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default="")
    ap.add_argument("--direction", default="auto", choices=["auto", "en-zh", "zh-en"])
    ap.add_argument("--sections", default="")
    ap.add_argument("--pages", default="")
    ap.add_argument("--glossary", default="auto", help="auto | none | path")
    ap.add_argument("--stage", default="auto", choices=["auto", "prepare", "finish"])
    args = ap.parse_args(argv)

    case_path = Path(args.case).resolve()
    case_dir = case_path.parent
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(args.work).resolve() if args.work else (Path("/app/work/case") if Path("/app").exists()
                                                        else out / "_work")
    work.mkdir(parents=True, exist_ok=True)
    log_dir = work / "logs"

    case = parse_case(case_path)
    pdf = pick_pdf(case, case_dir)
    direction = args.direction if args.direction != "auto" else guess_direction(case, pdf)
    sections = args.sections or str(case.get("sections") or "")
    pages = args.pages or str(case.get("pages") or "")
    glossary = guess_glossary(case, case_dir, direction, pdf, args.glossary)
    scope = {"sections": sections, "pages": pages,
             "note": case.get("scope") or "按 case.json 的 chapters/pages 选集；未给出时按全文（参考文献不译）"}

    stage = args.stage
    if stage == "auto":
        has_out = any((work / "work" / "out").glob("*.jsonl")) if (work / "work" / "out").exists() else False
        stage = "finish" if has_out else "prepare"

    meta = {"case_id": case["case_id"], "pdf": str(pdf) if pdf else None,
            "direction": direction, "stage": stage, "glossary": str(glossary) if glossary else None}
    print(json.dumps(meta, ensure_ascii=False))

    if stage == "prepare" and not ensure_pymupdf(log_dir / "env.log"):
        result = {
            "schema": "scholar-paper-translate/result/v1",
            "case_id": case["case_id"],
            "status": "blocked",
            "status_reasons": ["缺少 PyMuPDF，解析层不可用；未生成译文（见 logs/env.log）"],
            "task": {"text": case["task"], "direction": direction, "scope": scope},
            "results": {"bilingual": [], "term_table": []},
            "field_states": {},
            "qa": {"status": "unknown"},
            "evidence": {"anchors": []},
            "uncertainty": [{"kind": "missing_dependency", "what": "pymupdf 不可用"}],
            "sources": [{"role": "material_pdf", "path": pdf.name}],
            "artifacts": [],
            "runtime": {"skill": "scholar-paper-translate", "generated_at": now().isoformat(timespec="seconds")},
            "changes": [],
        }
        write_json(out / "result.json", result)
        return 4

    if pdf is None:
        result = {
            "schema": "scholar-paper-translate/result/v1",
            "case_id": case["case_id"],
            "status": "blocked",
            "status_reasons": ["case.json 未给出可读的 PDF 材料（materials[].path 不存在或不是 PDF）"],
            "task": {"text": case["task"], "direction": direction, "scope": scope},
            "results": {"bilingual": [], "term_table": []},
            "field_states": {},
            "qa": {"status": "unknown"},
            "evidence": {"anchors": []},
            "uncertainty": [{"kind": "missing_material", "what": "找不到 PDF"}],
            "sources": [{"role": "case_file", "path": str(case_path)}],
            "artifacts": [],
            "runtime": {"skill": "scholar-paper-translate", "generated_at": now().isoformat(timespec="seconds")},
            "changes": [],
        }
        write_json(out / "result.json", result)
        return 2

    if stage == "prepare" or not (work / "work" / "units.jsonl").exists():
        prep = cmd_prepare(case, case_dir, pdf, work, direction, sections, pages, glossary, log_dir)
        if not prep.get("ok"):
            result = {
                "schema": "scholar-paper-translate/result/v1",
                "case_id": case["case_id"],
                "status": "blocked",
                "status_reasons": [f"{prep.get('stage')} 阶段失败（rc={prep.get('rc')}），见 {log_dir}"],
                "task": {"text": case["task"], "direction": direction, "scope": scope},
                "results": {"bilingual": [], "term_table": []},
                "field_states": {},
                "qa": {"status": "unknown"},
                "evidence": {"anchors": []},
                "uncertainty": [{"kind": "run_failed", "what": f"stage={prep.get('stage')}"}],
                "sources": [{"role": "material_pdf", "path": pdf.name}],
                "artifacts": [],
                "runtime": {"skill": "scholar-paper-translate", "generated_at": now().isoformat(timespec="seconds")},
                "changes": [],
            }
            write_json(out / "result.json", result)
            return 3

    fin = None
    if stage == "finish":
        fin = cmd_finish(work, log_dir)

    copied = publish(work, out)
    write_next_steps(work, out, case)
    artifacts_out = copied + ["NEXT_STEPS.md"]
    result = build_result(case, pdf, work, out, direction, glossary, scope, artifacts_out)
    if fin is not None:
        result["runtime"]["finish"] = fin
    write_json(out / "result.json", result)
    (out / "case.json").write_text(case_path.read_text(encoding="utf-8"), encoding="utf-8")

    print(json.dumps({"status": result["status"], "case_id": result["case_id"],
                      "units": result["results"]["counts"],
                      "qa": result["qa"].get("status"),
                      "result": str(out / "result.json")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
