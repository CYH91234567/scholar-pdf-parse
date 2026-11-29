"""Glossary: candidate mining, lock-file validation, per-chunk prescription,
occurrence audit and deterministic back-fill."""
from __future__ import annotations

import csv
import re
from collections import Counter, OrderedDict

from . import util

STOP_EN = set("""a an the of to in on at for from by with and or but as is are was were be been
being this that these those it its their our we you they he she his her not no can could may
might will would should do does did have has had than then so such which who whom whose what
when where why how all any both each few more most other some only own same very just also
into over under between during before after above below up down out off again further once
here there about against because while if unless until since although though however therefore
thus moreover furthermore nevertheless whereas whereby wherein""".split())

STOP_ZH = set("的 了 和 与 及 或 是 在 对 为 从 到 由 以 其 这 那 有 无 不 也 就 都 而 但 并 等 中 内 上 下 一 二 三 四 五 六 七 八 九 十 个 种 些 该 此 本 可 能 会 将 被 把 让 使 于 则 若 如 因 故 所 者 之 且 亦".split())

VERB_STOP = set("""is are was were be been being has have had do does did can could may might will would
should must make makes made use uses used using show shows showed shown see seen given give gives
based proposed propose present presents presented perform performs performed obtain obtained achieve
achieves achieved require requires required allow allows allowed consider considered compared compare
called call calls described describe describes known find finds found take takes took get gets got
produce produces produced reduce reduces reduced increase increases increased improve improves improved
outperform outperforms outperformed achieve achieves achieved report reports reported train trained
training test tested compute computed computing run runs running work works working need needs needed
remain remains remained become becomes became include includes included provide provides provided
apply applies applied employ employs employed introduce introduces introduced describe describes""".split())


def validate(glossary: dict, direction: str) -> list[str]:
    errs = []
    if glossary.get("direction") not in (None, direction):
        errs.append(f"glossary direction {glossary.get('direction')} != run direction {direction}")
    entries = glossary.get("entries", [])
    if not entries:
        errs.append("glossary has no entries")
    ids = set()
    for i, e in enumerate(entries):
        for k in ("term_id", "src", "target", "policy"):
            if not e.get(k):
                errs.append(f"entry #{i} missing {k}")
        if e.get("term_id") in ids:
            errs.append(f"duplicate term_id {e.get('term_id')}")
        ids.add(e.get("term_id"))
        if e.get("policy") not in ("translate", "keep", "abbr", "translate+abbr"):
            errs.append(f"{e.get('term_id')} bad policy {e.get('policy')}")
    return errs


def load(path: str) -> dict:
    import json
    return json.load(open(path, encoding="utf-8"))


def term_pattern(term: str, lang: str, variants: list[str] | None = None) -> re.Pattern:
    alts = [term] + list(variants or [])
    if lang == "zh":
        return re.compile("|".join(re.escape(a) for a in alts if a))
    parts = []
    for a in alts:
        if not a:
            continue
        # allow hyphen/space swaps, plural -s/es, case-insensitive
        body = re.escape(a)
        body = re.sub(r"\\ |\\-", r"[\\s\\-]", body)
        parts.append(body + r"(?:s|es)?")
    return re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(parts) + r")(?![A-Za-z0-9_])", re.IGNORECASE)


def count_term(text: str, entry: dict, src_lang: str) -> int:
    if not text:
        return 0
    pat = term_pattern(entry["src"], src_lang, entry.get("src_variants"))
    return len(pat.findall(text))


TARGET_SPLIT = re.compile(r"（|\(|/|；|;|、")


def target_forms(entry: dict) -> list[str]:
    forms = [entry.get("target", "")]
    if entry.get("target_full"):
        forms.append(entry["target_full"])
    forms += list(entry.get("target_variants") or [])
    if entry.get("policy") == "keep":
        forms.append(entry["src"])
    if entry.get("policy") == "translate+abbr":
        forms.append(entry.get("abbr", ""))
    return [f for f in forms if f]


def forbidden_forms(entry: dict) -> list[str]:
    return [f for f in (entry.get("forbidden") or []) if f]


def target_hits(text: str, entry: dict, tgt_lang: str = "zh") -> tuple[int, list[str]]:
    """Count locked target forms with the same boundary/plural rules as source terms.

    Target text can be English for zh-en papers, so a plain case-sensitive
    substring test both misses capitalized forms and lets forbidden short words
    (e.g. "die") match inside unrelated words ("studied").
    """
    hits, used = 0, []
    for f in target_forms(entry):
        if not f:
            continue
        n = len(term_pattern(f, tgt_lang).findall(text))
        if n:
            hits += n
            used.append(f)
    return hits, used


def audit(units: list[dict], targets: dict[str, dict], glossary: dict, src_lang: str) -> tuple[list[dict], dict, dict]:
    entries = glossary.get("entries", [])
    tgt_lang = "en" if src_lang == "zh" else "zh"
    per_tu, entry_stats = [], OrderedDict()
    for e in entries:
        entry_stats[e["term_id"]] = {"term_id": e["term_id"], "src": e["src"], "target": e["target"],
                                     "policy": e["policy"], "occurrences": 0, "tus": [], "roles": Counter(),
                                     "target_occurrences": 0, "forbidden_hits": 0, "forbidden_in": [],
                                     "sections": Counter(), "first_tu": e.get("first_tu", "")}
    for u in units:
        if u["role"] in ("equation", "equation_note", "figure", "meta", "footnote"):
            continue
        tgt = targets.get(u["tu_id"], {}).get("target", "")
        rec = {"tu_id": u["tu_id"], "role": u["role"], "section": u["section"],
               "required": [], "ok": [], "missing": [], "forbidden": [], "extra": []}
        for e in entries:
            n = count_term(u["source"], e, src_lang)
            if n:
                st = entry_stats[e["term_id"]]
                st["occurrences"] += n
                st["tus"].append(u["tu_id"])
                st["roles"][u["role"]] += 1
                st["sections"][u["section"]] += 1
                if not st["first_tu"]:
                    st["first_tu"] = u["tu_id"]
                hits, used = target_hits(tgt, e, "en" if src_lang == "zh" else "zh")
                st["target_occurrences"] += hits
                rec["required"].append(e["term_id"])
                if hits:
                    rec["ok"].append(e["term_id"])
                else:
                    rec["missing"].append(e["term_id"])
            for f in forbidden_forms(e):
                pat = term_pattern(f, tgt_lang)
                found = len(pat.findall(tgt))
                if found:
                    rec["forbidden"].append(f"{e['term_id']}:{f}")
                    entry_stats[e["term_id"]]["forbidden_hits"] += found
                    entry_stats[e["term_id"]]["forbidden_in"].append(u["tu_id"])
            if not n and e.get("target") and target_hits(tgt, e, tgt_lang)[0] and e.get("policy") == "translate":
                rec["extra"].append(e["term_id"])
        per_tu.append(rec)

    required = sum(len(r["required"]) for r in per_tu)
    ok = sum(len(r["ok"]) for r in per_tu)
    stats = {}
    for tid, st in entry_stats.items():
        req = sum(1 for r in per_tu if tid in r["required"])
        good = sum(1 for r in per_tu if tid in r["ok"])
        st["required_tus"] = req
        st["ok_tus"] = good
        st["consistency"] = round(good / req, 4) if req else None
        st["roles"] = dict(st["roles"])
        st["sections"] = dict(st["sections"])
        stats[tid] = st
    summary = {
        "entries": len(entries),
        "entries_used": sum(1 for st in stats.values() if st["required_tus"]),
        "required_pairs": required,
        "ok_pairs": ok,
        "consistency_rate": round(ok / required, 4) if required else 1.0,
        "forbidden_hits": sum(st["forbidden_hits"] for st in stats.values()),
        "extra_pairs": sum(len(r["extra"]) for r in per_tu),
        "extra_tus": [r["tu_id"] for r in per_tu if r["extra"]],
        "entries_never_used": [tid for tid, st in stats.items() if not st["required_tus"]],
    }
    return per_tu, stats, summary


def backfill(targets: list[dict], glossary: dict) -> tuple[list[dict], list[dict]]:
    log = []
    repl = []
    for e in glossary.get("entries", []):
        for f in forbidden_forms(e):
            if f:
                repl.append((f, e.get("target", ""), e["term_id"]))
    repl.sort(key=lambda x: len(x[0]), reverse=True)
    for t in targets:
        s = t.get("target", "")
        for bad, good, tid in repl:
            if bad and good and bad in s and bad != good:
                n = s.count(bad)
                s = s.replace(bad, good)
                log.append({"tu_id": t["tu_id"], "term_id": tid, "from": bad, "to": good, "n": n})
        t["target"] = s
    return targets, log


# ---------------------------------------------------------------------------
# candidate mining
# ---------------------------------------------------------------------------
ACR_DEF = re.compile(r"([A-Za-z][A-Za-z\s\-]{2,60})\s*\(([A-Z]{2,6})\)")
ACR_DEF2 = re.compile(r"([A-Za-z][A-Za-z\s\-]{2,60})\s*\(([A-Za-z][A-Za-z\s\-]{2,60}),\s*([A-Z]{2,6})\)")
BAD_EDGE = set("(),.;:[]{}“”\"'’‘-/\\|&%")


def _ngrams(words: list[str], n: int) -> list[str]:
    return [" ".join(words[i:i + n]) for i in range(len(words) - n + 1)]


def candidates(units: list[dict], glossary_seed: dict | None, src_lang: str, min_count: int = 3) -> list[dict]:
    by_term = {}
    seed_entries = (glossary_seed or {}).get("entries", [])
    seed_map = {e["src"].lower(): e for e in seed_entries}

    def add(term: str, tu: dict, suggested: str = "", policy: str = "translate", note: str = ""):
        key = term.lower().strip()
        if not key:
            return
        rec = by_term.setdefault(key, {"src": term.strip(), "count": 0, "tus": [], "sections": set(),
                                       "suggested_target": suggested, "policy": policy,
                                       "note": note, "contexts": []})
        rec["count"] += 1
        if tu["tu_id"] not in rec["tus"]:
            rec["tus"].append(tu["tu_id"])
        rec["sections"].add(tu["section"])
        if len(rec["contexts"]) < 3:
            rec["contexts"].append(f"p.{tu['page']} {tu['tu_id']}: {tu['source'][:160]}")

    for u in units:
        if not u.get("translatable"):
            continue
        s = u["source"]
        skip_ngram = bool(re.search(r"visuali[sz]ation|appendix|附录", u["section"], re.I))
        for m in ACR_DEF.finditer(s):
            full, abbr = m.group(1).strip(), m.group(2)
            if len(full.split()) >= 2:
                add(full, u, suggested=f"{abbr}（{full}）", policy="translate+abbr", note="缩写定义")
        for m in ACR_DEF2.finditer(s):
            full, zh, abbr = m.group(1).strip(), m.group(2).strip(), m.group(3)
            add(full, u, suggested=f"{zh}（{abbr}）", policy="translate+abbr", note="中英缩写定义")
        for e in seed_entries:
            if count_term(s, e, src_lang):
                add(e["src"], u, suggested=e.get("target", ""), policy=e.get("policy", "translate"),
                    note="种子术语表")
        if skip_ngram:
            continue
        if src_lang == "en":
            words = [w for w in re.findall(r"[A-Za-z][A-Za-z\-]+", s)]
            for n in (2, 3):
                for g in _ngrams(words, n):
                    toks = g.lower().split()
                    if toks[0] in STOP_EN or toks[-1] in STOP_EN:
                        continue
                    if any(t in STOP_EN or t in VERB_STOP for t in toks):
                        continue
                    if all(len(t) >= 2 for t in toks):
                        add(g, u)
        else:
            runs = re.findall(r"[\u4e00-\u9fff]{2,12}", s)
            for run in runs:
                for n in (2, 3, 4, 5, 6):
                    for i in range(len(run) - n + 1):
                        g = run[i:i + n]
                        if g[0] in STOP_ZH or g[-1] in STOP_ZH:
                            continue
                        add(g, u)
    out = []
    for i, rec in enumerate(sorted(by_term.values(), key=lambda r: (-r["count"], r["src"])), 1):
        if not rec["suggested_target"] and (rec["count"] < min_count or len(rec["sections"]) < 2):
            continue
        if rec["src"].lower() in seed_map and not rec["suggested_target"]:
            rec["suggested_target"] = seed_map[rec["src"].lower()].get("target", "")
            rec["policy"] = seed_map[rec["src"].lower()].get("policy", "translate")
        rec["term_id"] = f"C{i:03d}"
        rec["sections"] = sorted(rec["sections"])
        out.append(rec)
    return out


def write_candidates_csv(path: str, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["term_id", "src", "count", "tus", "sections", "suggested_target", "policy", "note", "contexts"])
        for r in rows:
            w.writerow([r["term_id"], r["src"], r["count"], "|".join(r["tus"]), "|".join(r["sections"]),
                        r.get("suggested_target", ""), r.get("policy", ""), r.get("note", ""),
                        " || ".join(r.get("contexts", []))])


def prescribe(units: list[dict], glossary: dict, src_lang: str) -> list[dict]:
    req = []
    for e in glossary.get("entries", []):
        tus = [u["tu_id"] for u in units if count_term(u["source"], e, src_lang)]
        if tus:
            req.append({"term_id": e["term_id"], "src": e["src"], "target": e["target"],
                        "policy": e["policy"], "forbidden": forbidden_forms(e),
                        "occurrences": sum(count_term(u["source"], e, src_lang) for u in units),
                        "tu_ids": tus})
    return req


# ---------------------------------------------------------------------------
# figure-label term mapping
# ---------------------------------------------------------------------------
def _is_whole_segment(text: str, start: int, end: int) -> bool:
    """True when a hit fills a label between pipes/whitespace.

    Chinese terms have no word boundary, so ``曲率`` inside ``双曲率加强筋``
    must not be replaced and leave a mixed ``双curvature加强筋`` label.
    """
    delims = "|\n\r\t "
    left = max(text.rfind(d, 0, start) for d in delims)
    rights = [text.find(d, end) for d in delims]
    rights = [r for r in rights if r >= 0]
    right = min(rights) if rights else len(text)
    return text[start:end].strip() == text[left + 1:right].strip()


def _mapping_spans(text: str, entries: list[dict], src_lang: str) -> list[tuple[int, int, str, str]]:
    """Find non-overlapping glossary hits in figure text.

    Figure text is a flat label stream, so we only map exact locked terms (and
    their declared variants).  Unknown labels are left untouched; this is a
    term map, not a full figure-label translation.
    """
    hits = []
    for e in entries:
        if e.get("policy") not in ("translate", "translate+abbr"):
            continue
        target = (e.get("target") or "").strip()
        if not target or target.lower() == (e.get("src") or "").lower():
            continue
        forms = [e.get("src", "")] + list(e.get("src_variants") or [])
        for form in forms:
            if len(form.strip()) < 2:
                continue
            for m in term_pattern(form, src_lang).finditer(text):
                if not m.group(0).strip():
                    continue
                if src_lang == "zh" and not _is_whole_segment(text, m.start(), m.end()):
                    continue
                hits.append((m.start(), m.end(), e["term_id"], target))
    # Prefer the longest term at any overlap (e.g. "token embeddings" before "embeddings").
    chosen = []
    for h in sorted(hits, key=lambda x: (-(x[1] - x[0]), x[0])):
        if any(not (h[1] <= a or h[0] >= b) for a, b, _, _ in chosen):
            continue
        chosen.append(h)
    return sorted(chosen, key=lambda x: x[0])


def gloss_figure_text(units: list[dict], glossary: dict, src_lang: str) -> list[dict]:
    """Attach a locked-term gloss to figure text, never to a translatable unit."""
    entries = glossary.get("entries", []) if glossary else []
    records = []
    for u in units:
        if u.get("role") not in ("figure", "caption"):
            continue
        raw = (u.get("figure_text") or "").strip()
        if not raw or not entries:
            continue
        spans = _mapping_spans(raw, entries, src_lang)
        if not spans:
            u["figure_text_gloss"] = ""
            u["figure_text_gloss_terms"] = []
            u["figure_text_gloss_coverage"] = 0.0
            u["figure_text_gloss_status"] = "none"
            continue
        parts, pos, term_ids = [], 0, []
        for start, end, tid, target in spans:
            parts.append(raw[pos:start])
            parts.append(target)
            pos = end
            term_ids.append(tid)
        parts.append(raw[pos:])
        gloss = "".join(parts)
        u["figure_text_gloss"] = gloss
        u["figure_text_gloss_terms"] = list(dict.fromkeys(term_ids))
        u["figure_text_gloss_coverage"] = round(sum(e - s for s, e, _, _ in spans) / max(1, len(raw)), 3)
        u["figure_text_gloss_status"] = "term_map"
        records.append({"tu_id": u["tu_id"], "page": u["page"], "terms": u["figure_text_gloss_terms"],
                        "coverage": u["figure_text_gloss_coverage"]})
    return records

