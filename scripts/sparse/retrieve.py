"""块级检索：给「问答也要给依据」这类任务用。

只读解析产物（blocks.jsonl / source_map.json），不碰 PDF：
输入一个问题，输出若干条原文片段，每条带块 id、页码、bbox、原始引文与得分。
排序用 BM25（中英混排按词 + 字符二元组切分），命中整句时加分。
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'\-_]*")

# 中文虚词不进检索，避免“这个问题是什么”被虚词主导
ZH_STOP = {"的", "了", "是", "在", "和", "与", "有", "对", "为", "把", "被", "而", "也", "就", "都", "及", "或", "以", "之", "于", "等", "并", "且", "中", "上", "下"}
EN_STOP = {
    "the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "is", "are", "was", "were",
    "what", "which", "how", "why", "does", "do", "did", "with", "by", "as", "at", "from", "that",
    "this", "these", "those", "it", "its", "be", "been", "has", "have", "had", "we", "they", "i",
}


def tokenize(text: str) -> list[str]:
    text = (text or "").lower()
    toks: list[str] = []
    for w in WORD_RE.findall(text):
        if w not in EN_STOP and len(w) > 1:
            toks.append(w)
    for run in CJK_RE.findall(text):
        # 中文：单字 + 二元组，二元组权重更高（命中“注意力机制”这类术语）
        for i in range(len(run)):
            if run[i] not in ZH_STOP:
                toks.append(run[i])
            if i + 1 < len(run):
                toks.append(run[i:i + 2])
    return toks


def load_blocks(run_dir: Path) -> list[dict]:
    run_dir = Path(run_dir)
    src_map = run_dir / "source_map.json"
    jsonl = run_dir / "blocks.jsonl"
    out: list[dict] = []
    if src_map.exists():
        data = json.loads(src_map.read_text(encoding="utf-8"))
        for b in data.get("blocks", []):
            out.append({
                "id": b.get("id"), "page": b.get("page"),
                "printed_page": b.get("printed_page"), "bbox": b.get("bbox"),
                "kind": b.get("kind"), "confidence": b.get("confidence"),
                "text": b.get("text") or b.get("text_plain") or "",
            })
        if out:
            return out
    if jsonl.exists():
        for line in jsonl.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            out.append({
                "id": row.get("id"), "page": row.get("page"), "printed_page": row.get("page"),
                "bbox": row.get("bbox"), "kind": row.get("kind"),
                "confidence": row.get("confidence"),
                "text": row.get("text_plain") or row.get("text") or "",
            })
    return out


def _normalize(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"[^\w\u4e00-\u9fff]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def search(query: str, blocks: list[dict], k: int = 6, kinds: tuple[str, ...] | None = None,
           regex: bool = False) -> list[dict]:
    q = (query or "").strip()
    if not q:
        return []
    pool = [b for b in blocks if (kinds is None or b.get("kind") in kinds)]
    if regex:
        try:
            pat = re.compile(q, re.I)
        except re.error:
            return []
        hits = [b for b in pool if pat.search(b.get("text", ""))]
        return [dict(b, score=1.0, quote=_snippet(b["text"], pat.search(b["text"]).group(0) if pat.search(b.get("text", "")) else "")) for b in hits[:k]]

    qtoks = tokenize(q)
    if not qtoks:
        return []
    qset = set(qtoks)
    multi = len(qset) >= 3
    # 查询是多词时，跳过极短块（页眉残留、表格单元格碎片），它们只会靠长度归一化刷分
    if multi:
        pool = [b for b in pool if len((b.get("text") or "").strip()) >= 25] or pool
    n = max(1, len(pool))
    df: Counter = Counter()
    doc_toks: list[Counter] = []
    dlens: list[int] = []
    for b in pool:
        tc = Counter(tokenize(b.get("text", "")))
        doc_toks.append(tc)
        dlens.append(max(1, sum(tc.values())))
        for t in qset:
            if tc.get(t):
                df[t] += 1
    avgdl = sum(dlens) / n
    k1, bb = 1.2, 0.75
    phrase = _normalize(q)
    scored = []
    for b, tc, dl in zip(pool, doc_toks, dlens):
        s = 0.0
        hit = 0
        for t in qset:
            tf = tc.get(t, 0)
            if not tf:
                continue
            hit += 1
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            s += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - bb + bb * dl / avgdl))
        coverage = hit / len(qset)
        s += 2.2 * coverage
        if phrase and len(phrase) >= 4 and phrase in _normalize(b.get("text", "")):
            s += 2.0
            coverage = max(coverage, 0.8)
        if s <= 0:
            continue
        scored.append((round(s, 3), round(coverage, 2), b))
    # 多词查询先按“覆盖了多少个查询词”筛，剩下的才按分数排
    if multi:
        strong = [x for x in scored if x[1] >= 0.5]
        scored = strong or scored
    scored.sort(key=lambda x: (-x[1], -x[0]))
    out = []
    for s, cov, b in scored[:k]:
        out.append(dict(b, score=s, coverage=cov,
                        low_coverage=cov < 0.5, quote=_snippet(b.get("text", ""), q)))
    return out


def language_hint(query: str, blocks: list[dict]) -> dict | None:
    """中文问题 + 英文正文（或反之）时，明确告诉调用方：检索会对不上词，需要换语言的关键词。"""
    cjk = len(re.findall(r"[\u4e00-\u9fff]", query))
    latin = len(re.findall(r"[A-Za-z]", query))
    sample = " ".join((b.get("text") or "")[:400] for b in blocks[:40])
    doc_cjk = len(re.findall(r"[\u4e00-\u9fff]", sample))
    doc_latin = len(re.findall(r"[A-Za-z]", sample))
    if cjk > latin and doc_latin > 5 * max(1, doc_cjk):
        return {"query_language": "zh", "document_language": "en",
                "advice": "问题用中文、正文是英文：用正文里的英文术语（方法名/缩写）再查一次，"
                          "或先用 abstract 里的英文短语定位章节"}
    if latin > cjk and doc_cjk > 5 * max(1, doc_latin):
        return {"query_language": "en", "document_language": "zh",
                "advice": "问题用英文、正文是中文：把关键术语换成中文再查"}
    return None


def _snippet(text: str, query: str, width: int = 220) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    if len(t) <= width:
        return t
    anchor = None
    for term in [w for w in tokenize(query) if len(w) > 2]:
        pos = t.lower().find(term.lower())
        if pos >= 0:
            anchor = pos
            break
    if anchor is None:
        return t[:width] + "…"
    start = max(0, anchor - width // 3)
    return ("…" if start else "") + t[start:start + width] + "…"


def cite(block: dict) -> str:
    page = block.get("printed_page") or block.get("page")
    bbox = block.get("bbox") or []
    box = ",".join(str(round(v, 1)) for v in bbox) if bbox else "?"
    return f"p.{page} [{block.get('id')}] bbox={box}"
