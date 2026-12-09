// features/readingModes/ReadingModeSelector.tsx — Lecture, Étude ou Intensif,
// pour toute l'appli (lots D et G).
//
// Un bouton par mode proposé par le serveur, dans son ordre, chacun avec son
// infobulle. Le même composant sert l'en-tête de la bibliothèque et le badge
// du lecteur : un seul réglage.
import { BookOpen, GraduationCap, ListChecks } from "lucide-react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useT } from "@/i18n";

import { useReadingModes, useSetReadingMode } from "./useReadingModes";

const ICONS: Record<string, typeof BookOpen> = { lecture: BookOpen, etude: GraduationCap, intensif: ListChecks };

export function ReadingModeSelector({ onChanged, compact = false }: { onChanged?: (key: string) => void; compact?: boolean }) {
  const t = useT();
  const { data } = useReadingModes();
  const setMode = useSetReadingMode();
  if (!data || data.visible.length < 2) return null;
  return (
    <div
      role="radiogroup"
      aria-label={t("reading_mode.label")}
      data-tour="reading-mode"
      className="inline-flex rounded-md border border-border bg-surface p-0.5"
    >
      {data.visible.map((key) => {
        const Icon = ICONS[key] ?? BookOpen;
        const active = data.current === key;
        return (
          <Tooltip key={key}>
            <TooltipTrigger asChild>
              <button
                type="button"
                role="radio"
                aria-checked={active}
                disabled={setMode.isPending}
                onClick={() => {
                  if (active) return;
                  setMode.mutate(key, { onSuccess: () => onChanged?.(key) });
                }}
                className={
                  "inline-flex items-center gap-1.5 rounded-sm px-2.5 py-1 text-xs font-semibold transition-colors " +
                  (active ? "bg-accent-soft text-accent-foreground" : "text-muted-foreground hover:text-foreground")
                }
              >
                <Icon className="size-3.5" aria-hidden />
                {!compact || active ? t(`reading_mode.${key}`) : <span className="sr-only">{t(`reading_mode.${key}`)}</span>}
              </button>
            </TooltipTrigger>
            <TooltipContent className="max-w-[280px]">{t(`reading_mode.${key}_hint`)}</TooltipContent>
          </Tooltip>
        );
      })}
    </div>
  );
}
