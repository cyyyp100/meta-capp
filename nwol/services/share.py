# services/share.py — Partager une carte, en image ou en PDF, sans serveur (lot D, D6).
#
# Une question et sa correction, une erreur de langue corrigée, un échange avec
# Clikoda, une flashcard : la carte est dessinée ICI, sur la machine (Pillow,
# police Inter embarquée — OFL, nwol/resources/fonts/OFL-Inter.txt —, aux
# couleurs de Meta-Capp), montrée en aperçu, puis copiée ou enregistrée dans
# Téléchargements/Meta-Capp. Repris de l'archive de la pro (6e9fa67), sous des
# noms génériques, et ramené aux six règles du plan :
#
#   1. sens unique : on exporte des copies (PNG, PDF, texte), on n'importe rien ;
#   2. rien ne passe par le réseau ;
#   3. l'aperçu est l'image exacte qui sera copiée ou enregistrée ;
#   4. aucune donnée cachée : ni nom de fichier, ni chemin, ni identifiant ; le
#      PNG n'a aucune métadonnée, le PDF, écrit ici, n'en a qu'une : « Meta-Capp »
#      (Pillow y mettait des dates et son propre nom) ;
#   5. on n'écrit que dans Téléchargements/Meta-Capp, sans jamais écraser un
#      fichier ; « Afficher dans le dossier » ne marche que pour un fichier que
#      CE processus vient d'écrire ;
#   6. chaque carte porte « Fait avec Meta-Capp », et ce que Clikoda a écrit
#      porte en plus « Généré avec l'aide d'une IA » (AI Act, art. 50).
from __future__ import annotations

import io
import logging
import re
import secrets
import unicodedata
import zlib
from pathlib import Path

from config.settings import SHARE_AI_KINDS, SHARE_FIELD_MAX_CHARS, SHARE_FOLDER, SHARE_KINDS, SHARE_WIDTH

logger = logging.getLogger("services.share")

__all__ = ["ShareError", "card_content", "render", "save", "reveal", "latex_to_text", "safe_name"]

_FONTS_DIR = Path(__file__).resolve().parents[1] / "resources" / "fonts"
_BRAND = (245, 158, 11)
_BRAND_INK = (180, 83, 9)
_INK = (11, 18, 32)
_SOFT = (71, 85, 105)
_PAPER = (255, 255, 255)
_BAND = (248, 250, 252)
# Sources de cartes écrites par l'élève : les autres (cartes d'office, réécrites
# ou proposées par Clikoda, vocabulaire de langue) portent la mention IA.
_LEARNER_CARD_SOURCES = frozenset({"manual", "selection"})

# Fichiers écrits par `save` dans ce processus : `reveal` n'ouvre QUE ceux-là.
_WRITTEN: dict[str, Path] = {}


class ShareError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ── Texte ────────────────────────────────────────────────────────────────────

_GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "theta": "θ", "lambda": "λ",
    "mu": "μ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "phi": "φ", "omega": "ω", "Delta": "Δ",
    "Sigma": "Σ", "Omega": "Ω", "infty": "∞", "times": "×", "cdot": "·", "leq": "≤", "geq": "≥", "neq": "≠",
    "approx": "≈", "to": "→", "rightarrow": "→", "leftarrow": "←", "pm": "±", "sum": "Σ", "int": "∫",
    "partial": "∂", "nabla": "∇", "in": "∈", "forall": "∀", "exists": "∃",
}
_SUP = str.maketrans("0123456789+-=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ")
_SUB = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")


def latex_to_text(text: str) -> str:
    """Le LaTeX d'une réponse en texte lisible (approximatif) : fractions en
    a/b, racines en √, lettres grecques et opérateurs en symboles, petits
    exposants et indices en caractères Unicode, délimiteurs retirés. Le texte
    est déjà coupé à `SHARE_FIELD_MAX_CHARS` : les motifs, sans imbrication
    gourmande, restent linéaires."""
    out = text or ""

    def group(part: str) -> str:
        part = part.strip()
        return part if re.fullmatch(r"[\w.²³⁰-⁹]+", part) else f"({part})"

    for _ in range(3):  # fractions imbriquées
        out = re.sub(r"\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}", lambda m: f"{group(m.group(1))}/{group(m.group(2))}", out)
    out = re.sub(r"\\sqrt\{([^{}]*)\}", r"√(\1)", out)
    out = re.sub(r"\^\{([0-9+\-=()n]{1,6})\}", lambda m: m.group(1).translate(_SUP), out)
    out = re.sub(r"\^([0-9n])", lambda m: m.group(1).translate(_SUP), out)
    out = re.sub(r"_\{([0-9+\-=()]{1,6})\}", lambda m: m.group(1).translate(_SUB), out)
    out = re.sub(r"_([0-9])", lambda m: m.group(1).translate(_SUB), out)
    out = re.sub(r"\\(?:text|mathrm|mathbf|operatorname)\{([^{}]*)\}", r"\1", out)
    out = re.sub(r"\\([A-Za-z]+)", lambda m: _GREEK.get(m.group(1), m.group(1)), out)
    out = out.replace("$$", "").replace("$", "").replace("\\(", "").replace("\\)", "")
    out = out.replace("\\[", "").replace("\\]", "").replace("{", "").replace("}", "")
    return re.sub(r"[ \t]+", " ", out).strip()


def _clean(value) -> str:
    text = unicodedata.normalize("NFC", str(value or "")).strip()[:SHARE_FIELD_MAX_CHARS]
    return latex_to_text(text)[:SHARE_FIELD_MAX_CHARS]


def _flashcard(payload: dict) -> dict:
    """La carte partagée vient de la base (son id), pas du texte envoyé : ce qui
    est partagé est la carte telle qu'elle est, et sa source dit si Clikoda l'a
    écrite."""
    from db.flashcards import get_flashcard

    try:
        card = get_flashcard(int(payload.get("card_id") or 0))
    except (TypeError, ValueError):
        card = None
    if not card:
        raise ShareError("card")
    return card


def card_content(kind: str, payload: dict, lang: str = "fr") -> dict:
    """{title, blocks: [(label, text)], ai, text} d'une carte."""
    from i18n import t_in

    if kind not in SHARE_KINDS:
        raise ShareError("kind")
    p = payload or {}
    ai = kind in SHARE_AI_KINDS
    if kind == "flashcard":
        card = _flashcard(p)
        p = {"front": card.get("front"), "back": card.get("back")}
        ai = str(card.get("source") or "") not in _LEARNER_CARD_SOURCES
    label = lambda key: t_in(lang, f"share.{key}")  # noqa: E731
    fields = {
        "quiz": [("question", p.get("question")), ("your_answer", p.get("user_answer")),
                 ("correction", p.get("answer")), ("feedback", p.get("feedback"))],
        "lang_error": [("sentence", p.get("sentence")), ("error", p.get("original")),
                       ("correction", p.get("correction")), ("why", p.get("explanation"))],
        "exchange": [("question", p.get("question")), ("clikoda", p.get("answer"))],
        "flashcard": [("front", p.get("front")), ("back", p.get("back"))],
    }[kind]
    blocks = [(label(key), _clean(value)) for key, value in fields if _clean(value)]
    if not blocks:
        raise ShareError("empty")
    title = label(f"title.{kind}")
    footer = label("made_with") + (f" · {label('ai_generated')}" if ai else "")
    text = "\n\n".join([title, *(f"{name}\n{value}" for name, value in blocks), footer])
    return {"title": title, "blocks": blocks, "ai": ai, "footer": footer, "text": text}


# ── Dessin ───────────────────────────────────────────────────────────────────


def _font(size: int, bold: bool = False):
    from PIL import ImageFont

    name = "Inter-Bold.ttf" if bold else "Inter-Regular.ttf"
    try:
        return ImageFont.truetype(str(_FONTS_DIR / name), size)
    except OSError:  # pragma: no cover - police absente du build
        return ImageFont.load_default(size)


def _wrap(draw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph.strip():
            lines.append("")
            continue
        current = ""
        for word in paragraph.split(" "):
            trial = f"{current} {word}".strip()
            if draw.textlength(trial, font=font) <= width:
                current = trial
                continue
            if current:
                lines.append(current)
            # Un « mot » plus large que la carte (URL, chinois sans espaces).
            while draw.textlength(word, font=font) > width and len(word) > 1:
                cut = max(1, int(len(word) * width / max(1.0, draw.textlength(word, font=font))))
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        lines.append(current)
    return lines


def _image(content: dict):
    from PIL import Image, ImageDraw

    width, pad = SHARE_WIDTH, 64
    inner = width - 2 * pad
    title_font, label_font, body_font, foot_font = _font(44, True), _font(24, True), _font(30), _font(22)
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    title_lines = _wrap(probe, content["title"], title_font, inner)
    blocks = [(label, _wrap(probe, text, body_font, inner)) for label, text in content["blocks"]]
    footer_lines = _wrap(probe, content["footer"], foot_font, inner)
    height = 12 + pad + len(title_lines) * 56 + 24
    height += sum(42 + len(lines) * 42 + 28 for _label, lines in blocks)
    height += 40 + len(footer_lines) * 32 + 24
    img = Image.new("RGB", (width, height), _PAPER)
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, width, 12), fill=_BRAND)
    y = 12 + pad
    for line in title_lines:
        draw.text((pad, y), line, font=title_font, fill=_INK)
        y += 56
    y += 24
    for label, lines in blocks:
        draw.text((pad, y), label.upper(), font=label_font, fill=_BRAND_INK)
        y += 42
        for line in lines:
            draw.text((pad, y), line, font=body_font, fill=_INK)
            y += 42
        y += 28
    band_top = height - (16 + len(footer_lines) * 32 + 24)
    draw.rectangle((0, band_top, width, height), fill=_BAND)
    fy = band_top + 16
    for line in footer_lines:
        draw.text((pad, fy), line, font=foot_font, fill=_SOFT)
        fy += 32
    return img


def render_png(content: dict) -> bytes:
    """La carte en PNG, sans aucun morceau de métadonnée (IHDR, IDAT, IEND)."""
    out = io.BytesIO()
    _image(content).save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_pdf(content: dict) -> bytes:
    """La même carte en PDF d'une page, écrit ici : l'image (FlateDecode) et
    pour toute métadonnée `/Creator (Meta-Capp)` — ni date, ni producteur, ni
    titre tiré du contenu."""
    image = _image(content).convert("RGB")
    width_px, height_px = image.size
    dpi = 150.0
    width_pt, height_pt = width_px * 72.0 / dpi, height_px * 72.0 / dpi
    pixels = zlib.compress(image.tobytes(), 9)
    draw = f"q {width_pt:.2f} 0 0 {height_pt:.2f} 0 0 cm /Im0 Do Q".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width_pt:.2f} {height_pt:.2f}] "
         "/Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>").encode("ascii"),
        (f"<< /Type /XObject /Subtype /Image /Width {width_px} /Height {height_px} /ColorSpace /DeviceRGB "
         f"/BitsPerComponent 8 /Filter /FlateDecode /Length {len(pixels)} >>\nstream\n").encode("ascii")
        + pixels + b"\nendstream",
        f"<< /Length {len(draw)} >>\nstream\n".encode("ascii") + draw + b"\nendstream",
        b"<< /Creator (Meta-Capp) >>",
    ]
    data = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref = len(data)
    data += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
    data += b"".join(f"{offset:010d} 00000 n \n".encode("ascii") for offset in offsets)
    data += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info {len(objects)} 0 R >>\n"
             f"startxref\n{xref}\n%%EOF\n").encode("ascii")
    return data


def render(kind: str, payload: dict, fmt: str, lang: str = "fr") -> tuple[bytes, str, dict]:
    """(octets, type MIME, contenu) d'une carte."""
    content = card_content(kind, payload, lang)
    if fmt == "png":
        return render_png(content), "image/png", content
    if fmt == "pdf":
        return render_pdf(content), "application/pdf", content
    raise ShareError("format")


# ── Enregistrer, montrer ─────────────────────────────────────────────────────


def downloads_dir() -> Path:
    return Path.home() / "Downloads" / SHARE_FOLDER


def safe_name(title: str) -> str:
    """Un nom de fichier sûr : lettres, chiffres, tirets ; jamais de chemin. Il
    vient du TYPE de carte (« une-flashcard »), jamais de son contenu."""
    base = unicodedata.normalize("NFKD", title or "")
    base = "".join(c for c in base if not unicodedata.combining(c))
    base = re.sub(r"[^A-Za-z0-9]+", "-", base).strip("-").lower()[:60]
    return base or "meta-capp"


def save(kind: str, payload: dict, fmt: str, lang: str = "fr", folder: Path | None = None) -> dict:
    """Écrit la carte dans Téléchargements/Meta-Capp ; jamais d'écrasement (un
    suffixe -2, -3… s'ajoute). Renvoie {name, token} — pas le chemin."""
    data, _mime, content = render(kind, payload, fmt, lang)
    target_dir = folder or downloads_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    stem = safe_name(content["title"])
    for n in range(1, 1000):
        candidate = target_dir / f"{stem}{'' if n == 1 else f'-{n}'}.{fmt}"
        try:
            with open(candidate, "xb") as handle:  # « x » : échoue si le fichier existe
                handle.write(data)
            break
        except FileExistsError:
            continue
    else:  # pragma: no cover
        raise ShareError("exists")
    token = secrets.token_urlsafe(16)
    _WRITTEN[token] = candidate
    logger.info("Carte enregistrée : %s", candidate.name)
    return {"name": candidate.name, "token": token}


def reveal(token: str) -> dict:
    """Ouvre le dossier sur un fichier que CE processus vient d'écrire, et
    aucun autre : un jeton inconnu ne montre rien."""
    import subprocess
    import sys

    path = _WRITTEN.get(token or "")
    if path is None or not path.is_file():
        raise ShareError("unknown")
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])  # noqa: S603, S607 - chemin écrit par nous
    elif sys.platform.startswith("win"):
        subprocess.Popen(["explorer", f"/select,{path}"])  # noqa: S603, S607
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])  # noqa: S603, S607
    return {"revealed": True}
