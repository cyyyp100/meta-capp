// FeuilletonHome — Accueil d'une langue du pilote (F1).
//
// Un bouton principal (« Épisode N », « Bilan », « Reprendre », « Relire avant
// l'épisode N » après plus de 3 jours sans séance — l'épisode prêt attend
// alors la séance suivante) et la bibliothèque : c'est le serveur qui choisit
// le mode de la séance, jamais l'apprenant. Les
// compétences « orales » du flux hérité ne mesuraient rien : elles laissent la
// place à ce qui compte — épisodes joués, mots rencontrés, niveau. Aucun
// compteur de jours : le décompte existe côté serveur, il n'est pas une série.
//
// « Retrouvailles », le défi de vocabulaire du jour (lot J), s'ouvre à la place
// de l'accueil, comme la bibliothèque. Son bouton dit où en est le défi du jour ;
// désactivé tant que l'apprenant n'a pas rencontré assez de mots, il dit pourquoi.
//
// Trois annonces, décidées par le serveur : une correction d'expression écrite
// arrivée après sa séance (« Ta correction est prête »), les limites du modèle
// local — un encart masquable, plus une ligne là où la limite se voit
// (`pro_hints` ; `tiny_model` change le texte de l'encart et sa clé de
// masquage) — et le mode économe, qui suspend l'écriture des épisodes
// (`background_suspended`). Texte statique : aucun appel réseau, rien de bloqué.
//
// L'épisode suivant réservé mais ni prêt ni en cours d'écriture (application
// fermée pendant qu'il s'écrivait, échec) est relancé UNE fois à l'ouverture
// (`next/ensure`) ; le suivi de `generating` prend ensuite le relais.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../../../api/client";
import { useT } from "../../../i18n";
import { usePreferences, useSetPreference } from "../../shell/usePreferences";
import { Library } from "./Library";
import { ProLine, ProNote } from "./ProNote";
import { Reunion } from "./Reunion";
import { btnStyle, ghostBtn, primaryBtn } from "./ui";
import { WritingFeedback } from "./WritingFeedback";

export function FeuilletonHome({ language, label, rtl }: { language: string; label: string; rtl: boolean }) {
  const t = useT();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [library, setLibrary] = useState(false);
  const [reunion, setReunion] = useState(false);
  const [openWriting, setOpenWriting] = useState(false);
  // Masqué tout de suite au clic ; le réglage s'enregistre en arrière-plan.
  const [noteClosed, setNoteClosed] = useState(false);
  const { data: preferences } = usePreferences();
  const setPreference = useSetPreference();
  const { data: status } = useQuery({
    queryKey: ["feuil", "status", language],
    queryFn: () => api.feuilletonStatus(language),
    // Pendant qu'un épisode s'écrit, l'accueil se met à jour tout seul.
    refetchInterval: (q) => (q.state.data?.generating ? 8000 : false),
  });
  const unseen = status?.unseen_writing ?? null;
  // Le défi du jour : lecture seule, rien n'est créé avant le clic.
  const { data: today } = useQuery({
    queryKey: ["feuil", "reunion", "today", language],
    queryFn: () => api.reunionToday(language),
    enabled: !!status?.onboarding_done,
  });
  // Un épisode réservé qui ne s'écrit pas : relancé une fois par langue ouverte.
  const ensured = useRef<string | null>(null);
  const stalled =
    !!status?.onboarding_done &&
    !status.generating &&
    (status.next_status === "queued" || status.next_status === "failed");
  useEffect(() => {
    if (!stalled || ensured.current === language) return;
    ensured.current = language;
    api
      .feuilletonEnsureNext(language)
      .then(() => queryClient.invalidateQueries({ queryKey: ["feuil", "status", language] }))
      .catch(() => {});
  }, [stalled, language, queryClient]);
  const { data: writing } = useQuery({
    queryKey: ["feuil", "writing", unseen?.id],
    queryFn: () => api.feuilletonWriting(unseen!.id),
    enabled: openWriting && !!unseen,
  });
  if (!status) return <p style={{ color: "var(--muted)" }}>{t("common.loading")}</p>;
  if (status.unavailable) {
    // Porte V17 : dire pourquoi la langue ne s'ouvre pas, plutôt que l'ouvrir à moitié.
    return (
      <div>
        <h2 style={{ fontSize: 16, margin: 0 }}>{label}</h2>
        <p style={{ color: "var(--warning)", margin: "8px 0 0" }}>{t(`feuil.unavailable.${status.unavailable}`)}</p>
      </div>
    );
  }
  if (library) return <Library language={language} rtl={rtl} onClose={() => setLibrary(false)} />;
  if (reunion) return <Reunion language={language} onClose={() => setReunion(false)} />;

  const go = () =>
    navigate("/lang/episode", { state: { language, label, rtl, onboarding: !status.onboarding_done, sas: status.sas } });
  const ready = status.next_status === "ready";
  // Plus de 3 jours sans séance : la séance relit, l'épisode attend la suivante (C7).
  const relecture = !status.open_run && status.relecture_due;
  let main = t("feuil.home.episode", { n: status.next_episode });
  if (!status.onboarding_done) main = t("feuil.home.begin");
  else if (status.open_run) main = t("feuil.home.resume");
  else if (relecture) main = t("feuil.home.relecture", { n: status.next_episode });
  else if (status.bilan_due) main = t("feuil.home.bilan");
  const hints = status.pro_hints ?? [];
  const daily = today?.reunion ?? null;
  const canReunite = !!daily || (!!today && (today.playable ?? 0) >= today.min_words);
  let reunionLabel = t("feuil.home.reunion");
  if (daily) {
    reunionLabel =
      daily.status === "done"
        ? t("feuil.home.reunion_done")
        : t("feuil.home.reunion_progress", { found: daily.found, total: daily.total });
  }
  // Le palier minuscule a son propre encart, et sa propre clé de masquage : la
  // CONDITION est celle du serveur (`tiny_model`), jamais un nom de modèle.
  const tiny = hints.includes("tiny_model");
  const noteKey = tiny ? "llm_tiny_note_dismissed" : "lang_pro_note_dismissed";
  const showNote = !noteClosed && preferences !== undefined && preferences.preferences[noteKey] !== "true";

  async function closeWriting(id: number) {
    setOpenWriting(false);
    try {
      await api.feuilletonWritingSeen(id);
    } finally {
      await queryClient.invalidateQueries({ queryKey: ["feuil", "status", language] });
    }
  }

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <h2 style={{ fontSize: 16, margin: 0 }}>{label}</h2>
        <button style={primaryBtn} onClick={go}>{main}</button>
      </div>
      {relecture ? (
        <p style={{ color: "var(--muted)", fontSize: 13, margin: "8px 0 0" }}>
          {t(ready ? "feuil.home.relecture_kept" : "feuil.home.relecture_next", { n: status.next_episode })}
        </p>
      ) : (
        status.onboarding_done && !ready && !status.bilan_due && !status.open_run && (
          <p style={{ color: "var(--muted)", fontSize: 13, margin: "8px 0 0" }}>
            {status.generating
              ? t("feuil.home.writing", { n: status.next_episode })
              : status.background_suspended
                ? t("feuil.home.suspended")
                : t("feuil.home.not_ready")}
          </p>
        )
      )}
      {hints.includes("generation") && !ready && <ProLine reason="generation" />}
      {hints.includes("program_end") && <ProLine reason="program_end" />}
      {unseen && (
        <div style={{ marginTop: 12, padding: "10px 12px", borderRadius: "var(--radius-md)", background: "var(--accent-soft)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <strong>{t("feuil.home.writing_ready")}</strong>
            <button style={ghostBtn} onClick={() => (openWriting ? void closeWriting(unseen.id) : setOpenWriting(true))}>
              {openWriting ? t("common.close") : t("feuil.home.writing_open")}
            </button>
          </div>
          {openWriting && writing && (
            <div style={{ marginTop: 10 }}>
              <WritingFeedback writing={writing} rtl={rtl} />
            </div>
          )}
        </div>
      )}
      {status.onboarding_done && (
        <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
          {/* Désactivée, elle doit le montrer et dire pourquoi : sans quoi le
              clic ne fait rien, sans un mot. */}
          <button
            style={btnStyle(ghostBtn, !status.episodes_played)}
            disabled={!status.episodes_played}
            title={status.episodes_played ? undefined : t("feuil.home.library_unavailable")}
            onClick={() => setLibrary(true)}
          >
            {t("feuil.home.library")}
          </button>
          <button
            style={btnStyle(ghostBtn, !canReunite)}
            disabled={!canReunite}
            title={today && !canReunite ? t("feuil.home.reunion_unavailable") : undefined}
            onClick={() => setReunion(true)}
          >
            {reunionLabel}
          </button>
        </div>
      )}
      <div style={{ display: "flex", gap: 28, marginTop: 16, flexWrap: "wrap" }}>
        <Stat label={t("feuil.home.played")} value={String(status.episodes_played)} />
        <Stat label={t("feuil.home.words")} value={String(status.words_seen)} />
        <Stat label={t("feuil.home.acquired")} value={String(status.words_acquired)} />
        <Stat label={t("feuil.home.level")} value={status.level} />
      </div>
      {status.program.point && status.onboarding_done && (
        <p style={{ color: "var(--muted)", fontSize: 13, marginBottom: 0 }}>
          {t("feuil.home.program", { order: status.program.order, size: status.program.size, point: status.program.point })}
        </p>
      )}
      {showNote && (
        <ProNote
          model={status.model}
          kind={tiny ? "tiny" : "lang"}
          onDismiss={() => {
            setNoteClosed(true);
            setPreference.mutate({ [noteKey]: true });
          }}
        />
      )}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div style={{ fontSize: 24, fontWeight: 700 }}>{value}</div>
      <div style={{ fontSize: 12, color: "var(--muted)" }}>{label}</div>
    </div>
  );
}
