import katex from "katex";
import "katex/dist/katex.min.css";

import { MATH_FORMULA_MAX_CHARS, MATH_MAX_EXPAND } from "../../config/limits";

function escapeHtml(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

// Référence de page telle que Clikoda l'écrit (« p.29 », « p. 29 », « page 29 »,
// « pages 12 et 13 », « pp. 4-6 ») : chaque numéro devient un lien cliquable
// porteur de `data-page-ref`. Appliqué APRÈS l'échappement, sur du texte sûr —
// le seul HTML injecté est le nôtre.
const PAGE_REF_RE = /\b(pp?\.?\s?|pages?\s)(\d{1,4})((?:\s?(?:[-–,]|et|and|à|to)\s?\d{1,4})*)/gi;

export function linkPageRefs(escaped: string, maxPage?: number): string {
  const inRange = (n: number) => n >= 1 && (!maxPage || n <= maxPage);
  return escaped.replace(PAGE_REF_RE, (whole: string, prefix: string, first: string, rest: string) => {
    const link = (n: string) =>
      inRange(Number(n))
        ? `<a href="#" class="page-ref" data-page-ref="${n}" title="→ ${n}">${n}</a>`
        : n;
    if (!inRange(Number(first))) return whole;
    return prefix + link(first) + rest.replace(/\d{1,4}/g, link);
  });
}

/** Un morceau de texte : du texte, ou une formule en ligne ou en bloc. */
export interface MathSegment {
  kind: "text" | "inline" | "display";
  /** Le texte, ou le TeX de la formule sans ses délimiteurs. */
  value: string;
  /** Le morceau tel qu'écrit, délimiteurs compris (repli si KaTeX échoue). */
  raw: string;
}

/**
 * LE découpeur des formules, partagé par tout ce qui rend du texte de LLM ou
 * de carte (renderMathToHtml, anchorText.renderMarkedText). Une seule règle,
 * celle de pandoc :
 *   - `$$…$$` et `\[…\]` : formule en bloc, sur plusieurs lignes au besoin ;
 *   - `\(…\)` et `$…$` : formule en ligne, sur une ligne. Le `$` ouvrant est
 *     suivi d'un non-blanc, le `$` fermant précédé d'un non-blanc et pas suivi
 *     d'un chiffre — « 5$ et 10$ » ou « $20 ou $30 » restent du texte ;
 *   - `\$` et `\\` sont des caractères échappés, jamais des délimiteurs.
 * Un délimiteur sans fermeture reste du texte.
 */
export function splitMath(text: string): MathSegment[] {
  const segments: MathSegment[] = [];
  let buffer = "";
  const push = (kind: "inline" | "display", value: string, raw: string) => {
    if (buffer) segments.push({ kind: "text", value: buffer, raw: buffer });
    buffer = "";
    segments.push({ kind, value, raw });
  };
  const find = nextOccurrence(text);
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    const next = text[i + 1];
    if (ch === "\\" && (next === "[" || next === "(")) {
      const close = next === "[" ? "\\]" : "\\)";
      const end = find(close, i + 2);
      // Une formule en ligne tient sur une ligne : le saut de ligne suivant est
      // cherché, jamais le corps recopié pour le savoir.
      const oneLine = next === "[" || find("\n", i + 2) === -1 || find("\n", i + 2) > end;
      const body = end > i + 2 && oneLine ? text.slice(i + 2, end) : "";
      if (body.trim()) {
        push(next === "[" ? "display" : "inline", body, text.slice(i, end + 2));
        i = end + 2;
        continue;
      }
    }
    if (ch === "\\" && next !== undefined) {
      buffer += ch + next; // \$, \\ : un caractère échappé
      i += 2;
      continue;
    }
    if (ch === "$" && next === "$") {
      const end = find("$$", i + 2);
      if (end > i + 2 && text.slice(i + 2, end).trim()) {
        push("display", text.slice(i + 2, end), text.slice(i, end + 2));
        i = end + 2;
      } else {
        buffer += "$$";
        i += 2;
      }
      continue;
    }
    if (ch === "$") {
      const end = inlineMathEnd(text, i);
      if (end > 0) {
        push("inline", text.slice(i + 1, end), text.slice(i, end + 1));
        i = end + 1;
        continue;
      }
    }
    buffer += ch;
    i += 1;
  }
  if (buffer) segments.push({ kind: "text", value: buffer, raw: buffer });
  return segments;
}

/**
 * `find(needle, from)` : `text.indexOf(needle, from)`, mémorisé par motif pour
 * des `from` croissants. Un `\(` sans fermeture relisait tout le reste du texte,
 * et autant de fois qu'il y a de `\(` : quadratique (B5). La réponse d'une
 * recherche reste juste tant que `from` ne dépasse pas l'occurrence trouvée.
 */
function nextOccurrence(text: string): (needle: string, from: number) => number {
  const last = new Map<string, { from: number; at: number }>();
  return (needle, from) => {
    const known = last.get(needle);
    if (known && from >= known.from && (known.at === -1 || known.at >= from)) return known.at;
    const at = text.indexOf(needle, from);
    last.set(needle, { from, at });
    return at;
  };
}

/** Indice du `$` qui ferme la formule ouverte en `start`, ou -1 (règle pandoc). */
function inlineMathEnd(text: string, start: number): number {
  const first = text[start + 1];
  if (first === undefined || /\s/.test(first)) return -1;
  for (let j = start + 1; j < text.length; j++) {
    const c = text[j];
    if (c === "\n") return -1;
    if (c === "\\") {
      j += 1; // le caractère échappé n'est pas un délimiteur
      continue;
    }
    if (c === "$") {
      // Le premier `$` ferme ; s'il ne le peut pas (« $5 et $ ») il n'y a pas de formule.
      return !/\s/.test(text[j - 1]) && !/[0-9]/.test(text[j + 1] ?? "") ? j : -1;
    }
  }
  return -1;
}

// Une formule qui DÉFINIT une macro n'est jamais confiée à KaTeX (B5). Son
// `maxExpand` compte les expansions, pas ce qu'elles produisent : une chaîne de
// macros qui doublent leur argument tient en 300 caractères et gelait la
// fenêtre plusieurs secondes (mesuré : 2,4 s pour 16 étages, ×4 par étage), à
// chaque affichage du résumé, de la carte ou du passage qui la porte. Aucune
// formule d'un cours n'en définit ; les macros de KaTeX, elles, restent.
const MACRO_DEFINITION_RE =
  /\\(?:[egx]?def|let|futurelet|global|long|outer|(?:re)?newcommand|providecommand|(?:re)?newenvironment)(?![A-Za-z])/;

/** La formule est-elle confiée à KaTeX ? (longueur et définitions de macros) */
export function texIsRenderable(tex: string): boolean {
  return tex.length <= MATH_FORMULA_MAX_CHARS && !MACRO_DEFINITION_RE.test(tex);
}

// Le texte d'un `\text{…}` qui ne porte que des caractères échappés simples
// (`\%`, `\&`, `\_`, `\{`, `\}`, `\$`, `\#`) : tout autre `\`, une accolade ou
// un `$` imbriqué, et le texte reste à KaTeX.
const PLAIN_TEXT_ARG_RE = /^(?:[^\\{}$]|\\[%&_{}$#])*$/;
const TEXT_COMMAND_RE = /\\(?:text|textrm|textnormal|mbox)\s*\{/y;

/**
 * Une formule en ligne coupée en morceaux de TeX et de prose : chaque
 * `\text{…}` de premier niveau (hors indice, exposant ou argument d'une
 * commande) redevient du texte. Le LLM écrit parfois toute une phrase dans un
 * seul `$…$`, la prose en `\text{…}` ; KaTeX ne coupe une ligne qu'après une
 * relation ou un opérateur du premier niveau, et la phrase débordait de la
 * carte (« Révision éclair », déc. 2026). En texte, elle passe à la ligne.
 */
export function splitInlineText(tex: string): { kind: "tex" | "text"; value: string }[] {
  const parts: { kind: "tex" | "text"; value: string }[] = [];
  let depth = 0;
  let start = 0;
  let i = 0;
  while (i < tex.length) {
    const c = tex[i];
    if (c === "\\" && depth === 0) {
      TEXT_COMMAND_RE.lastIndex = i;
      const m = TEXT_COMMAND_RE.exec(tex);
      if (m) {
        const before = tex.slice(start, i);
        // Argument de `^`, `_` ou d'une commande (`\mathbf\text{…}`) : on n'y touche pas.
        const argOf = /(?:[\^_]|\\[A-Za-z]+)\s*$/.test(before);
        const close = tex.indexOf("}", i + m[0].length);
        const body = close > 0 ? tex.slice(i + m[0].length, close) : "";
        if (!argOf && close > 0 && PLAIN_TEXT_ARG_RE.test(body)) {
          if (before.trim()) parts.push({ kind: "tex", value: before });
          else if (before) parts.push({ kind: "text", value: " " });
          parts.push({ kind: "text", value: body.replace(/\\([%&_{}$#])/g, "$1") });
          i = close + 1;
          start = i;
          continue;
        }
      }
    }
    if (c === "\\") {
      i += 2; // `\{`, `\}` : ni ouvrante ni fermante
      continue;
    }
    if (c === "{") depth += 1;
    else if (c === "}") depth = Math.max(0, depth - 1);
    i += 1;
  }
  const rest = tex.slice(start);
  if (rest.trim()) parts.push({ kind: "tex", value: rest });
  else if (rest && parts.length) parts.push({ kind: "text", value: " " });
  return parts;
}

/**
 * Une formule en HTML KaTeX (trust=false : aucun lien ni attribut actif). Trop
 * longue ou définissant une macro (`texIsRenderable`), elle s'affiche telle
 * qu'écrite, échappée. En ligne, sa prose (`\text{…}`) sort de KaTeX
 * (`splitInlineText`) pour pouvoir passer à la ligne.
 */
export function renderTex(segment: MathSegment): string {
  if (!texIsRenderable(segment.value)) return escapeHtml(segment.raw);
  if (segment.kind === "inline") {
    const parts = splitInlineText(segment.value);
    if (parts.some((p) => p.kind === "text")) {
      return parts
        .map((p) =>
          p.kind === "text" ? escapeHtml(p.value) : renderKatex(p.value, false, segment.raw),
        )
        .join("");
    }
  }
  return renderKatex(segment.value, segment.kind === "display", segment.raw);
}

function renderKatex(tex: string, displayMode: boolean, raw: string): string {
  try {
    return katex.renderToString(tex, {
      throwOnError: false,
      displayMode,
      maxExpand: MATH_MAX_EXPAND,
    });
  } catch {
    return escapeHtml(raw);
  }
}

// Rend le texte en HTML : les formules deviennent du KaTeX (`splitMath`), le
// reste est échappé (sécurité) avec les retours à la ligne conservés.
// `pageLinks` : rendre les références de page cliquables (réponses de Clikoda).
export function renderMathToHtml(text: string, opts?: { pageLinks?: boolean; maxPage?: number }): string {
  return splitMath(text)
    .map((segment) => {
      if (segment.kind !== "text") return renderTex(segment);
      const safe = escapeHtml(segment.value);
      return (opts?.pageLinks ? linkPageRefs(safe, opts.maxPage) : safe).replace(/\n/g, "<br/>");
    })
    .join("");
}
