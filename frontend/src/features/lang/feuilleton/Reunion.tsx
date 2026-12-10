// Reunion — « Retrouvailles », le défi de vocabulaire du jour (lot J).
//
// Quelques mots déjà croisés à retrouver, un à la fois : le sens d'un mot du
// lexique, ou la phrase où l'apprenant s'était trompé, le passage fautif masqué.
// Chaque essai manqué dévoile une lettre, le dernier le mot ; un essai juste aux
// accents près ne coûte rien. Tout se décide côté serveur
// (services/lang_reunion.py) : l'écran n'a jamais la réponse d'un mot ouvert.
// Ni grille, ni couleur par lettre, ni série de jours : une suite de mots, puis
// le bilan du jour.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type CSSProperties } from "react";

import { api, ApiError } from "../../../api/client";
import type { ReunionOutcome, ReunionView, ReunionWord } from "../../../api/feuilleton";
import { LANG_REUNION_ANSWER_MAX_CHARS } from "../../../config/limits";
import { useT } from "../../../i18n";
import { btnStyle, Card, ghostBtn, primaryBtn, StepTitle, Target } from "./ui";

/** Le trou de la phrase d'une erreur, tel que le serveur l'écrit (core/lang_errors.BLANK). */
const BLANK = "____";

/** Un texte en langue cible glissé dans une phrase de l'interface : isolé
 *  (FSI … PDI), il ne retourne pas la ponctuation qui l'entoure (arabe). */
const isolate = (text: string) => `⁨${text}⁩`;

const label: CSSProperties = {
  fontSize: 12,
  fontWeight: 700,
  letterSpacing: "0.04em",
  textTransform: "uppercase",
  color: "var(--muted)",
};

export function Reunion({ language, onClose }: { language: string; onClose: () => void }) {
  const t = useT();
  const queryClient = useQueryClient();
  const key = ["feuil", "reunion", "play", language];
  // Le POST ouvre le défi du jour, ou rend celui qui existe : le rejouer ne crée rien.
  const { data: reunion, error } = useQuery({
    queryKey: key,
    queryFn: () => api.reunionStart(language),
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  // Le mot qui vient d'être retrouvé ou perdu reste affiché, réponse comprise,
  // jusqu'à « Mot suivant ».
  const [resolved, setResolved] = useState<number | null>(null);
  const [outcome, setOutcome] = useState<ReunionOutcome | null>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const next = useRef<HTMLButtonElement>(null);

  const current = reunion ? (resolved ?? reunion.words.find((w) => w.state === "open")?.index ?? null) : null;
  useEffect(() => {
    if (resolved !== null) next.current?.focus();
    else input.current?.focus();
  }, [resolved, current]);

  function close() {
    void queryClient.invalidateQueries({ queryKey: ["feuil", "reunion", "today", language] });
    onClose();
  }

  async function play(index: number, answer: string | null) {
    if (!reunion || busy) return;
    setBusy(true);
    setFailed(false);
    try {
      const res =
        answer === null ? await api.reunionPass(reunion.id, index) : await api.reunionAnswer(reunion.id, index, answer);
      queryClient.setQueryData<ReunionView>(key, res.reunion);
      setOutcome(res.outcome);
      if (res.outcome === "found" || res.outcome === "lost") {
        setResolved(index);
        setTyped("");
      } else if (res.outcome !== "near") {
        setTyped(""); // « presque » : on garde l'essai, il ne manque qu'un accent
      }
    } catch {
      setFailed(true);
      // Un autre onglet a pu jouer ce mot : l'état du serveur fait foi.
      void queryClient.invalidateQueries({ queryKey: key });
    } finally {
      setBusy(false);
    }
  }

  const header = (
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
      <StepTitle hint={t("feuil.reunion.intro")}>{t("feuil.reunion.title")}</StepTitle>
      <button style={ghostBtn} onClick={close}>{t("common.close")}</button>
    </div>
  );

  if (error) {
    const fewWords = error instanceof ApiError && error.status === 409;
    return (
      <Card>
        {header}
        <p role="alert" style={{ margin: 0, color: fewWords ? "var(--muted)" : "var(--danger)" }}>
          {t(fewWords ? "feuil.reunion.few_words" : "feuil.reunion.error")}
        </p>
      </Card>
    );
  }
  if (!reunion) {
    return (
      <Card>
        {header}
        <p role="status" style={{ margin: 0, color: "var(--muted)" }}>{t("common.loading")}</p>
      </Card>
    );
  }
  if (!reunion.total) {
    return (
      <Card>
        {header}
        <p style={{ margin: 0, color: "var(--muted)" }}>{t("feuil.reunion.empty")}</p>
      </Card>
    );
  }
  if (current === null) {
    return (
      <Card>
        {header}
        <Summary reunion={reunion} />
      </Card>
    );
  }

  const word = reunion.words[current];
  const rtl = reunion.rtl;
  const submit = () => {
    if (typed.trim()) void play(word.index, typed);
  };
  const remaining = reunion.words.some((w) => w.state === "open" && w.index !== word.index);
  return (
    <Card>
      {header}
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
        <span style={{ fontSize: 13, color: "var(--muted)" }}>
          {t("feuil.reunion.progress", { n: current + 1, total: reunion.total })}
        </span>
        <Track words={reunion.words} current={current} />
      </div>
      <div style={{ border: "1px solid var(--border)", borderRadius: "var(--radius-md)", padding: "14px 16px", background: "var(--surface-soft)" }}>
        <Clue word={word} rtl={rtl} />
        {word.state === "open" ? (
          <>
            <Hints word={word} rtl={rtl} />
            <div style={{ display: "flex", gap: 8, marginTop: 14, flexWrap: "wrap" }}>
              <input
                ref={input}
                value={typed}
                onChange={(e) => setTyped(e.target.value)}
                onKeyDown={(e) => {
                  // Pas pendant une composition (méthode de saisie du chinois, de l'arabe…).
                  if (e.key === "Enter" && !e.nativeEvent.isComposing) {
                    e.preventDefault();
                    submit();
                  }
                }}
                aria-label={t("feuil.reunion.input")}
                placeholder={t("feuil.reunion.input")}
                maxLength={LANG_REUNION_ANSWER_MAX_CHARS}
                dir={rtl ? "rtl" : "auto"}
                autoComplete="off"
                autoCorrect="off"
                autoCapitalize="off"
                spellCheck={false}
                style={{
                  flex: "1 1 220px",
                  minHeight: 40,
                  padding: "8px 10px",
                  fontSize: 18,
                  borderRadius: "var(--radius-sm)",
                  border: "1px solid var(--border)",
                  background: "var(--surface)",
                  color: "var(--text)",
                  fontFamily: rtl ? "var(--font-arabic)" : undefined,
                }}
              />
              <button style={btnStyle(primaryBtn, busy || !typed.trim())} disabled={busy || !typed.trim()} onClick={submit}>
                {t("feuil.reunion.submit")}
              </button>
              <button style={btnStyle(ghostBtn, busy)} disabled={busy} onClick={() => void play(word.index, null)}>
                {t("feuil.reunion.pass")}
              </button>
            </div>
            <p role="status" aria-live="polite" style={{ minHeight: 20, margin: "10px 0 0", fontSize: 14, color: outcome === "near" ? "var(--warning)" : "var(--muted)" }}>
              {failed ? t("feuil.reunion.error") : outcome && outcome !== "found" && outcome !== "lost" ? t(`feuil.reunion.${outcome}`) : ""}
            </p>
          </>
        ) : (
          <Resolution word={word} rtl={rtl} />
        )}
      </div>
      {word.state !== "open" && (
        <button
          ref={next}
          style={{ ...primaryBtn, marginTop: 12 }}
          onClick={() => {
            setResolved(null);
            setOutcome(null);
          }}
        >
          {remaining ? t("feuil.reunion.next") : t("feuil.reunion.to_summary")}
        </button>
      )}
    </Card>
  );
}

/** Où en est le défi : une marque par mot (retrouvé, à revoir, à venir). */
function Track({ words, current }: { words: ReunionWord[]; current: number }) {
  return (
    <span aria-hidden="true" style={{ display: "flex", gap: 4 }}>
      {words.map((w) => (
        <span
          key={w.index}
          style={{
            width: 18,
            height: 6,
            borderRadius: 3,
            background:
              w.state === "found" ? "var(--success)" : w.state === "lost" ? "var(--border-strong)" : "var(--border)",
            outline: w.index === current ? "2px solid var(--accent)" : undefined,
            outlineOffset: 1,
          }}
        />
      ))}
    </span>
  );
}

/** La phrase d'une erreur, son trou rendu comme un blanc (ou rempli de la bonne forme). */
function Sentence({ text, rtl, fill }: { text: string; rtl: boolean; fill?: string }) {
  const t = useT();
  const parts = text.split(BLANK);
  return (
    <Target rtl={rtl}>
      {parts.map((part, i) => (
        <span key={i}>
          {part}
          {i < parts.length - 1 &&
            (fill ? (
              <strong>{fill}</strong>
            ) : (
              <span
                role="img"
                aria-label={t("feuil.reunion.blank")}
                style={{ display: "inline-block", minWidth: "3em", borderBottom: "2px dashed var(--accent)", margin: "0 2px", height: "1em" }}
              />
            ))}
        </span>
      ))}
    </Target>
  );
}

/** L'indice : le sens d'un mot du lexique, ou la phrase d'une erreur. */
function Clue({ word, rtl }: { word: ReunionWord; rtl: boolean }) {
  const t = useT();
  if (word.kind === "error") {
    return (
      <div>
        <div style={label}>{t("feuil.reunion.sentence")}</div>
        <p style={{ fontSize: 20, margin: "6px 0", lineHeight: 1.6, overflowWrap: "anywhere" }}>
          <Sentence text={word.sentence ?? ""} rtl={rtl} />
        </p>
        <p style={{ margin: 0, color: "var(--muted)", fontSize: 14 }}>
          {t("feuil.reunion.wrote", { wrote: isolate(word.wrote ?? "") })}
        </p>
      </div>
    );
  }
  return (
    <div>
      <div style={label}>{t("feuil.reunion.meaning")}</div>
      <p style={{ fontFamily: "var(--font-title)", fontSize: 26, margin: "6px 0 0", overflowWrap: "anywhere" }}>{word.hint}</p>
    </div>
  );
}

/** Taille du mot, début dévoilé, essais restants et essais manqués. */
function Hints({ word, rtl }: { word: ReunionWord; rtl: boolean }) {
  const t = useT();
  const size =
    word.unit === "characters"
      ? word.size === 1
        ? t("feuil.reunion.size_character")
        : t("feuil.reunion.size_characters", { n: word.size })
      : t("feuil.reunion.size_letters", { n: word.size });
  const left = word.attempts_left ?? 0;
  return (
    <>
      <div style={{ display: "flex", gap: 14, flexWrap: "wrap", color: "var(--muted)", fontSize: 14, marginTop: 10 }}>
        <span>{size}</span>
        {word.shown && (
          <span>
            {t(word.unit === "characters" ? "feuil.reunion.starts_pinyin" : "feuil.reunion.starts", { shown: isolate(word.shown) })}
          </span>
        )}
        <span>{left === 1 ? t("feuil.reunion.attempts_last") : t("feuil.reunion.attempts", { n: left })}</span>
      </div>
      {word.tries.length > 0 && (
        <p style={{ margin: "8px 0 0", fontSize: 14, color: "var(--muted)" }}>
          {t("feuil.reunion.tried")}{" "}
          {word.tries.map((tried, i) => (
            <span key={i}>
              {i > 0 && ", "}
              <s>
                <Target rtl={rtl}>{tried}</Target>
              </s>
            </span>
          ))}
        </p>
      )}
    </>
  );
}

/** Le mot retrouvé ou perdu : la réponse, sa prononciation, et pour une erreur
 *  l'explication de sa correction. */
function Resolution({ word, rtl }: { word: ReunionWord; rtl: boolean }) {
  const t = useT();
  const found = word.state === "found";
  return (
    <div
      style={{
        marginTop: 14,
        padding: "12px 14px",
        borderRadius: "var(--radius-md)",
        background: found ? "var(--success-soft)" : "var(--surface)",
        border: found ? "none" : "1px solid var(--border)",
      }}
    >
      <strong style={{ color: found ? "var(--success)" : "var(--text)" }}>
        {found
          ? word.found_as
            ? t("feuil.reunion.found_as", { typed: isolate(word.found_as) })
            : t("feuil.reunion.found")
          : t("feuil.reunion.lost")}
      </strong>
      <div style={{ fontSize: 28, fontWeight: 700, marginTop: 4, overflowWrap: "anywhere" }}>
        <Target rtl={rtl}>{word.answer}</Target>
      </div>
      {word.pron && <div style={{ color: "var(--muted)", fontSize: 14 }}>{word.pron}</div>}
      {word.explanation && (
        <p style={{ margin: "8px 0 0", fontSize: 14 }}>{t("feuil.reunion.why", { explanation: word.explanation })}</p>
      )}
    </div>
  );
}

/** Le bilan du jour : chaque mot, retrouvé ou à revoir, avec son indice. */
function Summary({ reunion }: { reunion: ReunionView }) {
  const t = useT();
  const rtl = reunion.rtl;
  return (
    <div>
      <h3 style={{ margin: "0 0 4px", fontSize: 17 }}>{t("feuil.reunion.done_title")}</h3>
      <p style={{ margin: "0 0 12px" }}>{t("feuil.reunion.done_score", { found: reunion.found, total: reunion.total })}</p>
      <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 8 }}>
        {reunion.words.map((w) => (
          <li
            key={w.index}
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "flex-start",
              gap: 12,
              padding: "8px 12px",
              border: "1px solid var(--border)",
              borderRadius: "var(--radius-sm)",
            }}
          >
            <span style={{ minWidth: 0, overflowWrap: "anywhere" }}>
              <strong>
                <Target rtl={rtl}>{w.answer}</Target>
              </strong>
              {w.pron && <span style={{ color: "var(--muted)" }}>{` · ${w.pron}`}</span>}
              <br />
              <span style={{ color: "var(--muted)", fontSize: 13 }}>
                {w.kind === "lexicon" ? w.hint : <Sentence text={w.sentence ?? ""} rtl={rtl} fill={w.answer} />}
              </span>
            </span>
            <span style={{ color: w.state === "found" ? "var(--success)" : "var(--muted)", fontWeight: 600, whiteSpace: "nowrap" }}>
              {w.state === "found" ? t("feuil.reunion.state_found") : t("feuil.reunion.state_lost")}
            </span>
          </li>
        ))}
      </ul>
      <p style={{ color: "var(--muted)", margin: "12px 0 0", fontSize: 14 }}>{t("feuil.reunion.done_next")}</p>
    </div>
  );
}
