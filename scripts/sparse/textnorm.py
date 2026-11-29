"""文本修复层：连字/软连字符、行末断词、粘连单词、中文字符间空格、标点后缺空格。

所有判定都以“本文档自己的用词统计”为证据：同一个词在文中多处出现时，能反推出行末断词该不该连；
不靠固定词典，也不靠模型猜。
"""

from __future__ import annotations

import re
from collections import Counter

from . import model as M

# 行末只有一个连字符、且后半截以小写开头时，这些前缀应保留连字符（self-attention 这类真复合词）
KEEP_HYPHEN_PREFIXES = {
    "self", "multi", "non", "pre", "post", "cross", "well", "ill", "high", "low", "state",
    "end", "semi", "sub", "anti", "auto", "bi", "co", "inter", "intra", "micro", "macro",
    "ultra", "hyper", "quasi", "pseudo", "meta", "neo", "proto", "iso", "homo", "hetero",
    "single", "double", "triple", "two", "three", "four", "one", "zero", "few", "many",
    "long", "short", "large", "small", "fine", "coarse", "deep", "shallow", "real", "open",
    "closed", "rule", "data", "model", "task", "layer", "token", "word", "character",
    "sentence", "graph", "tree", "feature", "label", "class", "domain", "source", "target",
    "input", "output", "zero", "few", "shot", "self", "cross",
}

# 粘连单词修复时不能当前缀的常用词（否则 "in formation" 会被并成 "information"）
COMMON_WORDS = {
    "a", "an", "the", "of", "to", "in", "on", "at", "by", "for", "with", "from", "as", "is",
    "are", "was", "were", "be", "been", "and", "or", "not", "no", "but", "if", "then", "than",
    "that", "this", "these", "those", "it", "its", "we", "our", "you", "they", "their", "he",
    "she", "his", "her", "can", "may", "will", "would", "should", "could", "do", "does", "did",
    "have", "has", "had", "also", "more", "most", "less", "such", "so", "up", "out", "over",
    "under", "about", "into", "per", "via", "both", "each", "all", "any", "some", "same",
    "图", "表", "式", "第", "节", "章", "页",
}

LIG_RE = re.compile(r"[ﬁﬂﬀﬃﬄ]")
WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’]*")
HYPH_RE = re.compile(r"[A-Za-z][A-Za-z]*(?:-[A-Za-z][A-Za-z]*)+")
CJK_GAP_RE = re.compile(r"(?<=[\u3400-\u4dbf\u4e00-\u9fff]) +(?=[\u3400-\u4dbf\u4e00-\u9fff])")


def build_lexicon(texts: list[str]) -> dict:
    words, hyph = Counter(), Counter()
    for t in texts:
        if not t:
            continue
        for w in WORD_RE.findall(t):
            words[w.lower()] += 1
        for h in HYPH_RE.findall(t):
            hyph[h.lower()] += 1
    return {"words": words, "hyph": hyph}


def _decide(prefix: str, nxt: str, lex: dict) -> str:
    """返回连接形式：'join'（去掉连字符直接拼）、'hyphen'（保留连字符）、'space'（去掉连字符加空格）。"""
    joined = prefix + nxt
    hyph = prefix + "-" + nxt
    jf = lex["words"].get(joined.lower(), 0) if lex else 0
    hf = lex["hyph"].get(hyph.lower(), 0) if lex else 0
    if nxt[:1].islower():
        if hf >= 2 and hf >= jf:
            return "hyphen"
        if jf >= 1:
            return "join"
        if prefix.lower() in KEEP_HYPHEN_PREFIXES:
            return "hyphen"
        return "join" if len(prefix) >= 3 else "space"
    # 后半截大写：缩写被行末切断（MAT-ERIAL / VERI-CUT）优先直接拼回
    if prefix.isupper() and nxt[:1].isupper() and jf >= 1:
        return "join"
    if hf >= 1:
        return "hyphen"
    if jf >= 1:
        return "join"
    return "hyphen"


def dehyphenate(text: str, lex: dict) -> str:
    def repl(m):
        prefix, nxt = m.group(1), m.group(2)
        mode = _decide(prefix, nxt, lex)
        if mode == "join":
            return prefix + nxt
        if mode == "space":
            return prefix + " " + nxt
        return prefix + "-" + nxt

    return re.sub(r"([A-Za-z][A-Za-z]{1,})-\s+([A-Za-z][A-Za-z]{1,})", repl, text)


def repair_split_words(text: str, lex: dict) -> str:
    """修复“少了连字符的断词”：lan guage → language。

    只在“拼起来是本文档常用词、前半截单独几乎不出现”时动手，避免把正常的两个词粘在一起。
    """
    words = lex["words"]

    def repl(m):
        a, b = m.group(1), m.group(2)
        joined = a + b
        if a.lower() in COMMON_WORDS or len(a) < 2 or len(joined) < 6:
            return m.group(0)
        if words.get(joined.lower(), 0) >= 4 and words.get(a.lower(), 0) <= 3:
            return joined
        return m.group(0)

    return re.sub(r"\b([A-Za-z][a-z]{1,10}) ([a-z][a-z]{2,12})\b", repl, text)


def normalize(text: str, lex: dict | None = None) -> str:
    """段落/题注/文献文本的统一修复。不改标点体系，只修断词与多余空白。"""
    if not text:
        return text
    s = M.clean_text(text)
    s = re.sub(r"[ \t]+", " ", s).strip()
    s = CJK_GAP_RE.sub("", s)                      # 汉字之间被字距拆出来的空格
    s = re.sub(r"(?<=[\u3400-\u4dbf\u4e00-\u9fff])(?=[A-Za-z])", " ", s)
    s = re.sub(r"(?<=[A-Za-z])(?=[\u3400-\u4dbf\u4e00-\u9fff])", " ", s)
    if lex:
        s = dehyphenate(s, lex)
        s = repair_split_words(s, lex)
    s = re.sub(r"([A-Za-z0-9]),([A-Z])", r"\1, \2", s)       # Akbik,Duncan → Akbik, Duncan
    s = re.sub(r"([a-z]),([A-Za-z])", r"\1, \2", s)          # Blythe,and → Blythe, and
    s = re.sub(r"([A-Za-z0-9]);([A-Z])", r"\1; \2", s)
    s = re.sub(r"((?:19|20)\d{2})\.([A-Z][a-z])", r"\1. \2", s)  # 2018.Contextual → 2018. Contextual
    s = re.sub(r"([a-z]{2})\.([A-Z][a-z]+)", r"\1. \2", s)    # labeling.In → labeling. In
    s = re.sub(r"[ \t]+", " ", s).strip()
    return s


def normalize_heading(text: str, lex: dict | None = None) -> str:
    return normalize(text, lex)
