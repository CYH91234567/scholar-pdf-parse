"""Per-unit verification: numbers, citations, refs, formulas, negation, hedges,
terms, table headers, residue, length, duplicates, uncertainty markers."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from . import glossary as G
from . import util

HARD_CODES = {
    "MISSING_TARGET", "EMPTY_TARGET", "NUMBER_MISSING", "NUMBER_WORD_MISSING",
    "CITATION_MISSING", "AUTHOR_YEAR_MISSING", "REF_MISMATCH", "MATH_MISSING",
    "EQ_MISMATCH", "NEGATION_MISSING", "ONLY_MISSING", "HEADING_NUM_MISSING",
    "CAPTION_LABEL_MISSING", "TABLE_HEADER_BAD", "TERM_FORBIDDEN", "UNSURE_UNPAIRED",
}

NEG_EN = re.compile(r"\b(not|no|never|none|neither|nor|without|exclud(?:e|es|ed|ing)|unless|"
                   r"cannot|can't|fail(?:s|ed)?\s+to|preclud(?:e|es|ed|ing)|"
                   r"lack(?:s|ed)?|absent)\b", re.I)
# `except` / `rather than` / `instead of` are exception or replacement
# relations, not pure negation; treating them as negation creates false
# NEGATION_MISSING when the target renders the relation as 除…外 / 与其.

# `无` alone is not a negator: it also occurs in compounds such as 无关/无监督.
NEG_ZH = re.compile(r"(不能|不会|不是|不再|不可|不具|不包括|不采用|不需要|不够|无法|未能|没有|并非|"
                    r"除非|排除|缺少|缺乏|未(?:能|曾|被|予|见|知|经)|无(?:法|从|须|需))")
NEG_ZH_IDIOM = re.compile(r"(必不可少|不可或缺)")
# The bare 不 is kept only as a last-resort sentential negator.  Common
# non-negating compounds (不同/不断/不仅/不过/不变/无关 ...) must not count.
NEG_ZH_TGT = re.compile(r"(不能|不会|不是|不再|不可|不具|不包括|不采用|不需要|不够|无法|未能|没有|并非|"
                        r"除非|排除|缺少|缺乏|未(?:能|曾|被|予|见|知|经)|无(?:法|从|须|需)|"
                        r"不(?!同|断|仅|过|久|但|管|论|知|觉|少|如|妨|得已|变|确|到|必))")
ONLY_EN = re.compile(r"\b(only|solely|merely|exclusively)\b", re.I)
ONLY_ZH = re.compile(r"(仅|只(?:有)?|唯一|才|纯粹)")
HEDGE_EN = re.compile(r"\b(may|might|could|should|suggest(?:s|ed)?|indicat(?:e|es|ed)|likely|probably|"
                      r"typically|usually|generally|often|tend(?:s)?\s+to|appear(?:s)?\s+to|hypothesi[sz](?:e|es|ed))\b", re.I)
HEDGE_ZH = re.compile(r"(可能|或许|也许|应当|应该|不应|提示|似乎|往往|通常|一般|倾向于|假设|推测|有理由)")
CMP_EN = re.compile(r"\b(more|less|fewer|greater|higher|lower|better|worse|larger|smaller)\s+than\b|"
                    r"\b(larger|smaller|better|worse|higher|lower|more\s+flexible)\b|"
                    r"\b(at\s+(?:most|least)|no\s+more\s+than|no\s+less\s+than)\b|"
                    r"\bup\s+to\s+[\d.]", re.I)
CMP_ZH = re.compile(r"(比|高于|低于|多于|少于|大于|小于|更大|更小|更好|更差|较大|较小|大得多|小得多|优于|劣于|至少|至多|不超过|不少于|不多于|"
                    r"不到|不足|超过)")
# Explicit discourse cues.  These are review signals, not a claim that the
# whole semantic relation was proven; a translation may legitimately render
# the relation without the same surface connective.
CAUSAL_EN = re.compile(r"\b(because|therefore|thus|hence|due\s+to|result(?:s|ed|ing)?\s+in\s+"
                       r"(?!(?:Table|Tab\.|Figure|Fig\.|Section|Sec\.|Eq\.|Appendix|Ref\.)\b)|"
                       r"lead(?:s|ing)?\s+to|consequently|as\s+a\s+result)\b", re.I)
CAUSAL_ZH = re.compile(r"(因为|由于|因此|所以|从而|导致|致使|使得|因而|以致|由此|鉴于)")
CONTRAST_EN = re.compile(r"\b(although|though|however|whereas|nevertheless|nonetheless|despite|"
                         r"in\s+contrast|on\s+the\s+other\s+hand|rather\s+than|instead\s+of)\b", re.I)
CONTRAST_ZH = re.compile(r"(但是|然而|虽然|尽管|不过|相反|而是|而非|而不是|与其|却|即便|即使|哪怕|对比|相比|"
                         r"(?<!从|因|进|且)而)")
COND_EN = re.compile(r"\b(if|unless|provided\s+that|only\s+if)\b", re.I)
COND_ZH = re.compile(r"(如果|若|假如|除非|只有[^，。；]{0,20}才|一旦|倘若|要是|只要)")
TEMP_EN = re.compile(r"\b(before|after|during|subsequent(?:ly)?|previously|simultaneously|prior\s+to)\b", re.I)
TEMP_EN_TGT = re.compile(r"\b(before|after|during|when|subsequent(?:ly)?|previously|simultaneously|prior\s+to)\b", re.I)
TEMP_ZH = re.compile(r"(之前|之后|以前|以后|同时|随后|然后|期间|先前|此前|前述|阶段|训练中|实验中|过程中|推理时|训练时|测试时|评估时|当[^，。；]{0,20}时|在[^，。；]{0,20}期间|"
                     r"(?:小时|天|周|月|年|日|分|秒)后|(?:小时|天|周|月|年|日|分|秒)前|最后|最终)")
RESIDUE_EN = re.compile(r"[A-Za-z][A-Za-z\-']*")
CJK_RUN = re.compile(r"[\u4e00-\u9fff]{3,}")


def _norm_cite(c: str) -> str:
    c = c.replace("［", "[").replace("］", "]").replace("【", "[").replace("】", "]")
    c = re.sub(r"[–—−~]", "-", c)
    return re.sub(r"\s+", "", c)


def _eq_norm(s: str) -> str:
    return re.sub(r"\s+", "", s).replace("−", "-").replace("–", "-")


def _label_of(src: str) -> str:
    m = re.match(r"^(Figure|Fig\.|Table|Tab\.|图|表)\s*[\s\.\:]?\s*([\dA-Z]+(?:\.\d+)*)", src)
    return m.group(2) if m else ""


def check_units(units: list[dict], targets: dict[str, dict], glossary: dict, direction: str) -> dict:
    src_lang = "zh" if direction.startswith("zh") else "en"
    tgt_lang = "en" if src_lang == "zh" else "zh"
    allowed_terms = []
    for e in glossary.get("entries", []):
        for f in G.target_forms(e):
            allowed_terms.append(f.lower())
        if e.get("policy") == "keep":
            allowed_terms.append(e["src"].lower())
    allowed_terms = [a for a in allowed_terms if a]

    records = []
    for u in units:
        t = targets.get(u["tu_id"], {})
        tgt = (t.get("target") or "").strip()
        rec = {"tu_id": u["tu_id"], "role": u["role"], "section": u["section"], "page": u["page"],
               "flags": [], "hard": [], "info": {}, "src_words": u.get("src_words", 0)}
        flags = rec["flags"]

        if u.get("translatable"):
            if u["tu_id"] not in targets:
                flags.append("MISSING_TARGET")
            elif not tgt and not (u["role"] == "table" and t.get("table")):
                flags.append("EMPTY_TARGET")
        else:
            # non-translatable units: equation / figure / reference / meta preserved
            if u["role"] == "equation":
                if u["tu_id"] in targets and tgt and _eq_norm(tgt) != _eq_norm(u["source"]):
                    flags.append("EQ_MISMATCH")
            elif u["tu_id"] in targets and not tgt:
                pass

        if u["role"] == "table":
            header_src = [c.get("text", "").strip() for c in u.get("table", {}).get("cells", []) if c.get("row") == 0]
            header_tgt = ((t.get("table") or {}).get("header") or []) if isinstance(t.get("table"), dict) else []
            if header_src:
                if len(header_tgt) != len(header_src):
                    flags.append("TABLE_HEADER_BAD")
                elif any(not str(b).strip() and str(a).strip() for a, b in zip(header_src, header_tgt)):
                    flags.append("TABLE_HEADER_BAD")
                else:
                    for a, b in zip(header_src, header_tgt):
                        nums_a, _ = util.multiset_diff(util.protected_tokens(a, src_lang)["numbers"],
                                                      util.protected_tokens(str(b), tgt_lang)["numbers"])
                        if nums_a:
                            flags.append("TABLE_HEADER_BAD")
                            break
            rec["info"]["header_src"] = len(header_src)
            rec["info"]["header_tgt"] = len(header_tgt)
            if not tgt and header_src:
                pass  # caption handled by the caption unit

        if u["role"] not in ("figure",) and u["role"] != "table" and tgt:
            ps = util.protected_tokens(u["source"], src_lang)
            pt = util.protected_tokens(tgt, tgt_lang)
            miss_num, extra_num = util.multiset_diff(ps["numbers"], pt["numbers"])
            # equation / citation numbers are checked by their own rules; still keep them in numbers
            if miss_num:
                flags.append("NUMBER_MISSING")
                rec["info"]["numbers_missing"] = miss_num[:8]
            if extra_num:
                rec["info"]["numbers_extra"] = extra_num[:8]

            miss_c, extra_c = util.multiset_diff([_norm_cite(c) for c in ps["citations"]],
                                                 [_norm_cite(c) for c in pt["citations"]])
            if miss_c:
                flags.append("CITATION_MISSING")
                rec["info"]["citations_missing"] = miss_c[:6]
            if extra_c:
                rec["info"]["citations_extra"] = extra_c[:6]
                flags.append("CITATION_EXTRA")

            miss_ay, extra_ay = util.multiset_diff(ps["author_years"], pt["author_years"])
            if miss_ay:
                flags.append("AUTHOR_YEAR_MISSING")
                rec["info"]["author_years_missing"] = miss_ay[:4]
            if extra_ay:
                rec["info"]["author_years_extra"] = extra_ay[:4]
                flags.append("AUTHOR_YEAR_EXTRA")

            miss_ref, extra_ref = util.multiset_diff(ps["refs"], pt["refs"])
            if miss_ref:
                flags.append("REF_MISMATCH")
                rec["info"]["refs_missing"] = miss_ref[:6]
            if extra_ref:
                rec["info"]["refs_extra"] = extra_ref[:6]
                flags.append("REF_EXTRA")

            miss_math, _ = util.multiset_diff(ps["math"], pt["math"])
            if miss_math:
                flags.append("MATH_MISSING")
                rec["info"]["math_missing"] = miss_math[:4]

            nw = [str(x) for x in ps.get("number_words", [])]
            if nw and not re.search(r"\d", tgt) and not re.search(r"[一二三四五六七八九十百千万两]", tgt):
                # number written as a word in source; target may keep a word or a digit
                flags.append("NUMBER_WORD_MISSING")
                rec["info"]["number_words"] = nw[:4]

            # relations: hard checks for lost relations, soft checks for added
            # relations and count drift.  A changed relation is reviewable even
            # when the translation happens to keep the same keyword count.
            if src_lang == "en":
                neg_src_text = re.sub(r"\bnot\s+(?:only|just)\b", " ", u["source"], flags=re.I)
                neg_s = len(NEG_EN.findall(neg_src_text))
            else:
                neg_src_text = re.sub(r"而不是|而非", " ", u["source"])
                neg_s = len(NEG_ZH.findall(NEG_ZH_IDIOM.sub("", neg_src_text)))
            neg_tgt_text = re.sub(r"而不是", " ", tgt) if tgt_lang == "zh" else tgt
            neg_t_n = len(NEG_ZH_TGT.findall(neg_tgt_text)) if tgt_lang == "zh" else len(NEG_EN.findall(neg_tgt_text))
            rec["info"]["neg_src"], rec["info"]["neg_tgt"] = neg_s, neg_t_n
            if neg_s and not neg_t_n:
                flags.append("NEGATION_MISSING")
            elif neg_s == 0 and neg_t_n:
                rec["info"]["negation_extra"] = True
                flags.append("NEGATION_EXTRA")
            elif abs(neg_s - neg_t_n) >= 2:
                rec["info"]["negation_count_drift"] = True
                flags.append("NEGATION_DRIFT")

            only_s = len(ONLY_EN.findall(u["source"])) if src_lang == "en" else len(ONLY_ZH.findall(u["source"]))
            only_t = len(ONLY_ZH.findall(tgt)) if tgt_lang == "zh" else len(ONLY_EN.findall(tgt))
            rec["info"]["only_src"], rec["info"]["only_tgt"] = only_s, only_t
            if only_s and not only_t:
                flags.append("ONLY_MISSING")
            elif only_s == 0 and only_t:
                rec["info"]["only_extra"] = True
                flags.append("ONLY_EXTRA")
            elif abs(only_s - only_t) >= 2:
                rec["info"]["only_count_drift"] = True
                flags.append("ONLY_DRIFT")

            hedge_s = len(HEDGE_EN.findall(u["source"])) if src_lang == "en" else len(HEDGE_ZH.findall(u["source"]))
            hedge_t = len(HEDGE_ZH.findall(tgt)) if tgt_lang == "zh" else len(HEDGE_EN.findall(tgt))
            rec["info"]["hedge_src"], rec["info"]["hedge_tgt"] = hedge_s, hedge_t
            if hedge_s and not hedge_t:
                rec["info"]["hedge_missing"] = True
                flags.append("HEDGE_MISSING")
            elif hedge_s == 0 and hedge_t:
                rec["info"]["hedge_extra"] = True
                flags.append("HEDGE_EXTRA")
            elif abs(hedge_s - hedge_t) >= 2:
                rec["info"]["hedge_count_drift"] = True
                flags.append("HEDGE_DRIFT")

            cmp_s = len(CMP_EN.findall(u["source"])) if src_lang == "en" else len(CMP_ZH.findall(u["source"]))
            cmp_t = len(CMP_ZH.findall(tgt)) if tgt_lang == "zh" else len(CMP_EN.findall(tgt))
            rec["info"]["cmp_src"], rec["info"]["cmp_tgt"] = cmp_s, cmp_t
            if cmp_s and not cmp_t:
                rec["info"]["comparative_missing"] = True
                flags.append("COMPARATIVE_MISSING")
            elif cmp_s == 0 and cmp_t:
                rec["info"]["comparative_extra"] = True
                flags.append("COMPARATIVE_EXTRA")
            elif abs(cmp_s - cmp_t) >= 2:
                rec["info"]["comparative_count_drift"] = True
                flags.append("COMPARATIVE_DRIFT")

            # explicit discourse cues; keep them out of headings/equations
            if u["role"] not in ("title", "heading", "equation", "equation_note"):
                for key, src_re, tgt_re in (
                    ("causal", CAUSAL_EN if src_lang == "en" else CAUSAL_ZH,
                     CAUSAL_ZH if tgt_lang == "zh" else CAUSAL_EN),
                    ("contrast", CONTRAST_EN if src_lang == "en" else CONTRAST_ZH,
                     CONTRAST_ZH if tgt_lang == "zh" else CONTRAST_EN),
                    ("condition", COND_EN if src_lang == "en" else COND_ZH,
                     COND_ZH if tgt_lang == "zh" else COND_EN),
                    ("temporal", TEMP_EN if src_lang == "en" else TEMP_ZH,
                     TEMP_ZH if tgt_lang == "zh" else TEMP_EN_TGT),
                ):
                    cue_s = len(src_re.findall(u["source"]))
                    cue_t = len(tgt_re.findall(tgt))
                    rec["info"][f"{key}_src"], rec["info"][f"{key}_tgt"] = cue_s, cue_t
                    if cue_s and not cue_t:
                        rec["info"][f"{key}_missing"] = True
                        flags.append(f"{key.upper()}_MISSING")
                    elif cue_s == 0 and cue_t:
                        rec["info"][f"{key}_extra"] = True
                        flags.append(f"{key.upper()}_EXTRA")
                    elif abs(cue_s - cue_t) >= 2:
                        rec["info"][f"{key}_drift"] = True
                        flags.append(f"{key.upper()}_DRIFT")

            if u["role"] == "heading" and re.match(r"^\d+(?:\.\d+)*", u["source"]):
                num = re.match(r"^(\d+(?:\.\d+)*)", u["source"]).group(1)
                if num not in tgt:
                    flags.append("HEADING_NUM_MISSING")
                    rec["info"]["heading_num"] = num

            if u["role"] == "caption" and u.get("label"):
                lab = _label_of(u["source"])
                if lab and lab not in tgt:
                    flags.append("CAPTION_LABEL_MISSING")
                    rec["info"]["caption_label"] = lab

            # residue / length
            res = _residue(tgt, tgt_lang, allowed_terms)
            if res:
                rec["info"]["residue"] = res[:4]
            ratio = _length_ratio(u["source"], tgt, src_lang, tgt_lang)
            if ratio is not None and u["role"] not in ("title", "heading", "equation", "equation_note"):
                rec["info"]["length_ratio"] = round(ratio, 3)
                low, high = (0.7, 3.2) if tgt_lang == "zh" else (0.25, 1.8)
                if ratio < low or ratio > high:
                    rec["info"]["length_outlier"] = True

            if "⟦UNSURE" in tgt or "⟦?" in tgt:
                rec["info"]["unsure"] = tgt.count("⟦")
                if tgt.count("⟦") != tgt.count("⟧"):
                    flags.append("UNSURE_UNPAIRED")
            if (set(u.get("source_flags", [])) & {"LOW_CONF_BLOCK", "OCR_SOURCE"}) and not (
                    "SOURCE_UNCERTAIN" in (t.get("flags") or []) or "不确定" in (t.get("notes") or "")):
                rec["info"]["source_uncertain_unmarked"] = True

        if u["tu_id"] in targets:
            rec["confidence"] = t.get("confidence", "medium")
            rec["terms_declared"] = len(t.get("terms") or [])
        records.append(rec)

    # duplicates across TUs
    seen = {}
    for u in units:
        tgt = (targets.get(u["tu_id"], {}) or {}).get("target", "").strip()
        if len(tgt) >= 30:
            k = util.norm_key(tgt)[:80]
            if k in seen:
                records.append({"tu_id": u["tu_id"], "role": u["role"], "section": u["section"],
                                "page": u["page"], "flags": ["DUPLICATE_TARGET"], "hard": [],
                                "info": {"same_as": seen[k]}})
            else:
                seen[k] = u["tu_id"]

    # glossary audit (may append TERM_MISSING etc.)
    term_tu, term_stats, term_summary = G.audit(units, targets, glossary, src_lang)
    by_id = {r["tu_id"]: r for r in records}
    for tr in term_tu:
        r = by_id.get(tr["tu_id"])
        if not r:
            continue
        if tr["missing"]:
            r["flags"].append("TERM_MISSING")
            r["info"].setdefault("term_missing", []).extend(tr["missing"])
        if tr["forbidden"]:
            r["flags"].append("TERM_FORBIDDEN")
            r["info"].setdefault("term_forbidden", []).extend(tr["forbidden"])
        if tr["extra"]:
            r["flags"].append("TERM_EXTRA")
            r["info"].setdefault("term_extra", []).extend(tr["extra"])
        r["term_required"] = len(tr["required"])
        r["term_ok"] = len(tr["ok"])

    metrics = _metrics(units, records, targets, term_summary, src_lang, tgt_lang)
    return {"records": records, "metrics": metrics, "term_stats": term_stats, "term_summary": term_summary}


def _residue(tgt: str, tgt_lang: str, allowed: list[str]) -> list[str]:
    if tgt_lang == "zh":
        runs, out = [], []
        cur = []
        for tok in re.split(r"(\s+|[，。；：、（）()“”\"'’,.;:!?])", tgt):
            if re.fullmatch(r"[A-Za-z][A-Za-z\-']*", tok or ""):
                cur.append(tok)
            else:
                if len(cur) >= 4:
                    runs.append(" ".join(cur))
                cur = []
        if len(cur) >= 4:
            runs.append(" ".join(cur))
        for r in runs:
            low = r.lower()
            if any(low == a or low.startswith(a) for a in allowed):
                continue
            out.append(r)
        return out
    out = []
    for run in CJK_RUN.finditer(tgt):
        s = run.group(0)
        if any(s in a for a in allowed):
            continue
        out.append(s)
    return out


def _length_ratio(src: str, tgt: str, src_lang: str, tgt_lang: str) -> float | None:
    if not src or not tgt:
        return None
    if src_lang == "en" and tgt_lang == "zh":
        src_w = util.word_count(src, "en")
        tgt_c = len(re.findall(r"[\u4e00-\u9fff]", tgt))
        return tgt_c / src_w if src_w else None
    if src_lang == "zh" and tgt_lang == "en":
        src_c = len(re.findall(r"[\u4e00-\u9fff]", src))
        tgt_w = util.word_count(tgt, "en")
        return tgt_w / src_c if src_c else None
    return None


def _metrics(units, records, targets, term_summary, src_lang, tgt_lang) -> dict:
    trans = [u for u in units if u.get("translatable")]
    by_id = {r["tu_id"]: r for r in records if r.get("role")}
    missing = [u["tu_id"] for u in trans if "MISSING_TARGET" in by_id.get(u["tu_id"], {}).get("flags", [])]
    empty = [u["tu_id"] for u in trans if "EMPTY_TARGET" in by_id.get(u["tu_id"], {}).get("flags", [])]
    complete = len(trans) - len(missing) - len(empty)

    src_tokens = 0
    miss_tokens = 0
    for u in units:
        if u["role"] in ("figure",):
            continue
        ps = util.protected_tokens(u["source"], src_lang)
        src_tokens += sum(len(ps.get(k, [])) for k in ("numbers", "citations", "refs", "math", "urls"))
    hard_units = []
    for u in trans:
        r = by_id.get(u["tu_id"])
        if not r:
            continue
        hard = [f for f in r["flags"] if f in HARD_CODES]
        if hard:
            hard_units.append((u["tu_id"], hard))
        miss_tokens += sum(len(r.get("info", {}).get(k, [])) for k in
                           ("numbers_missing", "citations_missing", "author_years_missing", "refs_missing", "math_missing"))

    by_role = {}
    for u in trans:
        rid = by_id.get(u["tu_id"])
        d = by_role.setdefault(u["role"], {"total": 0, "hard": 0, "term_req": 0, "term_ok": 0})
        d["total"] += 1
        if rid and any(f in HARD_CODES for f in rid["flags"]):
            d["hard"] += 1
        if rid:
            d["term_req"] += rid.get("term_required", 0)
            d["term_ok"] += rid.get("term_ok", 0)

    rel = {
        "negation_missing": 0, "negation_extra": 0, "negation_drift": 0,
        "only_missing": 0, "only_extra": 0, "only_drift": 0,
        "hedge_missing": 0, "hedge_extra": 0, "hedge_drift": 0,
        "comparative_missing": 0, "comparative_extra": 0, "comparative_drift": 0,
        "citation_missing": 0, "citation_extra": 0,
        "author_year_missing": 0, "author_year_extra": 0,
        "ref_mismatch": 0, "ref_extra": 0,
        "number_missing": 0, "eq_mismatch": 0,
        "causal_missing": 0, "causal_extra": 0, "causal_drift": 0,
        "contrast_missing": 0, "contrast_extra": 0, "contrast_drift": 0,
        "condition_missing": 0, "condition_extra": 0, "condition_drift": 0,
        "temporal_missing": 0, "temporal_extra": 0, "temporal_drift": 0,
    }
    for r in records:
        for code, key in (("NEGATION_MISSING", "negation_missing"), ("NEGATION_EXTRA", "negation_extra"),
                          ("NEGATION_DRIFT", "negation_drift"),
                          ("ONLY_MISSING", "only_missing"), ("ONLY_EXTRA", "only_extra"),
                          ("ONLY_DRIFT", "only_drift"),
                          ("HEDGE_MISSING", "hedge_missing"), ("HEDGE_EXTRA", "hedge_extra"),
                          ("HEDGE_DRIFT", "hedge_drift"),
                          ("COMPARATIVE_MISSING", "comparative_missing"),
                          ("COMPARATIVE_EXTRA", "comparative_extra"),
                          ("COMPARATIVE_DRIFT", "comparative_drift"),
                          ("CITATION_MISSING", "citation_missing"), ("CITATION_EXTRA", "citation_extra"),
                          ("AUTHOR_YEAR_MISSING", "author_year_missing"),
                          ("AUTHOR_YEAR_EXTRA", "author_year_extra"),
                          ("REF_MISMATCH", "ref_mismatch"), ("REF_EXTRA", "ref_extra"),
                          ("NUMBER_MISSING", "number_missing"), ("EQ_MISMATCH", "eq_mismatch"),
                          ("CAUSAL_MISSING", "causal_missing"), ("CAUSAL_EXTRA", "causal_extra"),
                          ("CAUSAL_DRIFT", "causal_drift"),
                          ("CONTRAST_MISSING", "contrast_missing"), ("CONTRAST_EXTRA", "contrast_extra"),
                          ("CONTRAST_DRIFT", "contrast_drift"),
                          ("CONDITION_MISSING", "condition_missing"), ("CONDITION_EXTRA", "condition_extra"),
                          ("CONDITION_DRIFT", "condition_drift"),
                          ("TEMPORAL_MISSING", "temporal_missing"), ("TEMPORAL_EXTRA", "temporal_extra"),
                          ("TEMPORAL_DRIFT", "temporal_drift")):
            if code in r["flags"]:
                rel[key] += 1

    relation_extra_units = sum(
        1 for r in records
        if any(r.get("info", {}).get(k) for k in
               ("negation_extra", "only_extra", "citations_extra", "author_years_extra", "refs_extra"))
    )
    relation_cue_units = sum(
        1 for r in records
        if any(r.get("info", {}).get(f"{k}_src") or r.get("info", {}).get(f"{k}_tgt")
               for k in ("causal", "contrast", "condition", "temporal"))
    )
    term_extra_units = sum(1 for r in records if r.get("info", {}).get("term_extra"))

    unsure = sum(r.get("info", {}).get("unsure", 0) for r in records)
    residue = sum(1 for r in records if r.get("info", {}).get("residue"))
    length_out = sum(1 for r in records if r.get("info", {}).get("length_outlier"))
    dup = sum(1 for r in records if "DUPLICATE_TARGET" in r["flags"])
    src_unc = sum(1 for r in records if r.get("info", {}).get("source_uncertain_unmarked"))

    metrics = {
        "units_total": len(units),
        "units_translatable": len(trans),
        "units_translated": complete,
        "completeness_rate": round(complete / len(trans), 4) if trans else 1.0,
        "missing_units": missing,
        "empty_units": empty,
        "term_consistency_rate": term_summary["consistency_rate"],
        "term_required_pairs": term_summary["required_pairs"],
        "term_ok_pairs": term_summary["ok_pairs"],
        "term_forbidden_hits": term_summary["forbidden_hits"],
        "term_extra_pairs": term_summary.get("extra_pairs", 0),
        "term_extra_units": term_extra_units,
        "protected_tokens": src_tokens,
        "protected_tokens_missing": miss_tokens,
        "protected_token_recall": round(1 - miss_tokens / src_tokens, 4) if src_tokens else 1.0,
        "fact_flagged_units": len(hard_units),
        "fact_accuracy": round(1 - len(hard_units) / len(trans), 4) if trans else 1.0,
        "relations": rel,
        "relation_extra_units": relation_extra_units,
        "relation_cue_units": relation_cue_units,
        "source_coverage": {},
        "unsure_markers": unsure,
        "residue_units": residue,
        "length_outlier_units": length_out,
        "duplicate_targets": dup,
        "source_uncertain_unmarked": src_unc,
        "by_role": by_role,
    }
    return metrics


def status_of(metrics: dict) -> tuple[str, list[str]]:
    reasons = []
    sc = metrics.get("source_coverage") or {}
    if sc.get("status") == "fail":
        reasons.append("源文覆盖：" + "；".join(sc.get("blocking") or ["未通过"]))
    elif sc.get("status") == "unknown":
        reasons.append("源文覆盖未知：缺少 parser qa_report.json，不能证明段落无漏块")
    if metrics["completeness_rate"] < 1.0:
        reasons.append(f"未完成 {len(metrics['missing_units']) + len(metrics['empty_units'])} 段")
    if metrics["protected_token_recall"] < 0.90:
        reasons.append(f"受保护标记召回 {metrics['protected_token_recall']}")
    if metrics["term_consistency_rate"] < 0.90:
        reasons.append(f"术语一致率 {metrics['term_consistency_rate']}")
    if reasons:
        return "fail", reasons
    warnings = []
    if metrics["fact_flagged_units"] or metrics["term_forbidden_hits"]:
        warnings.append("事实/术语硬告警")
        return "warn", warnings
    return "pass", warnings


def source_coverage(units: list[dict], manifest: dict, parse_qa: dict | None = None) -> dict:
    """Audit whether the parser accounted for the source document.

    ``completeness_rate`` answers "did every extracted translatable unit get a
    target?"; this answers "did the parser lose source blocks or change reading
    order before extraction?".  The two are deliberately separate: a pipeline
    can translate all its units perfectly and still miss a column.
    """
    parse_dir = manifest.get("parse_dir")
    if parse_qa is None and parse_dir:
        p = Path(parse_dir) / "qa_report.json"
        if p.exists():
            parse_qa = util.read_json(p, {}) or {}
    if not parse_qa:
        return {
            "schema": "scholar-paper-translate/source-coverage@1",
            "status": "unknown",
            "parser_overall": None,
            "char_recall": None,
            "missing_chars": None,
            "missing_blocks": None,
            "missing_block_ids": [],
            "cross_column": None,
            "row_conflicts": None,
            "x_jumps": None,
            "low_recall_pages": [],
            "selected_pages": sorted({u.get("page") for u in units if u.get("page")}),
            "note": "未找到 parser qa_report.json；源文覆盖无法核验。",
        }
    checks_by_id = {c.get("id"): c for c in (parse_qa.get("checks") or [])}
    c1 = checks_by_id.get("C1") or {}
    c2 = checks_by_id.get("C2") or {}
    c4 = checks_by_id.get("C4") or {}
    d1 = c1.get("detail") or {}
    d2 = c2.get("detail") or {}
    d4 = c4.get("detail") or {}
    selected_pages = sorted({p for u in units for p in (u.get("page_span") or [u.get("page")])
                             if p})
    per_page = d1.get("per_page") or []
    low_pages = []
    for item in per_page:
        try:
            page = int(item.get("page"))
            recall = item.get("recall")
            if page in selected_pages and isinstance(recall, (int, float)) and recall < 0.98:
                low_pages.append({"page": page, "recall": recall,
                                  "missing_chars": item.get("missing_chars")})
        except (TypeError, ValueError):
            continue
    missing_blocks_raw = d2.get("missing") or []
    if isinstance(missing_blocks_raw, dict):
        missing_blocks = len(missing_blocks_raw)
        missing_block_ids = sorted(str(k) for k in missing_blocks_raw)
    else:
        missing_block_ids = [str(x.get("id", x)) if isinstance(x, dict) else str(x)
                             for x in missing_blocks_raw]
        missing_blocks = len(missing_block_ids)
    cross_column = d4.get("cross_column") or []
    row_conflicts = d4.get("row_conflicts") or []
    x_jumps = d4.get("x_jumps") or []
    blocking = []
    if parse_qa.get("overall") == "fail":
        blocking.append("parser overall=fail")
    if missing_blocks:
        blocking.append(f"漏段块 {missing_blocks} 个")
    if cross_column:
        blocking.append(f"跨栏段 {len(cross_column)} 处")
    if row_conflicts:
        blocking.append(f"同行横向冲突 {len(row_conflicts)} 处")
    warnings = []
    if low_pages:
        warnings.append("选中页存在逐字召回 <0.98 的页面，需回看原页")
    if x_jumps:
        warnings.append(f"异常横跳 {len(x_jumps)} 处")
    return {
        "schema": "scholar-paper-translate/source-coverage@1",
        "status": "fail" if blocking else "pass",
        "parser_overall": parse_qa.get("overall"),
        "char_recall": d1.get("overall"),
        "missing_chars": d1.get("missing"),
        "missing_blocks": missing_blocks,
        "missing_block_ids": missing_block_ids[:12],
        "cross_column": len(cross_column),
        "row_conflicts": len(row_conflicts),
        "x_jumps": len(x_jumps),
        "low_recall_pages": low_pages,
        "selected_pages": selected_pages,
        "blocking": blocking,
        "warnings": warnings,
        "note": "C1 全文逐字召回；C2 原文块覆盖；C4 阅读顺序。低召回页只提示回看，"
                "不单独判失败，因为图内/公式/参考文献文字或跨页接回可能不在本页计数。",
    }


def evidence_review(units: list[dict], manifest: dict) -> dict:
    """Surface source-evidence gaps without changing the translation pass/fail gate.

    A missing figure text layer or a partial formula text layer is not a
    translation failure, but it is a reason a reviewer must look at the page.
    Keeping it separate from ``status`` avoids both hiding it and turning every
    raster figure into a technical fail.
    """
    figures = []
    for u in units:
        st = u.get("figure_text_status")
        if st in ("empty", "missing_asset") or not (u.get("figure_text") or "").strip() and u.get("role") == "figure":
            figures.append({"tu_id": u.get("tu_id", ""), "page": u.get("page"),
                            "reason": st or "empty", "source": u.get("figure_text_source", "")})
    formulas_partial, formulas_missing = [], []
    for u in units:
        if u.get("role") != "equation":
            continue
        eq = u.get("equation") or {}
        if not eq.get("text_layer"):
            formulas_missing.append(u.get("tu_id", ""))
        elif eq.get("text_layer_partial"):
            formulas_partial.append(u.get("tu_id", ""))
    ocr_failed = list(manifest.get("ocr_failed_pages") or [])
    ocr_low = list(manifest.get("ocr_low_conf_pages") or [])
    vision = list(manifest.get("vision_pages") or [])
    issues = []
    if figures:
        issues.append("figure_text")
    if formulas_partial or formulas_missing:
        issues.append("formula_text")
    if ocr_failed or ocr_low or vision:
        issues.append("ocr")
    return {
        "schema": "scholar-paper-translate/evidence-review@1",
        "has_issues": bool(issues),
        "issues": issues,
        "figure_text_failures": figures,
        "formula_text_layer_partial": formulas_partial,
        "formula_text_layer_missing": formulas_missing,
        "ocr_failed_pages": ocr_failed,
        "ocr_low_conf_pages": ocr_low,
        "vision_pages": vision,
    }



def human_checklist(units: list[dict], result: dict, limit: int = 30) -> list[dict]:
    out = []
    by_id = {r["tu_id"]: r for r in result["records"] if r.get("role")}
    for u in units:
        r = by_id.get(u["tu_id"])
        if not r:
            continue
        hard = [f for f in r["flags"] if f in HARD_CODES]
        soft = [f for f in r["flags"] if f not in HARD_CODES and f != "MISSING_TARGET"]
        if hard or soft or r.get("info", {}).get("residue") or r.get("info", {}).get("length_outlier"):
            out.append({"tu_id": u["tu_id"], "page": u["page"], "section": u["section"],
                        "label": u.get("label", ""), "source_anchor": u.get("block_id", ""),
                        "hard": hard, "soft": soft,
                        "detail": {k: v for k, v in r.get("info", {}).items() if k not in ("header_src", "header_tgt")},
                        "source": u["source"][:180]})
    return out[:limit]
