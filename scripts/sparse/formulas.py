"""公式与符号层：上下标重建、数学块判定、编号提取、Unicode→LaTeX 保真映射。"""

from __future__ import annotations

import re
import statistics

from . import model as M

MATH_CHARS = set(
    "∑∏∐∫∬∭∂∇√∛∜≤≥≠≈≉∝∈∉∋⊂⊃⊆⊇∪∩∞±∓×÷→←↔⇒⇔∀∃∅⊥∥≪≫≅≡⌈⌉⌊⌋"
    "αβγδεζηθικλμνξοπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ"
    "^_⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉"
)
SYMBOLS = {
    "∑": r"\sum", "∏": r"\prod", "∫": r"\int", "∬": r"\iint", "∂": r"\partial",
    "∇": r"\nabla", "√": r"\sqrt", "∞": r"\infty", "≤": r"\le", "≥": r"\ge",
    "≠": r"\ne", "≈": r"\approx", "∝": r"\propto", "∈": r"\in", "∉": r"\notin",
    "⊂": r"\subset", "⊃": r"\supset", "⊆": r"\subseteq", "⊇": r"\supseteq",
    "∪": r"\cup", "∩": r"\cap", "×": r"\times", "÷": r"\div", "±": r"\pm",
    "∓": r"\mp", "→": r"\rightarrow", "←": r"\leftarrow", "↔": r"\leftrightarrow",
    "⇒": r"\Rightarrow", "⇔": r"\Leftrightarrow", "∀": r"\forall", "∃": r"\exists",
    "∅": r"\emptyset", "⊥": r"\perp", "∥": r"\parallel", "≪": r"\ll", "≫": r"\gg",
    "≅": r"\cong", "≡": r"\equiv", "·": r"\cdot", "…": r"\ldots", "°": r"^{\circ}",
    "′": "'", "″": "''",
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta", "ε": r"\epsilon",
    "ζ": r"\zeta", "η": r"\eta", "θ": r"\theta", "ι": r"\iota", "κ": r"\kappa",
    "λ": r"\lambda", "μ": r"\mu", "ν": r"\nu", "ξ": r"\xi", "π": r"\pi", "ρ": r"\rho",
    "σ": r"\sigma", "τ": r"\tau", "υ": r"\upsilon", "φ": r"\varphi", "χ": r"\chi",
    "ψ": r"\psi", "ω": r"\omega", "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta",
    "Λ": r"\Lambda", "Ξ": r"\Xi", "Π": r"\Pi", "Σ": r"\Sigma", "Φ": r"\Phi",
    "Ψ": r"\Psi", "Ω": r"\Omega",
}
EQ_NUMBER = re.compile(r"\(\s*(?:[0-9]+(?:\.[0-9]+)*[a-z]?|[A-Z]\.[0-9]+)\s*\)\s*$")
EQ_REF = re.compile(r"(?:Eq\.?|Equation|公式|式)\s*[（(]\s*([0-9]+(?:[.\-][0-9]+)*|[A-Z]\.[0-9]+)\s*[)）]")
CITATION_SUP = re.compile(r"^[\[\(（【]?\s*[\d,，\-–—\s*†‡]+\s*[\]\)）】]?$")


def math_score(text: str) -> float:
    if not text:
        return 0.0
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return 0.0
    hits = sum(1 for c in chars if c in MATH_CHARS)
    digits = sum(1 for c in chars if c.isdigit())
    ops = sum(1 for c in chars if c in "=+-*/^_()[]{}<>")
    return (hits + 0.35 * ops) / len(chars)


def render_spans(spans, line_size: float) -> str:
    """把 span 序列还原成带 ^{}/_{} 的富文本。

    角标是逐字形拆段的（“[” “1” “]” 三个 span 各一个小字号），必须先按位置合并成
    一个角标块再判定，否则会渲染成 ^{[}[1]^{]} 这种破碎形式。
    """
    if not spans:
        return ""
    weights = [(s["size"], len(s["text"])) for s in spans if s["text"].strip()]
    if not weights:
        return "".join(s["text"] for s in spans)
    body = statistics.median([w[0] for w in weights for _ in range(min(w[1], 40))])
    body_center = statistics.median([(s["bbox"][1] + s["bbox"][3]) / 2 for s in spans]) or 0

    chunks = []  # [kind, bbox, text]，kind: base / sup / sub
    for sp in spans:
        txt = sp["text"]
        if not txt:
            continue
        size = sp["size"]
        center = (sp["bbox"][1] + sp["bbox"][3]) / 2
        kind = "base"
        if size < 0.86 * body and txt.strip():
            dy = center - body_center
            if dy < -0.10 * body:
                kind = "sup"
            elif dy > 0.10 * body:
                kind = "sub"
        if kind != "base" and chunks and chunks[-1][0] == kind:
            last = chunks[-1]
            gap = sp["bbox"][0] - last[1][2]
            same_row = abs(center - (last[1][1] + last[1][3]) / 2) < 0.09 * body
            cite_like = bool(re.fullmatch(r"[\[\]()（）\d,，\-–—−]{1,24}", (last[2] + txt).strip() or "x"))
            if same_row and (gap < 1.6 * max(size, 0.4) or (cite_like and gap < 14 * max(size, 0.4))):
                last[2] += txt
                last[1] = (last[1][0], min(last[1][1], sp["bbox"][1]),
                           sp["bbox"][2], max(last[1][3], sp["bbox"][3]))
                continue
        chunks.append([kind, tuple(sp["bbox"]), txt])

    out = []
    for kind, bbox, txt in chunks:
        s = txt.strip()
        if kind == "sup":
            if re.fullmatch(r"[\[（(]\s*\d{1,3}(?:\s*[,，\-–—−]\s*\d{1,3})*\s*[\]）)]", s):
                out.append("[" + re.sub(r"[^\d,，\-–—−]", "", s) + "]")   # 引用角标 [1] / [31−34]
            else:
                out.append("^{" + txt + "}" if len(s) <= 14 else txt)
        elif kind == "sub":
            out.append("_{" + txt + "}" if len(s) <= 14 else txt)
        else:
            out.append(txt)
    s = "".join(out)
    # 区间角标常被中间的连字符段打断，渲染成 "^{[31}−^{34]}"；统一修回 "[31−34]"
    s = re.sub(r"\^\{[\[（(]?\s*(\d{1,3})\s*\}[−–—\-]\^\{[\]）)]?\s*(\d{1,3})\s*\]?\}?", r"[\1-\2]", s)
    s = re.sub(r"\^\{[\[（(]?\s*(\d{1,3})\s*\]?\}?\s*[−–—\-]\s*\^\{[\[（(]?\s*(\d{1,3})\s*\]?\}?",
               r"[\1-\2]", s)
    return s


def to_latex(text: str) -> str:
    """保真优先的 LaTeX 近似：只替换符号，不重排结构、不猜语义。"""
    out = []
    for ch in text:
        if ch in SYMBOLS:
            out.append(" " + SYMBOLS[ch] + " ")
        else:
            out.append(ch)
    s = "".join(out)
    s = re.sub(r"[ \t]+", " ", s)
    s = s.replace("^ {", "^{").replace("_ {", "_{")
    # \sqrt 后的被开方项补花括号（\sqrt dk → \sqrt{dk}）
    s = re.sub(r"\\sqrt\s+([A-Za-z0-9]+)", r"\\sqrt{\1}", s)
    # 上下标错位：sqrt{d}_{k} → sqrt{d_{k}}；连续 ^{a}^{b} → ^{a_{b}}
    s = re.sub(r"\\sqrt\{([^{}]+)\}_\{([^{}]+)\}", r"\\sqrt{\1_{\2}}", s)
    s = re.sub(r"\^\{([^{}]+)\}\^\{([^{}]+)\}", r"^{\1_{\2}}", s)
    # 常见函数名按数学排版写（sin→\sin，softmax→\mathrm{softmax}）
    for fn, tex in (
        ("sin", r"\sin"), ("cos", r"\cos"), ("tan", r"\tan"), ("log", r"\log"),
        ("ln", r"\ln"), ("exp", r"\exp"), ("max", r"\max"), ("min", r"\min"),
        ("softmax", r"\mathrm{softmax}"), ("argmax", r"\operatorname*{argmax}"),
        ("lim", r"\lim"), ("sup", r"\sup"), ("inf", r"\inf"),
    ):
        s = re.sub(rf"(?<![A-Za-z\\]){fn}\s*\(", lambda m, tex=tex: tex + "(", s)
    return s.strip()


def split_number(text: str):
    """剥离公式尾部编号，返回 (正文, 编号)。"""
    m = EQ_NUMBER.search(text)
    if not m:
        return text.strip(), None
    body = text[: m.start()].strip()
    return body, m.group().strip().strip("()（）").strip()


def looks_display_equation(unit: dict, col_box, body_size: float, lang: str) -> bool:
    text = unit.get("text_plain") or unit["text"]
    t = text.strip()
    if not t or len(t) > 320:
        return False
    if not EQ_NUMBER.search(t):
        if t[-1:] in "。．.!！?？" and lang == "zh":
            return False
        if t[-1:] in ".!?" and lang == "en" and len(t) > 60:
            return False
    # 带句读、成句的长文本不是公式：连续小写词、方括号标记（[CLS]/[SEP]）都是正文
    words = len(re.findall(r"[A-Za-z]{2,}", t))
    if len(re.findall(r"[\[\]]", t)) >= 3:
        return False
    if re.search(r"[a-z]{2,}\s+[a-z]{2,}\s+[a-z]{2,}", t):
        return False
    if words >= 18:
        return False
    score = math_score(t)
    has_eq = "=" in t or "≈" in t or "≡" in t
    if not has_eq and score < 0.32:
        return False
    if score < 0.10 and not has_eq:
        return False
    if col_box is None:
        return has_eq and score >= 0.18
    c0, c1 = col_box
    col_w = max(1.0, c1 - c0)
    centered = abs(M.cx(unit["bbox"]) - (c0 + c1) / 2) < 0.13 * col_w
    indented = unit["bbox"][0] > c0 + 2.2 * body_size
    numbered = bool(EQ_NUMBER.search(t))
    return numbered or (centered and (has_eq or score >= 0.35)) or (indented and has_eq)


def build_equation(unit: dict, eq_index: int) -> dict:
    plain = unit["text_plain"]
    rich = unit.get("text") or plain          # 富文本里才有 ^{}/_{} 上下标
    body, number = split_number(plain)
    body_rich = EQ_NUMBER.sub("", rich).strip()
    latex = to_latex(body_rich or body)
    return {
        "id": f"E{eq_index:03d}",
        "page": unit["page"],
        "bbox": unit["bbox"],
        "column": unit.get("column"),
        "raw": body,
        "raw_rich": body_rich,
        "raw_with_scripts": body_rich,
        "latex": latex,
        "number": number,
        "method": unit.get("method", "text_layer"),
        "confidence": unit.get("confidence", "high"),
        "number_unresolved": number is None,
    }
