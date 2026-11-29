"""语义层：标题/作者/摘要/关键词、章节树、图表题注关联、参考文献切分、脚注归档。"""

from __future__ import annotations

import re

from . import model as M

NUM_HEAD = re.compile(
    r"^(?P<num>(?:\d+|[一二三四五六七八九十]+)(?:[.．]\d+)*[.．、]?|[（(][一二三四五六七八九十\d]+[）)]|[IVX]+[.、])\s*(?P<title>.*)$"
)
CAPTION = re.compile(
    r"^\s*(?:(?:Fig(?:ure)?|FIG(?:URE)?)\.?\s*[0-9]+[A-Za-z]?|TABLE\s+[IVX\d]+|Tab\.\s*[0-9]+"
    r"|表\s*[0-9]+|图\s*[0-9]+|附图\s*[0-9]+|附表\s*[0-9]+)",
    re.I,
)
DOI_RE = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
ABSTRACT_START = re.compile(r"^\s*(摘\s*要|Abstract|ABSTRACT|摘　要)\s*[：:\-—]?\s*", re.I)
KEYWORD_START = re.compile(r"^\s*(关\s*键\s*词|关键字|Keywords?|Key\s*words?|索引词)\s*[：:\-—]?\s*", re.I)
REF_HEAD = re.compile(r"^\s*(参\s*考\s*文\s*献|References|REFERENCES|Bibliography|参考文献)\s*$", re.I)

KNOWN = [
    (re.compile(r"^(摘\s*要|Abstract)$", re.I), "abstract", 1),
    (re.compile(r"^(关\s*键\s*词|Keywords?|Key\s*words?)$", re.I), "keywords", 1),
    (re.compile(r"^(引\s*言|前言|Introduction|INTRODUCTION)$", re.I), "introduction", 1),
    (re.compile(r"^(相关工作|相关研究|Related\s+Work|Related\s+Work\s+and\s+Background)$", re.I), "related_work", 2),
    (re.compile(r"^(背\s*景|Background)$", re.I), "background", 2),
    (re.compile(r"^(方\s*法|方法学|Method|Methods|Methodology|Approach|模型与方法|Method\s+Overview)$", re.I), "method", 1),
    (re.compile(r"^(实\s*验|Experiments?|Experimental\s+Setup|实验设置|实验与分析)$", re.I), "experiment", 1),
    (re.compile(r"^(结\s*果|Results?|结果与分析|Results?\s+and\s+Discussion)$", re.I), "results", 1),
    (re.compile(r"^(讨\s*论|Discussion)$", re.I), "discussion", 1),
    (re.compile(r"^(结\s*论|Conclusions?|总结|Concluding\s+Remarks)$", re.I), "conclusion", 1),
    (re.compile(r"^(参\s*考\s*文\s*献|References|Bibliography)$", re.I), "references", 1),
    (re.compile(r"^(致\s*谢|Acknowledg(e)?ments?)$", re.I), "acknowledgements", 1),
    (re.compile(r"^(附\s*录|Appendix|Appendices)$", re.I), "appendix", 1),
]
HEADING_TERMINAL = ".。，,；;、"


def _strip_num(txt: str):
    m = NUM_HEAD.match(txt.strip())
    if not m:
        return None, txt.strip()
    num = m.group("num").strip()
    rest = m.group("title").strip()
    if len(num) > 12 or not rest:
        return None, txt.strip()
    return num, rest


def heading_candidate(unit: dict, body_size: float) -> bool:
    txt = unit.get("text_plain", unit["text"]).strip()
    if not txt or len(txt) > 110:
        return False
    if CAPTION.match(txt):
        return False
    if txt.endswith(tuple(HEADING_TERMINAL)) and not re.match(r"^\d+(\.\d+)*\s", txt):
        return False
    if any(re.match(rx, _strip_num(txt)[1]) for rx, _, _ in KNOWN):
        return True
    if REF_HEAD.match(txt):
        return True
    big = unit.get("size", body_size) >= body_size * 1.15
    bolder = unit.get("bold") and unit.get("size", body_size) >= body_size - 0.3
    num, rest = _strip_num(txt)
    if num and rest and len(rest) <= 60 and (big or bolder):
        return True
    return bool(big and len(txt) <= 60 and not re.search(r"[，,；;、]", txt))


def heading_meta(txt: str, body_size: float, size: float, size_rank: dict):
    """返回 (canonical, level, numbering)。"""
    num, rest = _strip_num(txt)
    for rx, canon, lvl in KNOWN:
        if rx.match(rest) or rx.match(txt.strip()):
            level = lvl
            if num:
                depth = num.count(".") + 1
                if depth > lvl:
                    level = depth
            return canon, level, num
    level = size_rank.get(round(size * 2) / 2)
    if num:
        depth = num.count(".") + (1 if re.match(r"[（(]", num) else 0) + 1
        depth = num.count(".") + 1 if re.match(r"\d", num) else 1
        level = max(level or 1, depth)
    return None, level or 1, num


def build_sections(blocks: list[dict], body_size: float):
    """按阅读顺序建立章节树；返回 (sections, 是否找到参考文献)。"""
    cand = [b for b in blocks if b["kind"] == "paragraph" and heading_candidate(b, body_size)]
    sizes = sorted({round(b["size"] * 2) / 2 for b in cand}, reverse=True)
    size_rank = {s: min(i + 1, 3) for i, s in enumerate(sizes)}
    sections = []
    cur_level = 0
    stack = []
    for b in blocks:
        if b["kind"] != "paragraph":
            continue
        if not heading_candidate(b, body_size):
            continue
        txt = b["text_plain"].strip()
        canon, level, num = heading_meta(txt, body_size, b["size"], size_rank)
        if level > cur_level + 1 and cur_level > 0:
            level = cur_level + 1
        if level < 1:
            level = 1
        title = txt if not num else txt
        sec = {
            "id": f"SEC{len(sections) + 1}",
            "level": level,
            "title": title,
            "canonical": canon,
            "numbering": num,
            "page": b["page"],
            "bbox": b["bbox"],
            "block_id": b["id"],
            "parent": None,
        }
        while stack and stack[-1]["level"] >= level:
            stack.pop()
        if stack:
            sec["parent"] = stack[-1]["id"]
        stack.append(sec)
        sections.append(sec)
        cur_level = level
        b["kind"] = "heading"
        b["heading"] = {"level": level, "numbering": num, "canonical": canon}
        b["section_id"] = sec["id"]
    for sec in sections:
        sec["path"] = [p["title"] for p in _ancestors(sec, sections)]
    return sections, any(s["canonical"] == "references" for s in sections)


def _ancestors(sec, sections):
    by_id = {s["id"]: s for s in sections}
    chain = []
    pid = sec.get("parent")
    while pid:
        parent = by_id.get(pid)
        if not parent:
            break
        chain.append(parent)
        pid = parent.get("parent")
    return list(reversed(chain)) + [sec]


def assign_sections(blocks: list[dict], sections: list[dict]):
    cur = None
    for b in blocks:
        if b["kind"] == "heading":
            cur = b.get("section_id")
        elif b["kind"] in ("paragraph", "equation", "table", "figure", "caption", "reference", "list"):
            b["section_id"] = cur


def detect_meta(blocks: list[dict], body_size: float) -> dict:
    meta = {
        "title": None, "authors": None, "affiliations": None,
        "abstract": None, "keywords": None, "doi": None,
        "title_block": None,
    }
    p1 = [b for b in blocks if b["page"] == 1 and b["kind"] == "paragraph"]
    if not p1:
        return meta
    # 标题：前 6 块中字号最大且显著大于正文者；纯数字/日期/编号不算标题（arXiv 侧边戳、页码常是单独大块）
    def _title_ok(t: str) -> bool:
        t = t.strip()
        if len(t) < 6 or re.fullmatch(r"[\d\W_]+", t):
            return False
        if re.fullmatch(r"(19|20)\d{2}\s*年?", t) or re.match(r"^(?i:arxiv|doi|issn)", t):
            return False
        if "@" in t or "*" in t or "∗" in t:
            return False  # 带通讯/单位标记的是作者行，不是题名
        cjk = sum(1 for ch in t if "\u4e00" <= ch <= "\u9fff")
        if cjk >= 4:
            return True  # 中文题名没有词分隔，按字数判定
        words = len(t.split())
        return 2 <= words <= 16

    best = None
    for b in p1[:8]:
        if b["size"] >= body_size * 1.25 and _title_ok(b["text_plain"]):
            if best is None or b["size"] > best["size"]:
                best = b
    if best is None:
        cands = [b for b in p1[:8] if _title_ok(b["text_plain"])]
        if cands:
            best = max(cands, key=lambda b: b["size"])
    if best:
        meta["title"] = best["text_plain"].strip()
        meta["title_block"] = best["id"]
        best["kind"] = "title"
        idx = p1.index(best)
        followers = p1[idx + 1 : idx + 4]
        auth = next(
            (b for b in followers
             if len(b["text_plain"]) <= 160 and b["size"] >= body_size - 0.2
             and not ABSTRACT_START.match(b["text_plain"]) and not CAPTION.match(b["text_plain"])
             and not KEYWORD_START.match(b["text_plain"])
             and not b["text_plain"].strip().endswith(("。", "."))),
            None,
        )
        if auth:
            # 作者行常被单位上标数字拆成多块，同一基线上的块要合起来才算完整署名
            row = []
            for b in p1:
                if b is auth or b["kind"] not in ("paragraph", "heading", "authors"):
                    continue
                if abs(M.cy(b["bbox"]) - M.cy(auth["bbox"])) > 0.55 * M.height(auth["bbox"]) + 2:
                    continue
                if b["bbox"][2] <= auth["bbox"][0] + 2 or b["bbox"][0] >= auth["bbox"][2] - 2:
                    row.append(b)
            names = "    ".join([b["text_plain"].strip() for b in sorted(row + [auth], key=lambda x: x["bbox"][0])])
            meta["authors"] = names.strip() or auth["text_plain"].strip()
            for b in row:
                b["kind"] = "authors"
            auth["kind"] = "authors"
            ai = p1.index(auth)
            aff = next(
                (b for b in p1[ai + 1 : ai + 3]
                 if re.search(r"(大学|学院|研究所|实验室|系|University|Institute|Department|Laboratory|@|E-mail)", b["text_plain"])),
                None,
            )
            if aff:
                meta["affiliations"] = aff["text_plain"].strip()
                aff["kind"] = "affiliation"
    # 题头单独成块（“Abstract”一种一行）时，摘要正文在其下一块
    if meta["abstract"] is None:
        idx = next((i for i, b in enumerate(blocks)
                    if b["kind"] == "paragraph"
                    and re.fullmatch(r"(Abstract|ABSTRACT|摘\s*要)", b["text_plain"].strip())), None)
        nxt = blocks[idx + 1] if idx is not None and idx + 1 < len(blocks) else None
        if nxt and nxt["kind"] == "paragraph" and len(nxt["text_plain"]) > 60:
            meta["abstract"] = nxt["text_plain"].strip()
            meta["abstract_block"] = nxt["id"]
            blocks[idx]["kind"] = "heading"
            nxt["kind"] = "abstract"
    for b in blocks:
        if b["kind"] != "paragraph":
            continue
        if ABSTRACT_START.match(b["text_plain"]) and meta["abstract"] is None:
            b["value"] = ABSTRACT_START.sub("", b["text_plain"]).strip()
            meta["abstract"] = b["value"]
            meta["abstract_block"] = b["id"]
            b["kind"] = "abstract"
            b["canonical"] = "abstract"
        elif KEYWORD_START.match(b["text_plain"]) and meta["keywords"] is None:
            b["value"] = KEYWORD_START.sub("", b["text_plain"]).strip()
            meta["keywords"] = b["value"]
            meta["keywords_block"] = b["id"]
            b["kind"] = "keywords"
            b["canonical"] = "keywords"
        if meta["doi"] is None:
            m = DOI_RE.search(b["text_plain"])
            if m:
                meta["doi"] = m.group().rstrip(".,;")
    return meta


def find_captions(blocks: list[dict]) -> list[dict]:
    caps = []
    for b in blocks:
        if b["kind"] != "paragraph":
            continue
        txt = b["text_plain"].strip()
        if CAPTION.match(txt):
            b["kind"] = "caption"
            b["caption_for"] = "table" if re.match(r"^\s*(表|Table|TABLE|Tab\.)", txt) else "figure"
            b["label"] = CAPTION.match(txt).group().strip()
            caps.append(b)
    return caps


def associate_captions(blocks: list[dict]) -> list[str]:
    """把题注挂到最近且方位合理的表格/图像上：表题在上、图题在下，反方位给惩罚。"""
    linked = []
    objs = [b for b in blocks if b["kind"] in ("table", "figure")]
    for cap in [b for b in blocks if b["kind"] == "caption"]:
        want = cap["caption_for"]
        best, best_cost = None, 1e9
        for ob in objs:
            if ob["page"] != cap["page"] or ob["kind"] != want:
                continue
            above = cap["bbox"][1] - ob["bbox"][3]   # >0：题注在对象上方
            below = ob["bbox"][1] - cap["bbox"][3]   # >0：题注在对象下方
            cand = [(above, "above"), (below, "below")]
            cand = [(d, s) for d, s in cand if d > -8]
            if not cand:
                continue
            dist, side = min(cand)
            prefer = "above" if want == "table" else "below"
            cost = dist + (0 if side == prefer else 28)
            if cost > 130:
                continue
            if cost < best_cost:
                best, best_cost = ob, cost
        if best:
            cap["attached_to"] = best["id"]
            cap["attached_side"] = "above" if cap["bbox"][1] <= best["bbox"][1] else "below"
            best["caption"] = cap["text_plain"].strip()
            best["caption_block"] = cap["id"]
            linked.append(cap["id"])
    return linked


def _is_continuation(t: str) -> bool:
    """像不像上一条文献的续行：小写/汉字开头、没有年份、不是新条目的样子。"""
    if not t:
        return False
    if re.search(r"(?:19|20)\d{2}", t) and len(t) > 90:
        return False
    head = t[:1]
    return head.islower() or bool(M.CJK_RE.match(head)) or head in ",.;:）)】"


def _ref_markers(txt: str, last_n: int):
    """参考文献条目标记：优先 [1] 括号式；否则按“编号连续递增”认裸编号（1 作者…）。"""
    starts = list(re.finditer(r"[\[［]\s*(\d{1,3})\s*[\]］]", txt))
    if starts:
        return starts
    cands = list(re.finditer(r"(?:^|[\]）)]\s|\s)(\d{1,3})\s+(?=[A-Z\u4e00-\u9fa5(（])", txt))
    keep, prev = [], last_n
    for m in cands:
        n = int(m.group(1))
        if n > prev:
            keep.append(m)
            prev = n
    return keep


def split_references(blocks: list[dict], lang: str) -> list[dict]:
    """把参考文献段落按编号切分成条目，保留页码与 bbox 归属。

    编号跨块连续（上一个块末尾是 35，下一个块从 36 起），所以要带着 last_n 逐块推进；
    没有编号的块视为上一条的续行并回，避免整段丢失。
    """
    entries = []
    last_n = 0
    in_refs = False
    misses = 0
    for b in blocks:
        canon = (b.get("heading") or {}).get("canonical") if b.get("heading") else None
        if canon == "references":
            in_refs = True
            misses = 0
            continue
        if in_refs and canon != "references" and (b["kind"] == "heading" or canon in ("appendix", "acknowledgements")):
            in_refs = False  # 参考文献之后又出现任何章节标题（附录/正文）就收工
            continue
        if not in_refs or b["kind"] != "paragraph":
            continue
        txt = b["text_plain"]
        starts = _ref_markers(txt, last_n)
        if not starts:
            # 无编号文献表（ACL/作者-年份式）：一个块即一条，续行（小写开头/无年份）并回上条
            t = txt.strip()
            looks_entry = bool(t) and (t[:1].isupper() or M.CJK_RE.match(t[:1])) \
                and bool(re.search(r"(?:19|20)\d{2}", t)) and len(t) >= 24
            if looks_entry:
                entries.append({
                    "n": len(entries) + 1, "marker": None, "text": t,
                    "page": b["page"], "bbox": b["bbox"], "block_id": b["id"],
                    "offset_in_block": 0, "unnumbered": True,
                })
                b["kind"] = "reference_group"
                misses = 0
            elif entries and _is_continuation(t) and not entries[-1]["text"].endswith(("。", ".")):
                entries[-1]["text"] = (entries[-1]["text"] + " " + t).strip()
                entries[-1]["continued"] = True
                misses = 0
            else:
                misses += 1
                if misses >= 3:
                    in_refs = False  # 连续没有“像文献”的块，说明文献表已结束（后面是附录/图表文字）
            continue
        misses = 0
        b["kind"] = "reference_group"
        for i, m in enumerate(starts):
            end = starts[i + 1].start() if i + 1 < len(starts) else len(txt)
            body = txt[m.end() : end].strip()
            last_n = int(m.group(1))
            entries.append(
                {
                    "n": last_n,
                    "marker": m.group().strip(),
                    "text": body,
                    "page": b["page"],
                    "bbox": b["bbox"],
                    "block_id": b["id"],
                    "offset_in_block": m.start(),
                }
            )
    return entries


def _section_is_refs(block, blocks) -> bool:
    return block.get("section_refs") is True


def collect_footnotes(blocks: list[dict]) -> list[dict]:
    out = []
    for b in blocks:
        if b["kind"] == "footnote":
            out.append(
                {
                    "page": b["page"],
                    "bbox": b["bbox"],
                    "text": b["text_plain"],
                    "block_id": b["id"],
                }
            )
    return out
