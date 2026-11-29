# -*- coding: utf-8 -*-
"""按“提得全 / 排得对 / 拆得清 / 核得回”四维审计一个或多个 parse_pdf 输出目录。

用法：
    python tools/audit_runs.py runs/t1_syn2col runs/r2_aas ...
    python tools/audit_runs.py runs/* --json runs/four_dim_audit.json

只读输出目录，不重新解析、不改任何文件；检查项全部来自输出本身。
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

NUM_LABEL = re.compile(r"^\s*(图|表|Figure|Fig\.?|Table|Tab\.?)\s*([0-9]+)", re.I)


def _load(path: Path, name: str, default):
    p = path / name
    if not p.exists():
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _num_sequence(nums: list[int]) -> dict:
    if not nums:
        return {"count": 0, "missing": [], "duplicates": []}
    uniq = sorted(set(nums))
    missing = [n for n in range(1, max(uniq) + 1) if n not in uniq]
    dups = sorted({n for n in nums if nums.count(n) > 1})
    return {"count": len(uniq), "min": uniq[0], "max": uniq[-1], "missing": missing, "duplicates": dups}


def _metric(value) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"[0-9]+(?:\.[0-9]+)?", str(value or ""))
    return float(m.group(0)) if m else 0.0


def audit(run: str) -> dict:
    root = Path(run)
    st = _load(root, "structure.json", {})
    qa = _load(root, "qa_report.json", {})
    sm = _load(root, "source_map.json", {})
    rs = _load(root, "run_status.json", {})
    blocks = []
    p = root / "blocks.jsonl"
    if p.exists():
        with open(p, encoding="utf-8") as f:
            blocks = [json.loads(line) for line in f if line.strip()]

    figs = st.get("figures", [])
    tabs = st.get("tables", [])
    refs = st.get("references", [])
    secs = st.get("sections", [])
    eqs = st.get("equations", [])

    fig_nums = [f["number"] for f in figs if isinstance(f.get("number"), int)]
    tab_nums = [t["number"] for t in tabs if isinstance(t.get("number"), int)]
    ref_nums = [r["n"] for r in refs if isinstance(r.get("n"), int)]

    checks = qa.get("checks", [])
    c1 = next((c for c in checks if c.get("id") == "C1"), {})
    c4 = next((c for c in checks if c.get("id") == "C4"), {})

    # 提得全：原文覆盖、文献条数、图表题注、资产
    complete = {
        "qa_overall": qa.get("overall"),
        "recall": round(_metric(c1.get("metric")), 4),
        "blocks": len(blocks),
        "references": len(refs),
        "figures": len(figs),
        "figures_with_caption": sum(1 for f in figs if f.get("caption")),
        "tables": len(tabs),
        "tables_with_caption": sum(1 for t in tabs if t.get("caption")),
        "equations": len(eqs),
        "sections": len(secs),
        "missing_ref_numbers": [],
    }
    if ref_nums:
        seq = _num_sequence(ref_nums)
        complete["reference_number_range"] = [seq.get("min"), seq.get("max")]
        complete["missing_ref_numbers"] = seq["missing"]

    # 排得对：顺序、编号、跨栏
    order = {
        "interleave_rate": round(_metric(c4.get("metric")), 4),
        "sections_page_non_decreasing": all(
            secs[i]["page"] <= secs[i + 1]["page"] for i in range(len(secs) - 1)
        ) if secs else True,
        "refs_n_monotonic": all(ref_nums[i] < ref_nums[i + 1] for i in range(len(ref_nums) - 1)),
        "figure_pages_non_decreasing": all(
            figs[i]["page"] <= figs[i + 1]["page"] for i in range(len(figs) - 1)
        ) if figs else True,
        "figure_numbers": _num_sequence(fig_nums),
        "table_numbers": _num_sequence(tab_nums),
    }

    # 拆得清：类型、题注归属、文献体例
    sep = {
        "kinds": {},
        "figures_without_number": [f["id"] for f in figs if f.get("caption") and not f.get("number")],
        "tables_without_number": [t["id"] for t in tabs if t.get("caption") and not t.get("number")],
        "refs_marker_null": sum(1 for r in refs if not r.get("marker")),
        "refs_bio_like": sum(1 for r in refs if re.match(r"^\s*(作者简介|Author Biography|Biograph)", r.get("text", "") or "")),
        "table_caption_in_csv_first_row": [],
    }
    for b in blocks:
        sep["kinds"][b.get("kind")] = sep["kinds"].get(b.get("kind"), 0) + 1
    # 表题被画进网格的痕迹：CSV 首格以“表 N/Table N”开头
    for t in tabs:
        csv = t.get("csv")
        if csv:
            cp = root / csv
            if cp.exists():
                with open(cp, encoding="utf-8-sig") as f:
                    first = f.readline()
                if NUM_LABEL.match(first.split(",")[0]):
                    sep["table_caption_in_csv_first_row"].append(t["id"])

    # 核得回：块 ↔ 锚点、页面/坐标、资产
    anchors = sm.get("blocks", [])
    missing_asset = []
    for group in ("figures", "tables", "equations"):
        for item in st.get(group, []):
            asset = item.get("asset")
            if asset and not (root / asset).exists():
                missing_asset.append(f"{item.get('id')}:{asset}")
    trace = {
        "blocks_vs_anchors": [len(blocks), len(anchors)],
        "blocks_anchored": len(blocks) == len(anchors),
        "blocks_with_page_bbox": sum(1 for b in blocks if b.get("page") and b.get("bbox")),
        "figures_with_page_bbox": sum(1 for f in figs if f.get("page") and f.get("bbox")),
        "tables_with_page_bbox": sum(1 for t in tabs if t.get("page") and t.get("bbox")),
        "refs_with_page_bbox": sum(1 for r in refs if r.get("page") and r.get("bbox")),
        "missing_assets": missing_asset,
    }

    # 判定：不放宽任何 QA 阈值，只看输出事实是否齐全
    ok = (
        qa.get("overall") == "pass"
        and not rs.get("warnings")
        and trace["blocks_anchored"]
        and not missing_asset
        and not complete["missing_ref_numbers"]
        and not sep["table_caption_in_csv_first_row"]
        and complete["figures_with_caption"] == complete["figures"]
        and order["refs_n_monotonic"]
    )
    return {
        "run": run,
        "ok": ok,
        "提得全": complete,
        "排得对": order,
        "拆得清": sep,
        "核得回": trace,
        "qa_fail": [c.get("id") for c in checks if c.get("status") != "pass"],
        "warnings": rs.get("warnings", []),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--json", default="")
    args = ap.parse_args()
    rows = [audit(r) for r in args.runs]
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
    for r in rows:
        c, o, s, t = r["提得全"], r["排得对"], r["拆得清"], r["核得回"]
        print(
            f"{r['run']:20s} ok={str(r['ok']):5s} recall={c['recall']:.4f} "
            f"blk/anchor={t['blocks_vs_anchors'][0]}/{t['blocks_vs_anchors'][1]} "
            f"refs={c['references']} miss={c['missing_ref_numbers']} "
            f"fig={c['figures']}({c['figures_with_caption']} cap, nums {o['figure_numbers'].get('min')}-{o['figure_numbers'].get('max')}, miss {o['figure_numbers'].get('missing')}) "
            f"tab={c['tables']}({c['tables_with_caption']} cap, nums {o['table_numbers'].get('min')}-{o['table_numbers'].get('max')}) "
            f"interleave={o['interleave_rate']} warnings={len(r['warnings'])}"
        )
    return 0 if all(r["ok"] for r in rows) else 2


if __name__ == "__main__":
    raise SystemExit(main())
