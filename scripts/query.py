#!/usr/bin/env python3
r"""在已解析的 run 目录里按问题取证据（返回原文引文 + 页码 + 锚点）。

用法：
    python scripts/query.py runs/r3_bert --q "BERT 的预训练目标是什么" --k 5
    python scripts/query.py runs/r3_bert --q "^\s*3\." --regex --kind heading
    python scripts/query.py runs/r3_bert --q "GLUE" --json

输出每条形如：
    p.6 [S104] bbox=72,120,290,150 score=3.42
    "……原文片段……"

只用标准库；回答时把引文与锚点一起写给用户，不能编造锚点。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sparse import retrieve  # noqa: E402

KIND_ALIASES = {
    "body": ("body", "paragraph", "text", "title", "abstract", "heading", "section"),
    "heading": ("heading", "title", "section", "abstract"),
    "table": ("table",),
    "figure": ("figure",),
    "equation": ("equation",),
    "reference": ("reference",),
    "footnote": ("footnote",),
}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Retrieve anchored passages from a parsed run.")
    ap.add_argument("run")
    ap.add_argument("--q", required=True, help="问题或关键词")
    ap.add_argument("--k", type=int, default=6)
    ap.add_argument("--kind", default="", help="body/heading/table/figure/equation/reference，逗号分隔；默认全部")
    ap.add_argument("--regex", action="store_true")
    ap.add_argument("--json", action="store_true", help="输出 JSON（给程序/agent 用）")
    args = ap.parse_args(argv)

    run = Path(args.run)
    if not (run / "source_map.json").exists() and not (run / "blocks.jsonl").exists():
        print(json.dumps({"status": "failed", "reason": f"not a parsed run dir: {run}"}, ensure_ascii=False))
        return 4

    kinds = None
    if args.kind:
        kinds = tuple(sorted({k for part in args.kind.split(",") for k in KIND_ALIASES.get(part.strip(), (part.strip(),))}))

    blocks = retrieve.load_blocks(run)
    hits = retrieve.search(args.q, blocks, k=args.k, kinds=kinds, regex=args.regex)
    hint = retrieve.language_hint(args.q, blocks)

    if args.json:
        print(json.dumps({
            "status": "success" if hits else "partial",
            "query": args.q, "hits": len(hits), "blocks_scanned": len(blocks),
            "language_hint": hint,
            "passages": [{
                "cite": retrieve.cite(h), "block_id": h.get("id"),
                "page": h.get("page"), "printed_page": h.get("printed_page"),
                "bbox": h.get("bbox"), "kind": h.get("kind"),
                "confidence": h.get("confidence"), "score": h.get("score"),
                "coverage": h.get("coverage"), "low_coverage": h.get("low_coverage"),
                "quote": h.get("quote"),
            } for h in hits],
        }, ensure_ascii=False, indent=2))
    else:
        print(f"# query: {args.q}  (blocks={len(blocks)}, hits={len(hits)})")
        if hint:
            print(f"# 注意：{hint['advice']}")
        for h in hits:
            flag = " LOW_COVERAGE" if h.get("low_coverage") else ""
            print(f"\n{retrieve.cite(h)} score={h.get('score')} cov={h.get('coverage')} kind={h.get('kind')}{flag}")
            print(f'"{h.get("quote")}"')
        if not hits:
            print("(无命中：换关键词，或该内容不在正文层——见 qa_report.json 的低置信项)")
    return 0 if hits and not any(h.get("low_coverage") for h in hits) else 2


if __name__ == "__main__":
    sys.exit(main())
