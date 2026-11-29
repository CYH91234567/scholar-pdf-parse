"""语义层：标题/作者/摘要/关键词、章节树、图表题注关联、参考文献切分、脚注归档。"""

from __future__ import annotations

import re

from . import model as M, textnorm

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
    num = m.group("num").strip().replace("．", ".")
    rest = m.group("title").strip()
    if len(num) > 12 or not rest:
        return None, txt.strip()
    return num, rest


def _number_level(num: str | None) -> int | None:
    """按编号本身定层级：1 → 1，1.1 → 2，1.1.1 → 3；“（一）/一、”按一级处理。"""
    if not num:
        return None
    if re.match(r"^\d+\s*[.、]?\s*$", num) or re.match(r"^\d+$", num):
        return 1
    m = re.match(r"^(\d+(?:\.\d+)+)$", num)
    if m:
        return m.group(1).count(".") + 1
    if re.match(r"^[（(]", num) or re.match(r"^[一二三四五六七八九十]+[、.]", num):
        return 1
    if re.match(r"^[A-Z][.、)]$", num):
        return 1
    return None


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
        num_level = _number_level(num)
        if num_level:
            # 编号是最硬的证据：“2 Related Work”是二级标题的语义标签，但编号 2 就是一级
            level = num_level
        if level > cur_level + 1 and cur_level > 0:
            level = cur_level + 1
        if level < 1:
            level = 1
        rest = _strip_num(txt)[1] if num else txt
        full = f"{num} {rest}".strip() if num else rest
        sec = {
            "id": f"SEC{len(sections) + 1}",
            "level": level,
            "title": rest,
            "numbering": num,
            "full_title": full,
            "canonical": canon,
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
        b["heading"] = {"level": level, "numbering": num, "title": rest,
                        "full_title": full, "canonical": canon}
        b["text_plain"] = full
        b["text"] = full
        b["section_id"] = sec["id"]
    for sec in sections:
        sec["path"] = [p["full_title"] for p in _ancestors(sec, sections)]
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
        m = CAPTION.match(txt)
        if not m:
            # 题注被图内标签粘在段首（如“铺层方向图 7 … Fig. 7 …”）：短标签丢掉，题注拆出来
            hit = re.search(r"(?:图|表|Fig\.?|Table)\s*[0-9]+", txt)
            if hit and hit.start() > 0 and len(txt[: hit.start()].strip()) <= 12 and \
                    re.search(r"(?:Fig\.?|Table|图|表)\s*[0-9]+", txt[hit.start() + 1:], re.I):
                b["caption_prefix"] = txt[: hit.start()].strip()
                b["text_plain"] = txt[hit.start():].strip()
                txt = b["text_plain"]
                m = CAPTION.match(txt)
        if m:
            b["kind"] = "caption"
            b["caption_for"] = "table" if re.match(r"^\s*(表|Table|TABLE|Tab\.)", txt) else "figure"
            b["label"] = m.group().strip()
            caps.append(b)
    return caps


def associate_captions(blocks: list[dict], page_heights: dict | None = None) -> list[str]:
    """把题注挂到最近且方位合理的表格/图像上：表题在上、图题在下，反方位给惩罚。"""
    page_heights = page_heights or {}
    linked = []
    objs = [b for b in blocks if b["kind"] in ("table", "figure")]
    table_seq = {ob["id"]: i + 1 for i, ob in enumerate([b for b in blocks if b["kind"] == "table"])}
    for cap in [b for b in blocks if b["kind"] == "caption"]:
        want = cap["caption_for"]
        m = re.match(r"^\s*(?:表|Table|Tab\.?)\s*([0-9]+)", cap.get("text_plain", ""), re.I)
        cap_num = int(m.group(1)) if m else None
        best, best_cost, best_dist = None, 1e9, 1e9
        for ob in objs:
            if ob["page"] != cap["page"] or ob["kind"] != want:
                continue
            # 横向要有实际重叠，避免把上一栏的图注挂到下一栏的图上
            ox = min(cap["bbox"][2], ob["bbox"][2]) - max(cap["bbox"][0], ob["bbox"][0])
            min_w = min(M.width(cap["bbox"]), M.width(ob["bbox"])) or 1.0
            if ox / min_w < 0.15:
                continue
            cap_above = ob["bbox"][1] - cap["bbox"][3]   # >0：题注在对象上方
            cap_below = cap["bbox"][1] - ob["bbox"][3]   # >0：题注在对象下方
            cand = [(cap_above, "above"), (cap_below, "below")]
            cand = [(d, s) for d, s in cand if d > -40]
            if not cand:
                continue
            dist, side = min(cand)
            prefer = "above" if want == "table" else "below"
            cost = dist + (0 if side == prefer else 35)
            # 表题优先挂到序号一致的表，避免“表 2”的题注挂到相邻的表 3 上
            if want == "table" and cap_num is not None and table_seq.get(ob["id"]) != cap_num:
                cost += 45
            if cost > 190:
                continue
            if cost < best_cost:
                best, best_cost, best_dist = ob, cost, dist
        if best:
            cap["attached_to"] = best["id"]
            cap["attached_side"] = "above" if cap["bbox"][1] <= best["bbox"][1] else "below"
            # 一张图可能被 PDF 拆成多个位图碎片（左右两个面板、上下两半）：同一题注一并挂上
            group = []
            for ob in objs if want == "figure" else []:
                if ob["page"] != cap["page"] or ob["kind"] != want:
                    continue
                ox = min(cap["bbox"][2], ob["bbox"][2]) - max(cap["bbox"][0], ob["bbox"][0])
                min_w = min(M.width(cap["bbox"]), M.width(ob["bbox"])) or 1.0
                if ox / min_w < 0.15:
                    continue
                cap_above = ob["bbox"][1] - cap["bbox"][3]
                cap_below = cap["bbox"][1] - ob["bbox"][3]
                cand = [(d, s) for d, s in ((cap_above, "above"), (cap_below, "below")) if d > -40]
                if not cand:
                    continue
                dist, side = min(cand)
                if side == cap["attached_side"] and dist <= best_dist + 24:
                    group.append(ob)
            for ob in group or [best]:
                ob["caption"] = cap["text_plain"].strip()
                ob["caption_block"] = cap["id"]
            cap["attached_ids"] = [ob["id"] for ob in group] or [best["id"]]
            linked.append(cap["id"])
    # 同一图的上下多个位图面板：题注只印在最后一联，邻近无题注面板共享同一题注。
    # 只扫同页、横向重叠 ≥50%、竖直间距 ≤60pt，且两者之间没有别的题注/正文块。
    for cap in [b for b in blocks if b["kind"] == "caption" and b.get("attached_to")]:
        base_ids = cap.get("attached_ids") or [cap["attached_to"]]
        changed = True
        while changed:
            changed = False
            for fid in list(base_ids):
                base = next((o for o in objs if o["id"] == fid), None)
                if base is None:
                    continue
                for ob in objs:
                    if ob["id"] in base_ids or ob.get("caption") or ob["page"] != base["page"]:
                        continue
                    ox = min(cap["bbox"][2], ob["bbox"][2]) - max(cap["bbox"][0], ob["bbox"][0])
                    if ox / (min(M.width(cap["bbox"]), M.width(ob["bbox"])) or 1.0) < 0.5:
                        continue
                    gap = base["bbox"][1] - ob["bbox"][3] if ob["bbox"][1] < base["bbox"][1] \
                        else ob["bbox"][1] - base["bbox"][3]
                    if gap < -6 or gap > 60:
                        continue
                    lo, hi = sorted((base["bbox"][1], ob["bbox"][1]))
                    blocked = any(
                        c["page"] == base["page"] and lo <= c["bbox"][1] <= hi
                        and min(cap["bbox"][2], c["bbox"][2]) - max(cap["bbox"][0], c["bbox"][0]) > 0
                        for c in blocks if c["kind"] == "caption" and c["id"] != cap["id"]
                    )
                    if blocked:
                        continue
                    ob["caption"] = cap["text_plain"].strip()
                    ob["caption_block"] = cap["id"]
                    ob["panel_of"] = base["id"]
                    base_ids.append(ob["id"])
                    changed = True
        if len(base_ids) > 1:
            cap["attached_ids"] = base_ids
    # 整页只有一条图题时，题注上方所有水平落在题注范围内的位图都是同一张图的面板
    #（BERT 图 4 的 4 个任务示意图、Attention 图 2 的左右两联）。表题不走这条。
    for cap in [b for b in blocks if b["kind"] == "caption" and b.get("attached_to")]:
        if cap.get("caption_for") != "figure":
            continue
        caps_page = [c for c in blocks if c["kind"] == "caption" and c["page"] == cap["page"]
                     and c.get("caption_for") == "figure"]
        if len(caps_page) != 1:
            continue
        ph = page_heights.get(cap["page"], 842.0)
        for ob in objs:
            if ob["kind"] != "figure" or ob["page"] != cap["page"] or ob.get("caption"):
                continue
            if ob["bbox"][3] > cap["bbox"][1] + 8:
                continue
            ox = min(cap["bbox"][2], ob["bbox"][2]) - max(cap["bbox"][0], ob["bbox"][0])
            if ox / (min(M.width(cap["bbox"]), M.width(ob["bbox"])) or 1.0) < 0.2:
                continue
            if cap["bbox"][1] - ob["bbox"][3] > 1.15 * ph:
                continue
            ob["caption"] = cap["text_plain"].strip()
            ob["caption_block"] = cap["id"]
            ob.setdefault("panel_of", cap.get("attached_to"))
            if ob["id"] not in cap["attached_ids"]:
                cap["attached_ids"].append(ob["id"])
    return linked


def _is_bio(t: str) -> bool:
    """作者简介/通讯信息，不是文献条目。"""
    return bool(re.search(
        r"(获.{0,14}(学士|硕士|博士)学位|研究方向|硕士研究生|博士研究生|副教授|通信作者|E-?mail)", t
    )) and len(t) > 30


def _is_continuation(t: str) -> bool:
    """像不像上一条文献的续行：小写/汉字开头、没有年份、不是新条目的样子。"""
    if not t:
        return False
    if re.search(r"(?:19|20)\d{2}", t) and len(t) > 90:
        return False
    head = t[:1]
    return head.islower() or bool(M.CJK_RE.match(head)) or head in ",.;:）)】"


def _ref_markers(txt: str, last_n: int):
    """参考文献条目标记：优先 [1] 括号式；否则按“编号连续递增”认裸编号（1 作者…）。

    返回 {n, marker, start, end, style}；marker 只保留编号本身，不能把上一条的右括号带进来。
    """
    out = []
    starts = list(re.finditer(r"[\[［]\s*(\d{1,3})\s*[\]］]", txt))
    if starts:
        for m in starts:
            out.append({"n": int(m.group(1)), "marker": f"[{m.group(1)}]",
                        "start": m.start(), "end": m.end(), "style": "bracket"})
        return out
    cands = list(re.finditer(
        r"(?:^|[\]）)]\s|\n|\s)(\d{1,3})\s+"
        r"(?=(?:[A-Z\u4e00-\u9fa5(（]|(?:de|van|von|der|den|la|le|del|di|da)\s+[A-Z]))",
        txt,
    ))
    keep, prev = [], last_n
    for m in cands:
        n = int(m.group(1))
        if n > prev:
            keep.append({"n": n, "marker": m.group(1),
                         "start": m.start(1), "end": m.end(), "style": "bare"})
            prev = n
    return keep


YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
ARXIV_RE = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5})(?:v\d+)?", re.I)


def _ref_fields(text: str) -> dict:
    out = {}
    years = [int(y) for y in YEAR_RE.findall(text)]
    if years:
        # 取最可能的出版年：优先 1950 年之后且不是页码的 4 位数
        out["year"] = min(years, key=lambda y: abs(y - 2015))
    m = DOI_RE.search(text)
    if m:
        out["doi"] = m.group().rstrip(".,;")
    m = ARXIV_RE.search(text)
    if m:
        out["arxiv"] = m.group(1)
    return out


def split_references(blocks: list[dict], lang: str) -> list[dict]:
    """把参考文献段落按编号切分成条目，保留页码与 bbox 归属。

    编号跨块连续（上一个块末尾是 35，下一个块从 36 起），所以要带着 last_n 逐块推进；
    没有编号的块视为上一条的续行并回，避免整段丢失。
    """
    entries = []
    last_n = 0
    in_refs = False
    misses = 0
    pending = 0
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
        t = txt.strip()
        # 编号单独占一行/一块（分栏页常见）：先记下，下一条把它当条目号
        if re.fullmatch(r"[\[［]?\d{1,3}[\]］]?", t):
            pending = int(re.sub(r"\D", "", t))
            b["kind"] = "reference_group"
            continue
        starts = _ref_markers(txt, last_n)
        if pending and not starts:
            starts = [{"n": pending, "marker": str(pending), "start": 0, "end": 0, "style": "bare"}]
            pending = 0
        if not starts:
            # 已进入编号制文献表（last_n>0）：没有编号的块一律是上一条的续行，
            # 不能再造一条 marker=None 的“伪条目”，否则它会把下一条的编号吃掉。
            if last_n > 0:
                if _is_bio(t):
                    in_refs = False
                    continue
                if entries:
                    entries[-1]["text"] = textnorm.normalize(entries[-1]["text"] + " " + t)
                    entries[-1]["continued"] = True
                continue
            # 无编号文献表（ACL/作者-年份式）：一个块即一条，续行（小写开头/无年份）并回上条
            t = txt.strip()
            if _is_bio(t):
                in_refs = False
                continue
            looks_entry = bool(t) and (t[:1].isupper() or M.CJK_RE.match(t[:1])) \
                and bool(re.search(r"(?:19|20)\d{2}", t)) and len(t) >= 24
            if looks_entry:
                entries.append({
                    "n": len(entries) + 1, "marker": None, "text": t,
                    "page": b["page"], "bbox": b["bbox"], "block_id": b["id"],
                    "offset_in_block": 0, "unnumbered": True,
                    **_ref_fields(t),
                })
                b["kind"] = "reference_group"
                misses = 0
            elif entries and _is_continuation(t) and not entries[-1]["text"].endswith(("。", ".")):
                entries[-1]["text"] = textnorm.normalize(entries[-1]["text"] + " " + t)
                entries[-1]["continued"] = True
                misses = 0
            else:
                misses += 1
                if misses >= 3:
                    in_refs = False  # 连续没有“像文献”的块，说明文献表已结束（后面是附录/图表文字）
            continue
        misses = 0
        b["kind"] = "reference_group"
        for i, mk in enumerate(starts):
            end = starts[i + 1]["start"] if i + 1 < len(starts) else len(txt)
            body = txt[mk["end"] : end].strip()
            last_n = mk["n"]
            if entries and entries[-1].get("marker") and entries[-1]["n"] == last_n and body:
                # 同一编号被拆成两块（跨栏/跨页），并回上一条
                entries[-1]["text"] = textnorm.normalize(entries[-1]["text"] + " " + body)
                entries[-1].setdefault("continued", True)
                continue
            entries.append(
                {
                    "n": last_n,
                    "marker": mk["marker"],
                    "marker_style": mk["style"],
                    "text": body,
                    "page": b["page"],
                    "bbox": b["bbox"],
                    "block_id": b["id"],
                    "offset_in_block": mk["start"],
                    **_ref_fields(body),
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
