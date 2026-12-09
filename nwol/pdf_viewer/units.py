# pdf_viewer/units.py — Les unités de lecture d'une page (lot G, G1)
#
# Le mode Intensif vérifie la compréhension unité par unité : un paragraphe, à
# défaut un tiers de page, à défaut la page. Les unités sont reconstruites ICI,
# à partir des boîtes de mots que rend `PdfDocument.words` (points PDF, origine
# en haut à gauche) — aucune dépendance de plus, aucune reconstruction du
# document : le lecteur affiche toujours la page telle quelle, et l'unité ne
# sert qu'à placer le voile et à choisir le passage d'une question.
#
# Fonction pure (`segment_units`) : testée sur des boîtes fabriquées et sur des
# PDF fabriqués (`make_pdf`), jamais sur doc_test/. Le banc de G1 (doc_test,
# jugé à l'œil sur les pages rendues avec leurs unités) est dans
# architecture/bancs/39-unites-de-lecture/.
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass

from config import settings

Word = tuple[float, float, float, float, str]

_BULLETS = ("•", "◦", "▪", "–", "—", "-", "·", "*")


@dataclass
class Unit:
    """Une unité de lecture : son rang sur la page, sa boîte (points PDF,
    origine en haut à gauche) et son texte."""

    rank: int
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    def as_dict(self) -> dict:
        return {"rank": self.rank, "rect": [round(self.x0, 2), round(self.y0, 2), round(self.x1, 2), round(self.y1, 2)],
                "text": self.text}


@dataclass
class _Line:
    words: list[Word]

    @property
    def x0(self) -> float:
        return min(w[0] for w in self.words)

    @property
    def x1(self) -> float:
        return max(w[2] for w in self.words)

    @property
    def y0(self) -> float:
        return min(w[1] for w in self.words)

    @property
    def y1(self) -> float:
        return max(w[3] for w in self.words)

    @property
    def height(self) -> float:
        return max(0.1, self.y1 - self.y0)

    @property
    def text(self) -> str:
        return " ".join(w[4] for w in self.words)


def _lines(words: list[Word]) -> list[_Line]:
    """Les lignes : mots regroupés par leur bande verticale, puis de gauche à droite."""
    lines: list[_Line] = []
    for word in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        center = (word[1] + word[3]) / 2
        height = max(0.1, word[3] - word[1])
        if lines:
            last = lines[-1]
            last_center = (last.y0 + last.y1) / 2
            if abs(center - last_center) <= 0.5 * min(height, last.height):
                last.words.append(word)
                continue
        lines.append(_Line([word]))
    for line in lines:
        line.words.sort(key=lambda w: w[0])
    return lines


def _split_columns(lines: list[_Line], page_width: float) -> list[list[_Line]]:
    """Une page à deux colonnes : une gouttière que la moitié au moins des lignes
    franchissent au même endroit. Sinon, une seule colonne."""
    min_gap = max(12.0, 0.04 * page_width)
    cuts: list[float] = []
    for line in lines:
        for left, right in zip(line.words, line.words[1:]):
            if right[0] - left[2] >= min_gap:
                cuts.append((left[2] + right[0]) / 2)
    if len(lines) < 6 or len(cuts) < 0.5 * len(lines):
        return [lines]
    gutter = statistics.median(cuts)
    if not (0.3 * page_width <= gutter <= 0.7 * page_width):
        return [lines]
    left_col: list[_Line] = []
    right_col: list[_Line] = []
    for line in lines:
        left = [w for w in line.words if (w[0] + w[2]) / 2 < gutter]
        right = [w for w in line.words if (w[0] + w[2]) / 2 >= gutter]
        if left:
            left_col.append(_Line(left))
        if right:
            right_col.append(_Line(right))
    return [col for col in (left_col, right_col) if col]


def _paragraphs(lines: list[_Line]) -> list[list[_Line]]:
    """Coupe une colonne en paragraphes : grand écart vertical, retrait de
    première ligne (LaTeX ne sépare pas ses paragraphes par un blanc), corps
    de police qui change (titre), puce, ou ligne précédente courte suivie
    d'une ligne qui repart de la marge."""
    if not lines:
        return []
    gaps = [max(0.0, b.y0 - a.y1) for a, b in zip(lines, lines[1:])]
    usual_gap = statistics.median(gaps) if gaps else 0.0
    usual_height = statistics.median(line.height for line in lines)
    margin = statistics.median(sorted(line.x0 for line in lines)[: max(1, len(lines) // 2 + 1)])
    width = max(1.0, max(line.x1 for line in lines) - margin)
    paragraphs: list[list[_Line]] = [[lines[0]]]
    for previous, line in zip(lines, lines[1:]):
        gap = max(0.0, line.y0 - previous.y1)
        indent = line.x0 - margin
        starts = line.text.lstrip()[:1]
        breaks = (
            gap > max(1.6 * usual_gap, usual_gap + 0.6 * usual_height)
            or abs(line.height - previous.height) > 0.25 * usual_height
            or starts in _BULLETS
            or (indent > 0.02 * width + 6 and previous.x0 - margin < 3)
            or (previous.x1 - margin < 0.75 * width and starts.isupper() and indent < 3)
        )
        if breaks:
            paragraphs.append([line])
        else:
            paragraphs[-1].append(line)
    return paragraphs


def _unit(lines: list[_Line]) -> Unit:
    return Unit(
        rank=0,
        x0=min(line.x0 for line in lines),
        y0=min(line.y0 for line in lines),
        x1=max(line.x1 for line in lines),
        y1=max(line.y1 for line in lines),
        text=" ".join(line.text for line in lines),
    )


def _merge(a: Unit, b: Unit) -> Unit:
    return Unit(0, min(a.x0, b.x0), min(a.y0, b.y0), max(a.x1, b.x1), max(a.y1, b.y1), f"{a.text} {b.text}")


def _drop_running_lines(lines: list[_Line], page_height: float) -> list[_Line]:
    """Écarte l'en-tête et le pied de page courants : une ligne courte dans la
    bande du haut ou du bas de la page (titre du chapitre, numéro de page)."""
    band = 0.06 * page_height
    kept = []
    for index, line in enumerate(lines):
        edge = (index == 0 and line.y1 <= band + lines[0].height) or (
            index == len(lines) - 1 and line.y0 >= page_height - band - line.height
        )
        if edge and len(line.text) <= 80:
            continue
        kept.append(line)
    return kept or lines


_NUMBERED_HEADING = re.compile(r"^\d+(?:\.\d+)*\.?\s+\S")


def _kind(paragraph: list[_Line], usual_height: float, margin: float, width: float) -> str:
    """« heading » (corps plus grand, une ou deux lignes ; ou une ligne courte,
    à la marge, qui commence par un numéro de section — un sous-titre en gras
    du même corps), « label » (une ligne courte qui finit par « : »),
    « bullet » (une puce), sinon « text ». Une étape numérotée d'une liste est
    en retrait : ce n'est pas un titre."""
    text = " ".join(line.text for line in paragraph).strip()
    first = paragraph[0]
    if len(paragraph) <= 2 and first.height > 1.15 * usual_height and len(text) <= 160:
        return "heading"
    if (
        len(paragraph) == 1
        and _NUMBERED_HEADING.match(text)
        and first.x0 - margin < 3
        and first.x1 - margin < 0.7 * width
        and not text.endswith((".", ";", ","))
    ):
        return "heading"
    if len(paragraph) == 1 and text.endswith(":") and len(text) <= 60:
        return "label"
    if text[:1] in _BULLETS:
        return "bullet"
    return "text"


def segment_units(words: list[Word], page_width: float, page_height: float) -> list[Unit]:
    """Les unités de lecture d'une page, dans l'ordre de lecture.

    Une page sans texte (scan) n'en a aucune. Les unités trop courtes
    (`INTENSIVE_UNIT_MIN_CHARS`) rejoignent leur voisine ; au-delà de
    `INTENSIVE_UNITS_PER_PAGE_MAX`, les deux plus petites voisines fusionnent ;
    une unité trop longue (`INTENSIVE_UNIT_MAX_CHARS`, aucun paragraphe repéré)
    est coupée en tiers de ses lignes."""
    words = [w for w in words if w[4].strip()]
    if not words:
        return []
    lines = _drop_running_lines(_lines(words), page_height)
    usual_height = statistics.median(line.height for line in lines)
    margin = statistics.median(sorted(line.x0 for line in lines)[: max(1, len(lines) // 2 + 1)])
    width = max(1.0, max(line.x1 for line in lines) - margin)
    # (unité, commence-t-elle une section ?) : un titre ouvre une section.
    blocks: list[tuple[Unit, bool]] = []
    for column in _split_columns(lines, page_width):
        pending: list[_Line] = []  # titre ou étiquette en attente de ce qui suit
        pending_section = False
        previous_kind = ""
        for paragraph in _paragraphs(column):
            kind = _kind(paragraph, usual_height, margin, width)
            if kind in ("heading", "label"):
                pending.extend(paragraph)
                pending_section = pending_section or kind == "heading"
                previous_kind = kind
                continue
            lines_of = pending + paragraph
            if kind == "bullet" and previous_kind == "bullet" and not pending and blocks:
                # Une liste à puces reste d'un seul tenant (jusqu'au plafond de taille).
                last, section = blocks[-1]
                if len(last.text) + len(_unit(paragraph).text) <= settings.INTENSIVE_UNIT_MAX_CHARS:
                    blocks[-1] = (_merge(last, _unit(paragraph)), section)
                    previous_kind = kind
                    continue
            text_len = len(" ".join(line.text for line in lines_of))
            if text_len > settings.INTENSIVE_UNIT_MAX_CHARS and len(lines_of) >= 3:
                third = max(1, round(len(lines_of) / 3))
                for start in range(0, len(lines_of), third):
                    blocks.append((_unit(lines_of[start:start + third]), pending_section and start == 0))
            else:
                blocks.append((_unit(lines_of), pending_section))
            pending, pending_section, previous_kind = [], False, kind
        if pending:  # un titre en bas de colonne : il rejoint ce qui précède
            if blocks:
                last, section = blocks[-1]
                blocks[-1] = (_merge(last, _unit(pending)), section)
            else:
                blocks.append((_unit(pending), pending_section))
    # Les unités trop courtes rejoignent leur voisine dans la même section
    # (la suivante si elle n'ouvre pas une section, sinon la précédente).
    index = 0
    while index < len(blocks) and len(blocks) > 1:
        unit, section = blocks[index]
        if len(unit.text) >= settings.INTENSIVE_UNIT_MIN_CHARS:
            index += 1
            continue
        if index + 1 < len(blocks) and not blocks[index + 1][1]:
            blocks[index:index + 2] = [(_merge(unit, blocks[index + 1][0]), section)]
        elif index > 0:
            prev, prev_section = blocks[index - 1]
            blocks[index - 1:index + 1] = [(_merge(prev, unit), prev_section)]
            index -= 1
        else:
            blocks[index:index + 2] = [(_merge(unit, blocks[index + 1][0]), section)]
    # Plafond : on fusionne d'abord deux voisines d'une même section.
    while len(blocks) > settings.INTENSIVE_UNITS_PER_PAGE_MAX:
        costs = [
            len(a.text) + len(b.text) + (10_000 if b_section else 0)
            for (a, _a_section), (b, b_section) in zip(blocks, blocks[1:])
        ]
        at = costs.index(min(costs))
        blocks[at:at + 2] = [(_merge(blocks[at][0], blocks[at + 1][0]), blocks[at][1])]
    units = [unit for unit, _section in blocks]
    for rank, unit in enumerate(units, start=1):
        unit.rank = rank
    return units
