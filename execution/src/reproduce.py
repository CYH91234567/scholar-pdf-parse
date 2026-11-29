#!/usr/bin/env python3
"""execution/src/reproduce.py — 让提交包在任何机器上“自己跑一遍”。

不依赖外部数据：现场生成一份双栏合成 PDF（页眉、页码、两栏正文、参考文献行），
用它证明两件事：
  1) 解析器在这台机器上真的能跑（parse_pdf.py 退出码、页数、块数、QA overall）；
  2) 阅读顺序确实被修正（同一份 PDF，基线 get_text(sort=True) 的跨栏相邻行对占比 vs Skill 输出）。

产物写到 execution/results/metrics.json，日志同时追加到 stdout（被 execution/run.log 收走）。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]      # bundle root
PARSER = ROOT / "scripts" / "parse_pdf.py"
WORK = Path(__file__).resolve().parents[1] / "results"
BUILD = WORK / "_build"

PAGE_W, PAGE_H = 595.0, 792.0
GUTTER_X = 297.0
LEFT, RIGHT = 72.0, 306.0
COL_W = 214.0

LEFT_LINES = [
    "1 Introduction",
    "Two-column layouts are the common case in scientific PDFs,",
    "and naive text extraction reads them line by line across the",
    "gutter, so the sentence order no longer matches the page.",
    "",
    "This sample exists only to exercise the reading-order logic,",
    "not to test any scientific claim of this paper.",
    "",
    "2 Method",
    "We detect the gutter from a 1pt vertical histogram that counts",
    "only lines of typical in-column width, then order blocks column",
    "by column instead of by bare y coordinate.",
    "",
    "Table 1 summarizes the four checks we run.",
    "",
    "The full rule set lives in the skill, not in this sample.",
]
RIGHT_LINES = [
    "3 Results",
    "On the synthetic sample the baseline interleaves almost every",
    "adjacent pair while the skill output keeps pairs inside a column.",
    "",
    "The exact numbers are computed at run time and written to",
    "results/metrics.json, so this file never carries a hand-typed score.",
    "",
    "4 Conclusion",
    "Reading order is the precondition for every downstream step:",
    "translation, question answering and table reuse all break when",
    "neighbouring sentences come from different columns.",
    "",
    "Fixing it once fixes them all.",
    "",
    "References",
    "[1] Synthetic Sample. 2026. A two-column example generated on",
    "the fly by reproduce.py.",
    "",
    "[2] Placeholder entry used only to exercise reference parsing.",
]


def wrap(text: str, width: int = 42) -> list[str]:
    """把一行压到列宽内（214pt / 8pt 字号 ≈ 42 字符），否则文字会压到沟槽上。"""
    if not text:
        return []
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 <= width:
            cur = (cur + " " + w).strip()
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def make_pdf(path: Path) -> None:
    import pymupdf

    doc = pymupdf.open()
    for pno in (1, 2):
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_text((LEFT, 60), "Synthetic Two-Column Sample for Reading-Order Check", fontsize=14)
        page.insert_text((LEFT, 78), "reproduce.py · generated at run time", fontsize=8)
        y = 110.0
        for line in LEFT_LINES:
            for seg in wrap(line) or [""]:
                if seg:
                    page.insert_text((LEFT, y), seg, fontsize=8)
                y += 11.5
            y += 6.0
        y = 110.0
        for line in RIGHT_LINES:
            for seg in wrap(line) or [""]:
                if seg:
                    page.insert_text((RIGHT, y), seg, fontsize=8)
                y += 11.5
            y += 6.0
        # 一张三线表的骨架（横线），让表格检测也有东西可看
        ty = 330.0
        for dy in (0.0, 12.0, 36.0):
            page.draw_line((LEFT, ty + dy), (LEFT + COL_W, ty + dy), width=0.8)
        page.insert_text((LEFT + 4, ty + 9), "Check        what it proves", fontsize=8.5)
        page.insert_text((LEFT + 4, ty + 24), "C1/C4        text kept, order fixed", fontsize=8.5)
        page.insert_text((LEFT + 4, ty + 34), "C5/C7        tables and outline", fontsize=8.5)
        page.insert_text((PAGE_W / 2 - 4, PAGE_H - 40), str(pno), fontsize=9)
    doc.save(str(path))
    doc.close()


def col_of(bbox) -> int:
    return 0 if (bbox[0] + bbox[2]) / 2 < GUTTER_X else 1


def interleave_rate(blocks) -> float:
    """同一页内，相邻两块落在不同栏的比例（只看正文块）。"""
    body = [b for b in blocks if b.get("kind") in ("paragraph",)
            and len((b.get("text") or "").strip()) >= 20]
    pairs = bad = 0
    for page in sorted({b.get("page") for b in body}):
        rows = [b for b in body if b.get("page") == page]
        for a, b in zip(rows, rows[1:]):
            pairs += 1
            if col_of(a["bbox"]) != col_of(b["bbox"]):
                bad += 1
    return round(bad / pairs, 4) if pairs else 0.0


def main() -> int:
    BUILD.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    pdf = BUILD / "synthetic_2col.pdf"
    make_pdf(pdf)
    print(f"[reproduce] built {pdf.name} ({pdf.stat().st_size} bytes)")

    out = BUILD / "parse"
    proc = subprocess.run([sys.executable, str(PARSER), str(pdf), "-o", str(out), "--quiet", "--assets", "off"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(f"[reproduce] parse_pdf exit={proc.returncode}")
    print((proc.stdout or "").strip()[:800])
    if proc.returncode not in (0, 2):
        print((proc.stderr or "")[-800:])
        return proc.returncode or 4

    sm = json.loads((out / "source_map.json").read_text(encoding="utf-8"))
    st = json.loads((out / "structure.json").read_text(encoding="utf-8"))
    qa = json.loads((out / "qa_report.json").read_text(encoding="utf-8"))
    skill_blocks = sm["blocks"]
    baseline_blocks = sorted(skill_blocks, key=lambda b: (b.get("page") or 0,
                                                          round((b.get("bbox") or [0, 0])[1], 1),
                                                          (b.get("bbox") or [0, 0])[0]))

    import pymupdf
    raw_chars = sum(len(p.get_text("text")) for p in pymupdf.open(str(pdf)))
    out_chars = len((out / "paper.md").read_text(encoding="utf-8"))

    metrics = {
        "sample": "synthetic_2col.pdf (generated at run time by execution/src/reproduce.py)",
        "pages": len(sm.get("pages") or []) or (json.loads((out / "run_status.json").read_text(encoding="utf-8")) or {}).get("stats", {}).get("pages"),
        "blocks": len(skill_blocks),
        "sections": len(st.get("sections") or []),
        "tables": len(st.get("tables") or []),
        "references": len(st.get("references") or []),
        "interleave_rate_baseline": interleave_rate(baseline_blocks),
        "interleave_rate_skill": interleave_rate(skill_blocks),
        "char_recall": round(min(1.0, out_chars / raw_chars), 4) if raw_chars else None,
        "qa_overall": qa.get("overall"),
        "parser_version": (json.loads((out / "run_status.json").read_text(encoding="utf-8")) or {}).get("version"),
        "seconds": round(time.time() - t0, 2),
        "not_a_claim": "本文件是自检数字，用来证明流水线跑得通与阅读顺序确实被修正；不是对任何论文结论的复现。",
    }
    (WORK / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[reproduce] metrics: " + json.dumps(metrics, ensure_ascii=False))
    print("[reproduce] done in %.1f s" % metrics["seconds"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
