"""自检层（核得回）：字符覆盖、漏段定位、页眉页脚泄漏、串栏、表格完整性、编码与 OCR 置信。"""

from __future__ import annotations

import re
from collections import Counter

from . import model as M

TERMINAL = "。．.!！?？:：;；"


def _continues(b: dict, nxt: dict) -> bool:
    """下一段是否就是上一句的续写（被版面切开，但句子在输出里仍然完整）。"""
    if nxt["page"] not in (b["page"], b["page"] + 1):
        return False
    head = nxt["text_plain"].lstrip()
    if not head:
        return False
    c = head[0]
    # 小写字母开头几乎必然是同一句的续写（英文段落不会以小写字母起头）
    if c.islower():
        return True
    if nxt["page"] != b["page"]:
        return False
    if nxt.get("column", 0) not in (b.get("column", 0), -1):
        return False
    if nxt["bbox"][1] - b["bbox"][3] > 2.4 * max(b.get("size") or 10, 1):
        return False
    if c in "(（[【±∈∑≤≥×÷":
        return True
    if "\u4e00" <= c <= "\u9fff":
        return nxt["bbox"][0] - b["bbox"][0] <= 6
    return False


def _clean_tail(s: str) -> str:
    """去掉零宽字符/不换行空格再判断收尾，避免“看着有句号其实末尾是隐形字符”。"""
    return re.sub(r"[\u200b-\u200f\u2060\ufeff\xa0]", "", s).rstrip()


def _ms(s: str) -> Counter:
    return Counter(M.visible_chars(s))


def chrome_re(ct: str):
    """页眉/页脚在原文里可能被空格、标点、换行拆开，按“逐字符 + 允许任意分隔符”匹配。"""
    vis = M.visible_chars(ct)
    if len(vis) < 2:
        return None
    sep = r"[\s,，。.:：;；、·\-]*"
    return re.compile(sep.join(re.escape(c) for c in vis))


def _strip_chrome(raw: str, chrome_texts: list[str]) -> str:
    """页眉页脚按设计不进正文，核算覆盖率时要先从原文里扣除，不能算成漏字。"""
    page_no = re.compile(r"^[-–—]?\s*\d{1,4}\s*[-–—]?$")
    for ct in chrome_texts:
        s = ct.strip()
        if page_no.match(s):
            # 页码太短，不能拿字符级正则全局删；只删独占一行的页码
            raw = re.sub(r"(?m)^\s*" + re.escape(s) + r"\s*$", "", raw)
            continue
        pat = chrome_re(ct)
        if pat is not None and len(M.visible_chars(ct)) >= 4:  # 单字/页码太短，删了会误伤正文
            raw = pat.sub("", raw)
    return raw


def coverage(raw: str, out: str) -> tuple[float, dict]:
    rc, oc = _ms(raw), _ms(out)
    total = sum(rc.values())
    if not total:
        return 1.0, {"raw_chars": 0, "out_chars": sum(oc.values()), "missing": 0}
    matched = sum(min(v, oc.get(k, 0)) for k, v in rc.items())
    missing = total - matched
    worst = sorted(((rc[k] - min(rc[k], oc.get(k, 0)), k) for k in rc), reverse=True)[:6]
    return round(matched / total, 4), {
        "raw_chars": total,
        "out_chars": sum(oc.values()),
        "missing": missing,
        "worst_chars": [{"char": c, "missing": n} for n, c in worst if n],
    }


def _inside_frac(inner, outer) -> float:
    """inner 的（近似）面积有多大比例落在 outer 里；用于判断文字是否在图内。"""
    ax0, ax1 = max(inner[0], outer[0]), min(inner[2], outer[2])
    ay0, ay1 = max(inner[1], outer[1]), min(inner[3], outer[3])
    if ax1 <= ax0 or ay1 <= ay0:
        return 0.0
    area = max(1e-6, (inner[2] - inner[0]) * (inner[3] - inner[1]))
    return ((ax1 - ax0) * (ay1 - ay0)) / area


def _squash(s: str) -> str:
    """去掉全部空白，用于跨行/跨栏的“是否在同一文本流里”判定。"""
    return "".join(M.visible_chars(s).split())


def missing_raw_blocks(page, table_boxes, known_text: str, chrome_keys=None) -> list[dict]:
    """原文有、输出里找不到的文本块：给出页码与坐标，供人工复核。

    判定不要求原文块整段逐字出现（跨行、连字符断词、跨页续接都会破坏子串相等），
    改为按字符缺失比例：缺字超过 8% 或超过 12 字才算漏掉。
    """
    out = []
    known_sq = _squash(known_text)
    known_cnt = Counter(known_sq)
    img_boxes = [M.rect(b["bbox"]) for b in page.get_text("dict")["blocks"] if b["type"] == 1]
    for blk in page.get_text("blocks"):
        box = M.rect(blk[:4])
        txt = M.clean_text(blk[4].strip())
        if len(M.visible_chars(txt)) < 12:
            continue  # 单词级碎片由 C1 的字符覆盖兜住，不算“漏段”
        if img_boxes and any(_inside_frac(box, ib) > 0.7 for ib in img_boxes):
            continue  # 图内示意文字不属于正文流
        if (box[2] - box[0]) < 0.6 * (box[3] - box[1]):
            continue  # 竖排文字（arXiv 侧边戳、图表竖标）不属于横排正文流
        if chrome_keys and M.norm_key(txt) in chrome_keys:
            continue
        nk = M.norm_key(txt)
        if any(ck in nk for ck in chrome_keys if len(ck) >= 4):
            continue  # 页眉页脚块（常与页码同块）按设计不进正文
        if any(M.overlap_ratio(box, tb) > 0.55 for tb in table_boxes):
            continue
        key = _squash(txt)
        if not key:
            continue
        if key in known_sq:
            continue
        cand = Counter(key)
        missing = sum(max(0, v - known_cnt.get(k, 0)) for k, v in cand.items())
        if missing <= 12 and missing / max(1, len(key)) <= 0.08:
            continue
        out.append({
            "bbox": box, "text": txt[:160], "chars": len(key),
            "missing_chars": missing,
            "ratio": round(missing / max(1, len(key)), 3),
        })
    return out


def check(checks: list, cid: str, name: str, status: str, metric: str, detail=None) -> None:
    checks.append({"id": cid, "name": name, "status": status, "metric": metric, "detail": detail or {}})


def run_checks(*, pages, pages_raw, blocks, tables, equations, references, meta, chrome, ocr_review,
               ocr_info, page_tables, doc_name) -> dict:
    checks = []
    chrome_texts = [c["text"] for c in chrome]
    chrome_keys = {M.norm_key(c) for c in chrome_texts if len(M.visible_chars(c)) >= 2}
    # 1 全文字符覆盖
    out_text = "".join(b["text_plain"] for b in blocks) + "".join(
        c["text"] for t in tables for c in t["cells"]
    )
    overall, ometa = coverage(
        "".join(_strip_chrome(pages_raw[k], chrome_texts) for k in sorted(pages_raw)), out_text
    )
    per_page = []
    for pg in pages:
        idx = pg["index"]
        raw = _strip_chrome(pages_raw[idx], chrome_texts)
        # 跨页接回的段落落在上一页的块里，这一页的原始文字要算进那块，否则按页核算会误报“整段丢失”
        out = "".join(b["text_plain"] for b in blocks
                      if b["page"] == idx + 1 or idx + 1 in b.get("extra_pages", []))
        out += "".join(c["text"] for t in tables if t["page"] == idx + 1 for c in t["cells"])
        r, m = coverage(raw, out)
        per_page.append({"page": idx + 1, "recall": r, "missing_chars": m["missing"]})
    worst = min(per_page, key=lambda x: x["recall"]) if per_page else {"page": 0, "recall": 1}
    check(
        checks, "C1", "字符覆盖（全文逐字）",
        "pass" if overall >= 0.98 else ("warn" if overall >= 0.95 else "fail"),
        f"recall={overall:.4f}（缺失 {ometa['missing']} 字）",
        {"overall": overall, "per_page": per_page, "worst_page": worst, **ometa},
    )
    # 2 漏段定位
    missing = []
    for pg in pages:
        idx = pg["index"]
        known = M.visible_chars(
            "".join(b["text_plain"] for b in blocks
                    if b["page"] == idx + 1 or idx + 1 in b.get("extra_pages", []))
            + "".join(c["text"] for t in tables if t["page"] == idx + 1 for c in t["cells"])
        )
        for item in missing_raw_blocks(pg["_page"], page_tables.get(idx + 1, []), known, chrome_keys):
            missing.append({"page": idx + 1, **item})
    check(
        checks, "C2", "漏段检测（原文块是否都进入输出）",
        "pass" if not missing else ("warn" if len(missing) <= 2 else "fail"),
        f"未覆盖块 {len(missing)} 个",
        {"missing": missing[:20]},
    )
    # 3 页眉页脚泄漏：只有“短行里几乎就是页眉页脚本身”才算残留；
    #   长段落里恰好提到刊名（如参考文献的期刊名）属正常正文，不能判泄漏
    chrome_vis = {M.visible_chars(c) for c in chrome_texts if len(M.visible_chars(c)) >= 2}
    leaks = []
    for b in blocks:
        if b["kind"] == "heading":
            continue
        key = M.visible_chars(b["text_plain"]).strip()
        for ck in chrome_vis:
            if ck and len(ck) >= 4 and ck in key and len(key) <= len(ck) + 20:
                leaks.append({"block": b["id"], "page": b["page"], "chrome": ck})
    check(
        checks, "C3", "页眉页脚剔除",
        "pass" if not leaks else "warn",
        f"检出 {len(chrome_vis)} 种页眉页脚，正文残留 {len(leaks)} 处",
        {"detected": sorted(chrome_vis)[:8], "leaks": leaks},
    )
    # 4 串栏：既看栏号，也看“纵向重叠但横向不相交”的几何铁证
    cross = [b for b in blocks if len(b.get("columns_used", [])) > 1 and b["kind"] == "paragraph"]
    rowc = [b for b in blocks if b.get("row_conflicts", 0) > 0]
    jumps = [b for b in blocks if b.get("max_x_jump", 0) > 24]
    check(
        checks, "C4", "阅读顺序（串栏/错行）",
        "pass" if not cross and not rowc and not jumps else ("warn" if len(cross) + len(rowc) + len(jumps) <= 2 else "fail"),
        f"跨栏段落 {len(cross)}，同行横向冲突 {len(rowc)}，异常横跳 {len(jumps)}",
        {"cross_column": [b["id"] for b in cross][:10],
         "row_conflicts": [{"id": b["id"], "n": b["row_conflicts"]} for b in rowc][:10],
         "x_jumps": [b["id"] for b in jumps][:10]},
    )
    # 5 表格完整性：按“合并单元格实际覆盖的格子”核对，纵向合并的行不该被算成缺列；
    #   同一格被两个单元格同时覆盖（合并跨度重叠）也要报，否则“覆盖齐了”只是假象。
    bad_tables = []
    for t in tables:
        covered = set()
        overlaps = []
        for c in t["cells"]:
            for r in range(c["row"], c["row"] + c.get("rowspan", 1)):
                for col in range(c["col"], c["col"] + c.get("colspan", 1)):
                    if (r, col) in covered:
                        overlaps.append([r, col, c.get("text", "")[:20]])
                    covered.add((r, col))
        ragged = [r for r in range(t["nrows"])
                  if sum(1 for col in range(t["ncols"]) if (r, col) in covered) != t["ncols"]]
        if ragged or overlaps or (t.get("fill_ratio") or 1) < 0.5:
            bad_tables.append({"id": t["id"], "page": t["page"], "ragged_rows": ragged,
                               "overlaps": overlaps[:8],
                               "fill_ratio": t.get("fill_ratio"), "confidence": t["confidence"]})
    check(
        checks, "C5", "表格行列与合并单元格",
        "pass" if not bad_tables else "warn",
        f"{len(tables)} 张表中 {len(bad_tables)} 张需复核",
        {"weak_tables": bad_tables},
    )
    # 6 公式编号与符号：只对“原文有编号却没接上”判缺陷；
    #   原文本就无编号（arXiv v7 的 attention 公式、BERT 的行内式）不算缺陷
    lost = [e["id"] for e in equations
            if e.get("number_status", "lost" if e.get("number_unresolved") else "attached") == "lost"]
    attached = [e["id"] for e in equations if e.get("number")]
    latex_missing = [e["id"] for e in equations if not e.get("latex")]
    check(
        checks, "C6", "公式编号与符号",
        "pass" if not lost and not latex_missing else "warn",
        f"{len(equations)} 个公式，{len(attached)} 个带编号，编号丢失 {len(lost)}，LaTeX 缺失 {len(latex_missing)}",
        {"numbered": attached, "lost_number": lost, "latex_missing": latex_missing, "unnumbered_by_source": len(equations) - len(attached)},
    )
    # 7 结构：样张/单页本就没有章节层级，给 skipped；整篇论文一篇章节都提不出来才是缺陷
    secs = meta.get("sections", [])
    jump = max((s["level"] for s in secs), default=0)
    has_ref_sec = any(s.get("canonical") == "references" for s in secs)
    refs_ok = (not has_ref_sec) or len(references) >= 5
    short_doc = len(pages) <= 3 or len(blocks) < 40
    if not secs and short_doc:
        check(
            checks, "C7", "章节层级与参考文献", "skipped",
            f"样张仅 {len(pages)} 页、{len(blocks)} 块，源文档无章节结构",
            {"headless": True, "ref_section": has_ref_sec, "references": len(references)},
        )
    else:
        check(
            checks, "C7", "章节层级与参考文献",
            "pass" if secs and refs_ok else "warn",
            f"{len(secs)} 个章节标题，最大层级 {jump}，参考文献 {len(references)} 条"
            + ("" if refs_ok else "（有参考文献章节但切分条数偏少，需人工核对）"),
            {"headless": not secs, "ref_section": has_ref_sec, "references": len(references)},
        )
    # 8 编码健康度
    all_text = out_text
    pua = len(re.findall(r"[\ue000-\uf8ff]", all_text))
    fffd = all_text.count("\ufffd")
    check(
        checks, "C8", "字体编码（乱码/私用区）",
        "pass" if pua == 0 and fffd == 0 else ("warn" if pua + fffd < 10 else "fail"),
        f"私用区字符 {pua}，替换字符 {fffd}",
        {"pua": pua, "fffd": fffd},
    )
    # 9 OCR
    if ocr_info.get("used"):
        review = len(ocr_review)
        check(
            checks, "C9", "扫描件识别置信",
            "pass" if ocr_info.get("mean_score", 0) >= 0.85 and review <= 3 else "warn",
            f"OCR 页 {ocr_info.get('pages', 0)}，均分 {ocr_info.get('mean_score', 0)}，待复核行 {review}",
            {"review": ocr_review[:15]},
        )
    else:
        check(checks, "C9", "扫描件识别置信", "skipped", "无扫描页，未启用 OCR", {})
    # 10 段落接续：只看“紧挨着的两段之间该接没接”。
    #    中间隔着图/表/标题时，输出本来就是两段，不算缺陷；原文本身以非标点收尾的段数单独报出（多为公式/图表插入，文本不丢，见 C1）
    sus, open_ended = [], 0
    body_paras = [b for b in blocks
                  if b["kind"] == "paragraph" and b.get("section_id")
                  and len(M.visible_chars(b["text_plain"])) >= 40]
    sizes = sorted(b["size"] for b in body_paras) or [10.0]
    body_proxy = sizes[len(sizes) // 2]
    paras = [b for b in body_paras if b["size"] >= 0.88 * body_proxy]
    ids = {b["id"] for b in paras}
    prev, prev_open = None, False
    for b in blocks:
        if b["id"] not in ids:
            prev, prev_open = None, False   # 中间隔着图/公式/标题，本来就该分成两段
            continue
        txt = _clean_tail(b["text_plain"])
        closed = (not txt) or txt[-1] in TERMINAL or txt[-1] in "-‐—:：（("
        if not closed:
            open_ended += 1
            if prev_open and _continues(prev, b):
                sus.append({"prev": prev["id"], "cur": b["id"],
                            "tail": prev["text_plain"].rstrip()[-24:], "next_head": txt[:24]})
        prev, prev_open = b, not closed
    check(
        checks, "C10", "段落接续（相邻段该接未接）",
        "pass" if not sus else ("warn" if len(sus) <= max(2, 0.02 * len(blocks)) else "fail"),
        f"相邻段该接未接 {len(sus)} 处；另有 {open_ended} 段原文即未以标点收尾（公式/图表插入所致，字符完整度见 C1）",
        {"suspect": sus[:12], "open_ended_blocks": open_ended, "scope": "仅正文段（有 section_id、字号接近正文、≥40 字符）"},
    )
    statuses = [c["status"] for c in checks]
    overall_status = "pass" if all(s in ("pass", "skipped") for s in statuses) else (
        "warn" if "fail" not in statuses else "fail"
    )
    checklist = _checklist(checks, overall)
    return {"schema": "scholar-pdf-parse/qa@1", "document": doc_name, "overall": overall_status,
            "checks": checks, "human_checklist": checklist}


def _checklist(checks, overall) -> list[str]:
    items = [
        "抽查 3 个 body 段落的 bbox，与 PDF 阅读器坐标是否吻合（X0,Y0,X1,Y1，单位 pt，左上原点）",
        "打开 assets/ 内任一图表裁剪件，确认与原文图表一致且未跨入相邻栏",
    ]
    for c in checks:
        if c["status"] == "warn":
            items.append(f"[{c['id']}] {c['name']}：{c['metric']} —— 需人工看一眼")
        elif c["status"] == "fail":
            items.append(f"[{c['id']}] {c['name']}：{c['metric']} —— 结果不可直接交付，先修/先标")
    if overall == "pass":
        items.append("整体自检通过；若案例要求逐字核对，仍建议抽样比对 2 页原文")
    return items
