"""Shared helpers: text normalisation, protected-token extraction, CJK/EN handling."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
SENT_END = ".!?。！？"
TERMINAL = ".!?。！？:：;；"

# ---------------------------------------------------------------------------
# text cleaning
# ---------------------------------------------------------------------------
SPACE_MAP = {
    "\u00a0": " ", "\u2007": " ", "\u202f": " ", "\u3000": " ",
    "\u200b": "", "\u200c": "", "\u200d": "", "\u2060": "", "\ufeff": "",
}
LIGATURES = {"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "ft", "ﬆ": "st"}

ABBREV_GUARD = ("e.g.", "i.e.", "et al.", "Fig.", "Figs.", "Eq.", "Eqs.", "Tab.",
                "vs.", "Dr.", "Mr.", "Ms.", "No.", "Sec.", "Ref.", "cf.", "resp.")


def clean_text(s: str) -> str:
    if not s:
        return ""
    for k, v in LIGATURES.items():
        s = s.replace(k, v)
    for k, v in SPACE_MAP.items():
        s = s.replace(k, v)
    s = unicodedata.normalize("NFC", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r" \n", "\n", s)
    return s.strip()


KEEP_HYPHEN_PREFIXES = {
    "pre", "post", "multi", "self", "non", "cross", "state", "fine", "bi", "co",
    "left", "right", "position", "feed", "dot", "sequence", "task", "sentence",
    "word", "sub", "layer", "token", "byte", "pair", "end", "zero", "few", "one",
    "representation", "learning", "classification", "embedding", "to", "right", "left",
    "english", "french", "german", "chinese", "source", "target",
}


def join_lines(lines: list[str], lang: str = "auto") -> str:
    """Join PDF text lines into a paragraph, undoing line-break hyphenation."""
    out = ""
    for raw in lines:
        ln = clean_text(raw)
        if not ln:
            continue
        if not out:
            out = ln
            continue
        out = out.rstrip()
        prev_char, next_char = out[-1:], ln[:1]
        if prev_char == "-" and next_char.islower():
            m = re.search(r"([A-Za-z]+)-$", out)
            prefix = (m.group(1).lower() if m else "")
            keep = prefix in KEEP_HYPHEN_PREFIXES
            if prefix == "to":
                m2 = re.search(r"([A-Za-z]+)-to$", out[:-1])
                keep = bool(m2) and m2.group(1).lower() in ("left", "right", "up", "down")
            if keep:
                out = out + ln              # keep real compound: pre-training, multi-head
            else:
                out = out[:-1] + ln         # undo soft line-break hyphen: representa-tion
        elif CJK_RE.match(prev_char) or CJK_RE.match(next_char):
            gap_cjk = not (prev_char in "，。、；：）】”》" or next_char in "，。、；：")
            out = out + ("" if gap_cjk else "") + ln
        else:
            out = out + " " + ln
    return out


def fix_sentence_spacing(s: str) -> str:
    """Insert a space after sentence punctuation when PDF extraction glued sentences."""
    if not s:
        return s
    guard = "|".join(re.escape(a) for a in ABBREV_GUARD)
    # protect common abbreviations, then split
    s = re.sub(rf"({guard})(?=[A-Z])", r"\1<G>", s)
    s = re.sub(r"([.!?])(?=[A-Z][a-z])", r"\1 ", s)
    return s.replace("<G>", "")


def normalize_source(s: str, lang: str) -> str:
    s = clean_text(s)
    s = fix_sentence_spacing(s)
    if lang == "en":
        # PDF spans often glue "Table 1:Maximum" / "types.n"; restore a single space.
        s = re.sub(r"([:;,])(?=[A-Za-z])", r"\1 ", s)
        s = re.sub(r"([.!?])(?=[A-Za-z])", r"\1 ", s)
        # repair domain/path spaces introduced by PDF line wrapping
        s = re.sub(r"\b(github|nlp|gluebenchmark|openai|tensorflow)\.\s+(com|org|edu|seas)\b",
                   r"\1.\2", s)
        s = re.sub(r"(https?://[A-Za-z0-9.-]+)\s*/\s*", r"\1/", s)
        s = re.sub(r"([A-Za-z])-\s*\n\s*([a-z])", r"\1\2", s)  # hyphen across block paragraph
    if lang == "zh":
        s = re.sub(r"([\u4e00-\u9fff])\s+([\u4e00-\u9fff])", r"\1\2", s)
        s = re.sub(r"([\u4e00-\u9fff])\s+([，。、；：！？）】])", r"\1\2", s)
        s = re.sub(r"([（【])\s+([\u4e00-\u9fff])", r"\1\2", s)
    else:
        s = re.sub(r"\s+([,.;:!?])", r"\1", s)
    return s.strip()


def norm_key(s: str) -> str:
    """Comparison key: lowercase, digits -> #, drop whitespace/punctuation."""
    s = clean_text(s).lower()
    s = re.sub(r"\d", "#", s)
    return re.sub(r"[^0-9a-z\u4e00-\u9fff#]+", "", s)


def sha1(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


def cjk_ratio(s: str) -> float:
    chars = [c for c in s if not c.isspace()]
    if not chars:
        return 0.0
    return sum(1 for c in chars if CJK_RE.match(c)) / len(chars)


def detect_lang(s: str) -> str:
    return "zh" if cjk_ratio(s) >= 0.35 else "en"


def word_count(s: str, lang: str = "auto") -> int:
    if lang == "zh" or (lang == "auto" and cjk_ratio(s) > 0.3):
        return len(re.findall(r"[\u4e00-\u9fff]", s)) + len(re.findall(r"[A-Za-z]+", s))
    return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", s))


def char_count(s: str, lang: str) -> int:
    if lang == "zh":
        return len(re.findall(r"[\u4e00-\u9fff]", s))
    return word_count(s, "en")


# ---------------------------------------------------------------------------
# sentence splitting
# ---------------------------------------------------------------------------
def split_sentences(s: str, lang: str) -> list[str]:
    if not s:
        return []
    if lang == "zh":
        parts = re.split(r"(?<=[。！？；])", s)
    else:
        guard = "|".join(re.escape(a) for a in ABBREV_GUARD)
        tmp = re.sub(rf"({guard})", lambda m: m.group(1).replace(".", "<D>"), s)
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(])", tmp)
        parts = [p.replace("<D>", ".") for p in parts]
    return [p.strip() for p in parts if p.strip()]


def split_long_unit(text: str, lang: str, max_words: int, max_chars: int) -> list[tuple[str, int, int]]:
    """Split a long paragraph at sentence boundaries. Returns (chunk, char_start, char_end)."""
    limit_words = max_words if lang == "en" else max_chars
    if char_count(text, lang) <= limit_words:
        return [(text, 0, len(text))]
    sents = split_sentences(text, lang)
    if len(sents) <= 1:
        return [(text, 0, len(text))]
    out, buf, buf_start, cursor = [], "", 0, 0
    for sent in sents:
        idx = text.find(sent, cursor)
        if idx < 0:
            idx = cursor
        if buf and char_count(buf, lang) + char_count(sent, lang) > limit_words:
            out.append((buf.strip(), buf_start, idx))
            buf, buf_start = sent, idx
        else:
            if not buf:
                buf_start = idx
            buf = (buf + " " + sent) if buf else sent
        cursor = idx + len(sent)
    if buf.strip():
        out.append((buf.strip(), buf_start, len(text)))
    return out


# ---------------------------------------------------------------------------
# protected tokens
# ---------------------------------------------------------------------------
NUM_RE = re.compile(r"(?<![A-Za-z0-9_.,])(\d+(?:[.,]\d+)*(?:[eE][+\-]?\d+)?)(?![A-Za-z])")
NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "hundred": 100,
    "thousand": 1000, "million": 1_000_000, "billion": 1_000_000_000,
    "dozen": 12, "single": 1, "double": 2, "triple": 3,
}
CITE_BRACKET_RE = re.compile(r"\[[0-9][0-9,\-–—−~ ]*\]")
AUTHOR_YEAR_RE = re.compile(
    r"(?:^|[(;；]\s*)([A-Z][A-Za-z\-]+)(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z\-]+))?,\s*((?:19|20)\d{2})([a-z]?)")
FIG_TAB_RE = re.compile(
    r"\b(Figure|Fig\.?|Table|Tab\.?|Eq\.?|Equation|Section|Sec\.?|§|Appendix)\s*"
    r"\(?(\d+(?:\.\d+)*)\)?(?![A-Za-z0-9])", re.IGNORECASE)
ZH_REF_RE = re.compile(r"(图|表|式|第)\s*\(?([\d]+(?:\.\d+)*|[A-Z])\s*(节|章|\))?|"
                       r"(\d+(?:\.\d+)*)\s*(节|章)")
URL_RE = re.compile(r"(https?://[^\s)）]+|doi:\s*10\.\d{4,9}/[^\s]+|10\.\d{4,9}/[^\s]+)", re.IGNORECASE)
MATH_RE = re.compile(r"(\$[^$\n]{1,120}\$|\\\([^)]{1,160}\\\)|\\\[[^\]]{1,240}\\\]|⟦EQ:[A-Za-z0-9_\-]+\]⟧)")
LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+")
EQ_NUM_RE = re.compile(r"\((\d{1,3}(?:\.\d+)?)\)")


def _norm_num(tok: str) -> str:
    return tok.replace(",", "").replace("，", "").lower()


def protected_tokens(text: str, lang: str) -> dict:
    scan = text.replace("（", "(").replace("）", ")").replace("［", "[").replace("］", "]")
    nums = [_norm_num(m.group(1)) for m in NUM_RE.finditer(scan)]
    words = []
    for m in re.finditer(r"\b(" + "|".join(NUM_WORDS) + r")\b", scan, re.IGNORECASE):
        words.append(NUM_WORDS[m.group(1).lower()])
    cites = []
    for m in CITE_BRACKET_RE.finditer(scan):
        body = re.sub(r"[–—−~]", "-", m.group(0))
        cites.append(body)
    author_years = [f"{m.group(1)}|{m.group(2)}{m.group(3)}" for m in AUTHOR_YEAR_RE.finditer(scan)]
    refs = []
    for m in FIG_TAB_RE.finditer(scan):
        typ = m.group(1).lower().rstrip(".")
        typ = {"fig": "figure", "figure": "figure", "tab": "table", "table": "table",
               "eq": "equation", "equation": "equation", "sec": "section",
               "section": "section", "§": "section", "appendix": "appendix"}.get(typ, typ)
        refs.append(f"{typ}:{m.group(2)}")
    for m in ZH_REF_RE.finditer(scan):
        if m.group(1):
            k = m.group(1)
            typ = {"图": "figure", "表": "table", "式": "equation", "第": "section"}[k]
            refs.append(f"{typ}:{m.group(2)}")
        elif m.group(4):
            refs.append(f"section:{m.group(4)}")
    urls = [m.group(0) for m in URL_RE.finditer(text)]
    math = [m.group(0) for m in MATH_RE.finditer(text)]
    latex = LATEX_CMD_RE.findall(" ".join(math)) if math else []
    eq_nums = [m.group(1) for m in EQ_NUM_RE.finditer(text)]
    return {"numbers": nums, "number_words": words, "citations": cites,
            "author_years": author_years, "refs": refs, "urls": urls,
            "math": math, "latex_cmds": latex, "eq_numbers": eq_nums}


def multiset_diff(src: list[str], tgt: list[str]) -> tuple[list[str], list[str]]:
    """Return (missing_in_target, extra_in_target) for multisets of strings."""
    from collections import Counter
    cs, ct = Counter(src), Counter(tgt)
    missing = list((cs - ct).elements())
    extra = list((ct - cs).elements())
    return missing, extra


# ---------------------------------------------------------------------------
# io
# ---------------------------------------------------------------------------
def read_jsonl(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    out = []
    with p.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def write_jsonl(path: str | Path, rows: list[dict]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_json(path: str | Path, obj) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def read_json(path: str | Path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def md_escape(s: str) -> str:
    return s.replace("|", "\\|")
