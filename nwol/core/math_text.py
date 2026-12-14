from __future__ import annotations

import bisect
import re

from config import settings


_FOMAML_META_GRADIENT_SPLIT_RE = re.compile(
    r"\bg\s*FOMAM\s*\$+\s*L\s*=\s*g\s*\$+\s*k\b"
)
_FOMAML_META_GRADIENT_PLAIN_RE = re.compile(
    r"\bg\s*FOMAM\s*L\s*=\s*g\s*k\b"
)
# Une suite de variables à indices et exposants hors formule (« x_i^2 y_{j} »).
# Le corps d'un indice et les lettres d'une variable sont POSSESSIFS (`{1,20}+`,
# `{1,3}+`) : rendre au moteur une lettre d'un indice pour en faire la variable
# suivante ne mène jamais à une autre correspondance (la lettre rendue n'est
# ni `_` ni `^`), mais le moteur essayait toutes ces coupures — « a » + « _bc »×80
# + « _ . » prenait 1,9 s, et la croissance est en n⁵, GIL tenu : une sortie du
# modèle de 600 caractères gelait le serveur plusieurs minutes (B5). Mêmes
# correspondances qu'avant (test différentiel, tests/services/test_math_text_redos.py).
_SCRIPTED_RUN_RE = re.compile(
    r"(?<![$\\\w])"
    r"("
    r"(?:[A-Za-z]{1,3}+(?:[_^](?:\{[^{}$\n]{1,40}+\}|[A-Za-z0-9]{1,20}+))+){1,5}"
    r")"
    r"(?![$\w])"
)
_BARE_SQRT_RE = re.compile(
    r"(?<![$\\])"
    r"(\\sqrt\s*\{[^{}$\n]{1,40}\}(?:\s*[_^]\{[^{}$\n]{1,40}\})?)"
    r"(?!\$)"
)
_SQRT_DK_FRAGMENT_RE = re.compile(r"\^\{\s*√\s*\}_\{\s*d\s*\}_\{\s*k\s*\}")
_SQRT_DK_UNICODE_RE = re.compile(r"√\s*_?\{\s*d\s*\}\s*_?\{\s*k\s*\}")
_MALFORMED_ORPHAN_SQRT_DK_RE = re.compile(
    r"(?<![$\\\w])[_^]\s*\{\s*\\+sqrt\s*\{\s*\}\s*"
    r"(?:_\s*\{\s*d\s*k\s*\}|_\s*\{\s*d\s*\}\s*_\s*\{\s*k\s*\}|_\s*d\s*k)"
    r"\s*\}\s*[\.,;:]?",
    re.I,
)
_REPAIRED_ORPHAN_SQRT_DK_RE = re.compile(
    r"(?<![$\\\w])[_^]\s*\{\s*\\+sqrt\s*\{\s*d\s*_\s*k\s*\}\s*\}\s*[\.,;:]?",
    re.I,
)
_EMPTY_SQRT_COMMAND_RE = re.compile(r"\\+sqrt\s*\{\s*\}")
_ONE_OVER_SQRT_DK_TEXT_RE = re.compile(
    r"\b1\s*(?:/|\s+of\s+)?\s*√\s*\(?\s*d\s*(?:_\s*\{?\s*k\s*\}?|\{\s*k\s*\})\s*\)?",
    re.I,
)
_ONE_OVER_LATEX_SQRT_DK_RE = re.compile(
    r"\b1\s*(?:/|\s+of\s+)?\s*"
    r"\\sqrt\s*\{\s*d\s*(?:_\s*\{?\s*k\s*\}?|\{\s*k\s*\})?\s*\}"
    r"(?:\s*_\{\s*k\s*\})?",
    re.I,
)
_SQRT_DK_TEXT_RE = re.compile(
    r"(?<![$\\])√\s*\(?\s*d\s*(?:_\s*\{?\s*k\s*\}?|\{\s*k\s*\})\s*\)?",
    re.I,
)
_PLAIN_SQRT_PAREN_RE = re.compile(
    r"(?<![$\\\w])sqrt\s*\(\s*([^()$\n]{1,80})\s*\)(?!\s*\$)",
    re.I,
)
# Prose word (≥5 chars) followed by OCR-noise superscript ^{N} outside math.
# Example: "gradients^{4}" → "gradients"  (footnote ref, not math exponent)
# A match only ever starts at a run of letters, or one letter in when the run
# follows `$`, `{` or `\` (the second lookbehind group): every later start in
# the same run reaches the same end, so it fails the same way. Without it, a
# long word with no `^` was rescanned from each of its letters — quadratic,
# 250 ms for a 4 000-letter word (B5). Same matches as the plain pattern
# (differential test, tests/services/test_hostile_inputs.py).
_PROSE_WORD_OCR_SUPERSCRIPT_RE = re.compile(
    r"(?<![${\\])(?:(?<![A-Za-z])|(?<=[^A-Za-z][A-Za-z])|(?<=\A[A-Za-z]))"
    r"([A-Za-z]{5,}+)\s*\^\{?([1-9][0-9]?)\}?(?![A-Za-z0-9_{])",
)
# Bare open bracket followed by digit appended to a variable name (no closing ]).
# Example: "d_k[3"  →  "d_k"  (OCR bracket artifact, not array indexing)
# The matches of `([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)?)\[(\d+)(?!\])`, found
# in linear time by `_variable_bare_bracket_matches` (B5).
_ALNUM_RUN_RE = re.compile(r"[A-Za-z0-9]+")
_FIRST_LETTER_RE = re.compile(r"[A-Za-z]")
_BARE_BRACKET_TAIL_RE = re.compile(r"(?:_[A-Za-z0-9]+)?\[(\d+)(?!\])")


def repair_common_inline_math_artifacts(text: str | None) -> str:
    """Repair common LLM/OCR math artifacts before persistence or UI rendering.

    A text longer than `settings.MATH_REPAIR_MAX_CHARS` is returned as is: the
    repaired fields (question, choices, expected answer, cards) are a few
    hundred characters, and several patterns below scan quadratically on a long
    run of letters (B5)."""
    if not text:
        return ""
    if len(str(text)) > settings.MATH_REPAIR_MAX_CHARS:
        return str(text)

    repaired = _repair_split_fomaml_meta_gradient(str(text))
    repaired = _repair_undelimited_fomaml_meta_gradient(repaired)
    repaired = _strip_prose_word_ocr_superscripts(repaired)
    repaired = _strip_variable_bare_brackets(repaired)
    repaired = _repair_common_sqrt_fragments(repaired)
    repaired = _remove_malformed_orphan_sqrt_scripts(repaired)
    repaired = _wrap_plain_sqrt_functions(repaired)
    repaired = _wrap_bare_sqrt_commands(repaired)
    repaired = _wrap_undelimited_script_runs(repaired)
    return repaired


_MATH_SIGNAL_RE = re.compile(
    r"\$[^$\n]{1,200}\$|\\[A-Za-z]{2,}|[_^{}=<>]|[∑∫√∞≈≠≤≥→←↔∈∉∀∃αβγδλμσφψω]"
)


def _repair_split_fomaml_meta_gradient(text: str) -> str:
    return _FOMAML_META_GRADIENT_SPLIT_RE.sub(r"$g^{FOMAML}=g^k$", text)


def _repair_undelimited_fomaml_meta_gradient(text: str) -> str:
    parts: list[str] = []
    cursor = 0
    for start, end in _math_ranges(text):
        if cursor < start:
            parts.append(_FOMAML_META_GRADIENT_PLAIN_RE.sub(r"$g^{FOMAML}=g^k$", text[cursor:start]))
        parts.append(text[start:end])
        cursor = end

    if cursor < len(text):
        parts.append(_FOMAML_META_GRADIENT_PLAIN_RE.sub(r"$g^{FOMAML}=g^k$", text[cursor:]))

    return "".join(parts) if parts else _FOMAML_META_GRADIENT_PLAIN_RE.sub(r"$g^{FOMAML}=g^k$", text)


def _math_ranges(text: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    mode: str | None = None
    start = 0
    index = 0

    while index < len(text):
        if mode is None:
            if text.startswith(r"\(", index):
                mode = r"\)"
                start = index
                index += 2
                continue
            if text.startswith(r"\[", index):
                mode = r"\]"
                start = index
                index += 2
                continue
            if text.startswith("$$", index) and not _is_escaped(text, index):
                mode = "$$"
                start = index
                index += 2
                continue
            if text[index] == "$" and not _is_escaped(text, index):
                mode = "$"
                start = index
                index += 1
                continue
            index += 1
            continue

        if mode in {r"\)", r"\]"}:
            if text.startswith(mode, index):
                ranges.append((start, index + 2))
                mode = None
                index += 2
                continue
        elif mode == "$$":
            if text.startswith("$$", index) and not _is_escaped(text, index):
                ranges.append((start, index + 2))
                mode = None
                index += 2
                continue
        elif mode == "$" and text[index] == "$" and not _is_escaped(text, index):
            ranges.append((start, index + 1))
            mode = None
            index += 1
            continue

        index += 1

    return ranges


def _repair_common_sqrt_fragments(text: str) -> str:
    def replace_one_over_sqrt(match: re.Match[str]) -> str:
        return r"$\frac{1}{\sqrt{d_k}}$"

    text = _ONE_OVER_SQRT_DK_TEXT_RE.sub(replace_one_over_sqrt, text)
    text = _ONE_OVER_LATEX_SQRT_DK_RE.sub(replace_one_over_sqrt, text)
    text = re.sub(
        r"\b1\s+of\s+" + _SQRT_DK_FRAGMENT_RE.pattern,
        replace_one_over_sqrt,
        text,
    )
    text = re.sub(
        r"\b1\s*/\s*" + _SQRT_DK_FRAGMENT_RE.pattern,
        replace_one_over_sqrt,
        text,
    )
    text = _SQRT_DK_FRAGMENT_RE.sub(lambda _match: r"$\sqrt{d_k}$", text)
    text = _SQRT_DK_UNICODE_RE.sub(lambda _match: r"$\sqrt{d_k}$", text)
    text = _SQRT_DK_TEXT_RE.sub(lambda _match: r"$\sqrt{d_k}$", text)
    text = re.sub(r"\\sqrt\s*\{\s*d\s*\}_\{?\s*k\s*\}?", lambda _match: r"\sqrt{d_k}", text)
    # \sqrt{}_{dk} or \sqrt{}_dk (empty braces, subscript outside) → \sqrt{d_k}.
    # Keep already-delimited empty-sqrt spans unrenderable so the UI can reject
    # them instead of silently showing a guessed formula.
    for pattern in (
        r"\\sqrt\s*\{\s*\}\s*_\s*\{\s*d\s*k\s*\}",
        r"\\sqrt\s*\{\s*\}\s*_\s*\{\s*d\s*\}\s*_\s*\{\s*k\s*\}",
        r"\\sqrt\s*\{\s*\}\s*_\s*d\s*k\b",
    ):
        text = _wrap_matches_outside_math(
            text,
            re.compile(pattern, re.I),
            lambda _match: r"\sqrt{d_k}",
        )
    return text


def _remove_malformed_orphan_sqrt_scripts(text: str) -> str:
    original = text
    text = _wrap_matches_outside_math(text, _MALFORMED_ORPHAN_SQRT_DK_RE, lambda _match: "")
    text = _wrap_matches_outside_math(text, _REPAIRED_ORPHAN_SQRT_DK_RE, lambda _match: "")
    if text == original:
        return text
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text)
    text = re.sub(r"\b(dot|scale)\s+\.\s+", r"\1 ", text, flags=re.I)
    return text.strip()


def _wrap_bare_sqrt_commands(text: str) -> str:
    return _wrap_matches_outside_math(text, _BARE_SQRT_RE, lambda match: f"${match.group(1).strip()}$")


def _strip_prose_word_ocr_superscripts(text: str) -> str:
    """Remove OCR-noise superscripts from long prose words outside math spans.

    Turns 'gradients^{4}' → 'gradients'.  Leaves short variable names like
    x^{2} alone (they are caught by _wrap_undelimited_script_runs later).
    """
    return _wrap_matches_outside_math(
        text,
        _PROSE_WORD_OCR_SUPERSCRIPT_RE,
        lambda match: match.group(1),
    )


def _strip_variable_bare_brackets(text: str) -> str:
    """Remove bare open-bracket-digit OCR artifacts appended to variable names.

    Turns 'd_k[3' → 'd_k'.  Does not affect proper array indexing like 'a[3]'
    (those have a closing bracket and are not matched).
    """
    return _wrap_matches_outside_math(
        text,
        _variable_bare_bracket_matches(text),
        lambda match: match.group(1),
    )


class _Span:
    """A match found by hand: `start()`, `end()` and `group(1)` like `re.Match`."""

    __slots__ = ("_start", "_end", "_group")

    def __init__(self, start: int, end: int, group: str) -> None:
        self._start, self._end, self._group = start, end, group

    def start(self) -> int:
        return self._start

    def end(self) -> int:
        return self._end

    def group(self, index: int = 0) -> str:
        return self._group


def _variable_bare_bracket_matches(text: str):
    """The matches `re.finditer` would give for
    `([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)?)\[(\d+)(?!\])`, in linear time.

    A match starts at a letter, takes its whole run of letters and digits, then
    needs the tail (`_x`, `[`, digits) right after the run: whether it matches
    depends on the run only. So per run, only its first letter from the scan
    position is tried — the regex engine tried every letter of the run, each
    rescanning it to its end (quadratic on a long word, B5)."""
    position = 0
    for run in _ALNUM_RUN_RE.finditer(text):
        if run.end() <= position:
            continue
        letter = _FIRST_LETTER_RE.search(text, max(run.start(), position), run.end())
        if letter is None:
            continue
        tail = _BARE_BRACKET_TAIL_RE.match(text, run.end())
        if tail is None:
            continue
        bracket = text.index("[", run.end())
        yield _Span(letter.start(), tail.end(), text[letter.start() : bracket])
        position = tail.end()


def _wrap_plain_sqrt_functions(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        value = match.group(1).strip()
        if not value:
            return match.group(0)
        return rf"$\sqrt{{{value}}}$"

    return _wrap_matches_outside_math(text, _PLAIN_SQRT_PAREN_RE, repl)


def _wrap_undelimited_script_runs(text: str) -> str:
    in_math = _math_membership(text)
    parts: list[str] = []
    cursor = 0
    for match in _SCRIPTED_RUN_RE.finditer(text):
        if in_math(match.start()):
            continue
        expression = match.group(1)
        if "@" in expression or _looks_like_false_script_expression(expression):
            continue
        parts.append(text[cursor : match.start()])
        parts.append(f"${expression}$")
        cursor = match.end()
    parts.append(text[cursor:])
    return "".join(parts)


def _wrap_matches_outside_math(text: str, pattern, replacement) -> str:
    """Replace the matches of `pattern` (a compiled regex, or the matches
    themselves) that do not start inside a formula."""
    in_math = _math_membership(text)
    parts: list[str] = []
    cursor = 0
    matches = pattern.finditer(text) if isinstance(pattern, re.Pattern) else pattern
    for match in matches:
        if in_math(match.start()):
            continue
        parts.append(text[cursor : match.start()])
        parts.append(replacement(match))
        cursor = match.end()
    parts.append(text[cursor:])
    return "".join(parts)


def _looks_like_false_script_expression(expression: str) -> bool:
    return not bool(re.search(r"[_^](?:\{[^{}$\n]{1,40}\}|[A-Za-z0-9]{1,20})", expression))


def _math_membership(text: str):
    """`in_math(position)`: is it inside one of the text's formulas? The ranges
    are disjoint and sorted: a binary search, not a scan of every range per
    match (quadratic with many formulas and many matches, B5)."""
    ranges = _math_ranges(text)
    starts = [start for start, _end in ranges]

    def in_math(position: int) -> bool:
        index = bisect.bisect_right(starts, position) - 1
        return index >= 0 and position < ranges[index][1]

    return in_math


def _is_escaped(text: str, index: int) -> bool:
    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and text[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


# ---------------------------------------------------------------------------
# Unicode → LaTeX normalisation et qualité des formules.
# (Anciennement document/postprocess/{math_normalizer,latex_quality}.py ;
#  rapatriés ici lors du passage au lecteur page-par-page, sans dépendance
#  au moteur d'extraction supprimé.)
# ---------------------------------------------------------------------------

_UNICODE_TO_LATEX: dict[str, str] = {
    # Flèches
    "←": r"\leftarrow", "↑": r"\uparrow", "→": r"\rightarrow", "↓": r"\downarrow",
    "↔": r"\leftrightarrow", "↦": r"\mapsto", "⇒": r"\Rightarrow", "⇔": r"\Leftrightarrow",
    "⟹": r"\Longrightarrow", "⟺": r"\Longleftrightarrow",
    # Relations et ensembles
    "≠": r"\neq", "≈": r"\approx", "≅": r"\cong", "∼": r"\sim", "≃": r"\simeq",
    "≡": r"\equiv", "≤": r"\leq", "≥": r"\geq", "≦": r"\leq", "≧": r"\geq",
    "≪": r"\ll", "≫": r"\gg", "∝": r"\propto", "∥": r"\parallel", "⊥": r"\perp",
    "∈": r"\in", "∉": r"\notin", "∋": r"\ni", "⊂": r"\subset", "⊆": r"\subseteq",
    "⊄": r"\nsubset", "⊃": r"\supset", "⊇": r"\supseteq", "⊈": r"\nsubseteq",
    "⊉": r"\nsupseteq", "∪": r"\cup", "∩": r"\cap", "∅": r"\emptyset", "∖": r"\setminus",
    "∀": r"\forall", "∃": r"\exists", "∄": r"\nexists", "∴": r"\therefore", "∵": r"\because",
    "ℕ": r"\mathbb{N}", "ℤ": r"\mathbb{Z}", "ℚ": r"\mathbb{Q}", "ℝ": r"\mathbb{R}",
    "ℂ": r"\mathbb{C}", "ℙ": r"\mathbb{P}",
    # Opérateurs
    "±": r"\pm", "∓": r"\mp", "×": r"\times", "⋅": r"\cdot", "·": r"\cdot", "÷": r"\div",
    "∞": r"\infty", "∑": r"\sum", "∏": r"\prod", "∫": r"\int", "∬": r"\iint",
    "∭": r"\iiint", "∮": r"\oint", "√": r"\sqrt", "∛": r"\sqrt[3]", "∜": r"\sqrt[4]",
    "∂": r"\partial", "∇": r"\nabla", "∆": r"\Delta", "∧": r"\wedge", "∨": r"\vee",
    "¬": r"\neg", "⌊": r"\lfloor", "⌋": r"\rfloor", "⌈": r"\lceil", "⌉": r"\rceil",
    "°": r"^\circ", "′": r"'", "″": r"''", "−": "-",
    # Lettres grecques minuscules
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta", "ε": r"\epsilon",
    "ζ": r"\zeta", "η": r"\eta", "θ": r"\theta", "ι": r"\iota", "κ": r"\kappa",
    "λ": r"\lambda", "μ": r"\mu", "ν": r"\nu", "ξ": r"\xi", "ο": "o", "π": r"\pi",
    "ρ": r"\rho", "ς": r"\varsigma", "σ": r"\sigma", "τ": r"\tau", "υ": r"\upsilon",
    "φ": r"\phi", "χ": r"\chi", "ψ": r"\psi", "ω": r"\omega", "ϕ": r"\varphi",
    "ϵ": r"\varepsilon", "ϑ": r"\vartheta",
    # Lettres grecques majuscules
    "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta", "Λ": r"\Lambda", "Ξ": r"\Xi",
    "Π": r"\Pi", "Σ": r"\Sigma", "Φ": r"\Phi", "Ψ": r"\Psi", "Ω": r"\Omega", "ℓ": r"\ell",
    # Suppléments
    "‖": r"\|", "∣": r"|", "⌀": r"\emptyset", "⟨": r"\langle", "⟩": r"\rangle",
    "⊕": r"\oplus", "⊗": r"\otimes", "⊙": r"\odot", "⌃": r"\wedge", "∐": r"\coprod",
    "⊔": r"\sqcup", "⊓": r"\sqcap", "≺": r"\prec", "≻": r"\succ", "⋯": r"\cdots", "…": r"\ldots",
    # Indices Unicode
    "₀": "_0", "₁": "_1", "₂": "_2", "₃": "_3", "₄": "_4", "₅": "_5", "₆": "_6",
    "₇": "_7", "₈": "_8", "₉": "_9", "₊": "_+", "₋": "_-", "₌": "_=", "₍": "_(", "₎": "_)",
    "ₐ": "_a", "ₑ": "_e", "ₕ": "_h", "ᵢ": "_i", "ⱼ": "_j", "ₖ": "_k", "ₗ": "_l",
    "ₘ": "_m", "ₙ": "_n", "ₒ": "_o", "ₚ": "_p", "ₛ": "_s", "ₜ": "_t", "ₓ": "_x",
    # Exposants Unicode
    "⁰": "^0", "¹": "^1", "²": "^2", "³": "^3", "⁴": "^4", "⁵": "^5", "⁶": "^6",
    "⁷": "^7", "⁸": "^8", "⁹": "^9", "⁺": "^+", "⁻": "^-", "⁼": "^=", "⁽": "^(",
    "⁾": "^)", "ⁱ": "^i", "ⁿ": "^n",
}

_MULTICHAR_UNICODE_TO_LATEX: dict[str, str] = {
    "̸=": r"\neq", "≠": r"\neq", "≮": r"\not<", "≯": r"\not>",
    "̸∈": r"\notin", "∉": r"\notin",
}
_MULTICHAR_REGEX_TO_LATEX: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"̸\s*="), r"\neq"),
    (re.compile(r"=\s*̸"), r"\neq"),
    (re.compile(r"̸\s*∈"), r"\notin"),
    (re.compile(r"∈\s*̸"), r"\notin"),
    (re.compile(r"<\s*̸"), r"\not<"),
    (re.compile(r">\s*̸"), r"\not>"),
)


# Les noms de commandes LaTeX que les modèles écrivent, sans backslash. Sert à
# démêler un échappement JSON d'une commande (`\t` + « heta » = `\theta` ?).
# Les symboles viennent de la table ci-dessus ; le reste est la structure
# (fonctions, polices, accents, délimiteurs, espaces) qu'aucun caractère
# Unicode ne porte.
LATEX_COMMANDS: frozenset[str] = frozenset(
    {
        match
        for value in (*_UNICODE_TO_LATEX.values(), *_MULTICHAR_UNICODE_TO_LATEX.values())
        for match in re.findall(r"\\([A-Za-z]+)", value)
    }
    | {
        # Lettres et symboles absents de la table
        "epsilon", "varrho", "varpi", "Upsilon", "hbar", "aleph", "imath", "jmath",
        "Re", "Im", "wp", "top", "bot", "angle", "prime", "star", "ast", "circ", "bullet",
        "dagger", "flat", "sharp", "natural", "infty", "dots", "vdots", "ddots", "cdots",
        "ldots", "colon", "mid", "nmid", "ne", "le", "ge", "leqslant", "geqslant", "nleq",
        "ngeq", "nsim", "ni", "notin", "subsetneq", "supsetneq", "land", "lor", "lnot",
        "implies", "iff", "to", "gets", "longrightarrow", "longleftarrow", "Longleftarrow",
        "Leftarrow", "rightleftharpoons", "uparrow", "downarrow", "vert", "Vert", "lvert",
        "rvert", "lVert", "rVert", "backslash", "setminus", "bigcup", "bigcap", "bigoplus",
        "bigotimes", "bigvee", "bigwedge", "coprod", "triangle", "square", "Box", "diamond",
        "models", "vdash", "dashv", "smile", "frown", "asymp", "doteq", "preceq", "succeq",
        "lesssim", "gtrsim", "therefore", "because", "nexists", "neg",
        # Fonctions et opérateurs nommés
        "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan", "sinh",
        "cosh", "tanh", "coth", "exp", "log", "ln", "lg", "lim", "liminf", "limsup", "max",
        "min", "sup", "inf", "arg", "argmax", "argmin", "det", "dim", "ker", "deg", "gcd",
        "hom", "Pr", "mod", "bmod", "pmod", "operatorname",
        # Structure : fractions, racines, sommes, matrices
        "frac", "dfrac", "tfrac", "cfrac", "binom", "dbinom", "tbinom", "sqrt", "sum",
        "prod", "int", "iint", "iiint", "oint", "partial", "nabla", "begin", "end",
        "left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr",
        "middle", "limits", "nolimits", "displaystyle", "textstyle", "scriptstyle",
        "substack", "stackrel", "overset", "underset", "atop", "choose", "cases",
        "langle", "rangle", "lfloor", "rfloor", "lceil", "rceil", "lbrace", "rbrace",
        # Polices, texte et accents
        "mathbb", "mathcal", "mathrm", "mathbf", "mathit", "mathsf", "mathtt", "mathfrak",
        "mathscr", "boldsymbol", "bm", "text", "textbf", "textit", "textrm", "texttt",
        "textsf", "emph", "mbox", "hat", "widehat", "check", "tilde", "widetilde", "bar",
        "overline", "underline", "vec", "overrightarrow", "overleftarrow", "dot", "ddot",
        "acute", "grave", "breve", "mathring", "overbrace", "underbrace", "boxed",
        "cancel", "not",
        # Espaces et sauts
        "quad", "qquad", "enspace", "thinspace", "space", "hspace", "vspace", "newline",
        "phantom", "hfill",
    }
)


_SPLIT_COMMAND_RE = re.compile(r"\\(?:\s+[A-Za-z]){2,}")
_SPACED_TEXT_CMD_RE = re.compile(r"\\t\s+e\s+x\s+t|\\tex\s+t|\\t\s+h\s+(?:e|ta)", re.I)
_ORPHAN_SCRIPT_RE = re.compile(r"^\s*(?:\${1,2})?\s*[_^]\{")
_EMPTY_SCRIPT_RUN_RE = re.compile(r"(?:\^\{\s*\}\s*\^|_\{\s*\}\s*_|_\{\s*['`]?_\{\s*\}\})")
_BROKEN_COMMAND_WITH_WORD_RE = re.compile(r"\\\s+[A-Za-z]\s+[A-Za-z](?:\s+[A-Za-z])?")
_SINGLE_EMPTY_SCRIPT_RE = re.compile(r"[A-Za-z0-9]\s*[_^]\{\s*\}")
_WORD_FRAGMENT_SUBSCRIPT_RE = re.compile(r"[_^]\{[A-Za-z]{5,}\}")
_NAKED_DOLLAR_MID_FORMULA_RE = re.compile(r"[A-Za-z0-9]\$[A-Za-z]")
