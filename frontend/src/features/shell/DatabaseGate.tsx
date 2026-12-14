// DatabaseGate.tsx — L'application ne se monte que sur une base qui sert.
//
// Les cas où le serveur refuse la base, et où toute son API répond 503
// (nwol/server/database_guard.py) :
//   * B1 — elle a été écrite par une version plus récente de Meta-Capp ;
//   * B2 — elle devait être migrée, mais sa copie de sécurité a échoué ;
//   * B3 — une restauration s'est arrêtée en chemin (la base a été remplacée :
//     ce n'est pas « rien n'a été modifié »). Celui-là arrive en cours de
//     route : Réglages ▸ Données fait relire l'état (`["database-state"]`).
// Ici, l'interface le dit, au lieu d'afficher des écrans vides et des erreurs
// en cascade.
//
// L'état est lu UNE fois, avant de monter l'application : ni les routes, ni les
// hôtes montés au-dessus d'elles (visite guidée, mode navigateur, épisodes) ne
// partent interroger une API fermée.
//
// Ce n'est pas une protection : elle vit côté serveur. Si l'état ne se lit pas
// (panne, serveur qui ne connaît pas la route), l'application se monte comme
// avant, et le serveur reste seul juge.
import { useQuery } from "@tanstack/react-query";
import { Download, ExternalLink, ShieldAlert } from "lucide-react";
import type { ReactNode } from "react";

import { api } from "@/api/client";
import type { DatabaseState } from "@/api/types";
import { Button } from "@/components/ui/button";

import { ROLLBACK_FAQ_URL } from "../../config/links";
import { useLangStore, useT } from "../../i18n";

type Refusal = Exclude<DatabaseState, { state: "ok" }>;

export function DatabaseGate({ children }: { children: ReactNode }) {
  const { data, isPending } = useQuery({
    queryKey: ["database-state"],
    queryFn: api.databaseState,
    // Une réponse locale, en quelques millisecondes : la retenter, c'est
    // retarder d'autant l'ouverture de l'application.
    retry: false,
    staleTime: Infinity,
  });
  if (isPending) return null;
  if (data && data.state !== "ok") return <RefusedDatabaseScreen refusal={data} />;
  return <>{children}</>;
}

/** Titre et texte de chaque refus ; un état inconnu reçoit le texte général. */
const TEXTS: Record<Refusal["state"], { title: string; body: string }> = {
  too_new: { title: "dbgate.title", body: "dbgate.too_new_body" },
  backup_failed: { title: "dbgate.backup_failed_title", body: "dbgate.backup_failed_body" },
  restore_unfinished: { title: "dbgate.restore_unfinished_title", body: "dbgate.restore_unfinished_body" },
  unavailable: { title: "dbgate.unavailable_title", body: "dbgate.unavailable_body" },
};

function RefusedDatabaseScreen({ refusal }: { refusal: Refusal }) {
  const t = useT();
  const lang = useLangStore((s) => s.lang);
  const texts = TEXTS[refusal.state] ?? TEXTS.unavailable;
  const tooNew = refusal.state === "too_new" ? refusal : null;
  const unfinished = refusal.state === "restore_unfinished";
  return (
    <main
      aria-labelledby="database-refused-title"
      className="grid min-h-screen place-items-center bg-background p-8"
    >
      <div className="flex max-w-lg flex-col items-center gap-4 text-center">
        <ShieldAlert className="size-8 text-muted-foreground" aria-hidden />
        <h1 id="database-refused-title" className="font-serif text-h2 font-bold tracking-tight">
          {t(texts.title)}
        </h1>
        <p className="text-sm text-text-soft">{t(texts.body)}</p>
        {tooNew && (
          <>
            {/* `download_url` vaut TOUJOURS la constante serveur `RELEASES_PAGE`
                (server/routers/health.py), comme sur Réglages ▸ Mises à jour. */}
            <Button asChild>
              <a href={tooNew.download_url} target="_blank" rel="noreferrer noopener">
                <Download className="size-4" aria-hidden />
                {t("dbgate.download")}
              </a>
            </Button>
            {/* Qui est revenu exprès à une version plus ancienne a besoin de la
                copie d'avant la mise à jour (B2) : elle se remet à la main. */}
            <p className="text-sm text-text-soft">
              {t("dbgate.rollback")}{" "}
              <a
                href={ROLLBACK_FAQ_URL[lang]}
                target="_blank"
                rel="noreferrer noopener"
                className="inline-flex items-center gap-1 font-semibold text-brand-ink underline-offset-2 hover:underline"
              >
                {t("dbgate.rollback_link")}
                <ExternalLink className="size-3.5" aria-hidden />
              </a>
            </p>
            <p className="text-xs text-muted-foreground">
              {t("dbgate.details", { found: tooNew.found, supported: tooNew.supported })}
            </p>
          </>
        )}
        {/* Restauration inachevée : la copie de sécurité se remet à la main,
            comme celle d'avant une mise à jour (même FAQ). */}
        {unfinished && (
          <a
            href={ROLLBACK_FAQ_URL[lang]}
            target="_blank"
            rel="noreferrer noopener"
            className="inline-flex items-center gap-1 text-sm font-semibold text-brand-ink underline-offset-2 hover:underline"
          >
            {t("dbgate.rollback_link")}
            <ExternalLink className="size-3.5" aria-hidden />
          </a>
        )}
      </div>
    </main>
  );
}
