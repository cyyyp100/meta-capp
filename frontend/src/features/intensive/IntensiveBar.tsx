// features/intensive/IntensiveBar.tsx — La barre du mode Intensif (lot G).
//
// Où l'on en est (pages validées, passage en cours), « J'ai lu ce passage »
// (sa question arrive dans Clikoda), « Je bloque » après deux réponses fausses
// (la page avance, le passage est marqué « à revoir »), et « Commencer à un
// chapitre ». La politique est côté serveur (services/intensive.py) : la barre
// ne fait qu'afficher et demander.
import type { IntensiveState } from "@/api/client";
import { useT } from "@/i18n";

export function IntensiveBar({
  state,
  chapters,
  canSkip,
  busy,
  onAsk,
  onSkip,
  onStartAt,
}: {
  state: IntensiveState;
  chapters: { title: string; page_start: number }[];
  canSkip: boolean;
  busy: boolean;
  onAsk: () => void;
  onSkip: () => void;
  onStartAt: (page: number) => void;
}) {
  const t = useT();
  const total = Math.max(1, state.page_count);
  const ratio = Math.min(1, state.pages_validated / total);
  return (
    <div
      role="region"
      aria-label={t("intensive.bar")}
      data-testid="intensive-bar"
      className="flex flex-wrap items-center gap-3 rounded-md border border-border bg-surface px-3 py-2 text-xs shadow-e2"
      style={{ pointerEvents: "auto" }}
    >
      <div className="flex min-w-[160px] flex-col gap-1">
        <span className="font-semibold">
          {t("intensive.progress", { done: state.pages_validated, total: state.page_count })}
        </span>
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-soft" aria-hidden>
          <div className="h-full bg-brand" style={{ width: `${Math.round(ratio * 100)}%` }} />
        </div>
      </div>
      {state.current ? (
        <>
          <span className="text-muted-foreground">
            {t("intensive.position", { page: state.current.page, rank: state.current.rank, units: state.current.units })}
          </span>
          <button
            type="button"
            className="rounded-sm border border-brand bg-brand-soft px-2.5 py-1 font-semibold text-accent-foreground disabled:opacity-50"
            disabled={busy}
            onClick={onAsk}
          >
            {t("intensive.ask")}
          </button>
          {canSkip ? (
            <button type="button" className="rounded-sm border border-border px-2.5 py-1 font-semibold" onClick={onSkip}>
              {t("intensive.stuck")}
            </button>
          ) : null}
        </>
      ) : state.searching ? (
        <span className="text-muted-foreground">{t("intensive.searching")}</span>
      ) : state.empty ? (
        <span className="text-muted-foreground">{t("intensive.empty", { page: state.start_page })}</span>
      ) : (
        <span className="font-semibold text-success">{t("intensive.done")}</span>
      )}
      {chapters.length > 0 ? (
        <select
          aria-label={t("intensive.start_chapter")}
          className="rounded-sm border border-border bg-surface px-1.5 py-1"
          value=""
          onChange={(e) => {
            const page = Number(e.target.value);
            if (page >= 1) onStartAt(page);
          }}
        >
          <option value="">{t("intensive.start_chapter")}</option>
          {chapters.map((c, i) => (
            <option key={`${c.page_start}-${i}`} value={c.page_start}>
              {t("intensive.chapter_option", { title: c.title, page: c.page_start })}
            </option>
          ))}
        </select>
      ) : null}
    </div>
  );
}
